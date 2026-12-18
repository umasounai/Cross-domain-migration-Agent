import glob
import html
import json
import os
import re
import sqlite3
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime

import httpx
from dotenv import dotenv_values

from backend.services.llm_client import call_llm
from backend.settings import ROOT_DIR, TRENDRADAR_DIR

try:
    import jieba
except Exception:
    jieba = None

GENERIC_ROUNDUP_PATTERN = re.compile(
    r"(早报|早餐|日报|晚报|周报|一周|FM-Radio|radio|快讯|资讯合集|新闻合集|每日|今日要闻)",
    re.I,
)

BOCHA_WEB_SEARCH = "https://api.bochaai.com/v1/web-search"
SEARCH_TIMEZONE = timezone(timedelta(hours=8))
WEEK_DAYS = 7
MONTH_DAYS = 30
MIN_RECENT_RESULTS = 3


def search_topic_news(query, limit=6, *, days=None):
    """Search the web for recent sources. With no explicit window, widen as needed."""
    query = (query or "").strip()
    if not query:
        raise ValueError("搜索话题不能为空")

    limit = max(1, min(int(limit or 6), 10))
    windows = (days,) if days is not None else (WEEK_DAYS, MONTH_DAYS)
    api_key = (os.getenv("BOCHA_API_KEY") or "").strip()
    if not api_key:
        api_key = (dotenv_values(ROOT_DIR / ".env.local", interpolate=False).get("BOCHA_API_KEY") or "").strip()
    configured = bool(api_key)
    today = datetime.now(SEARCH_TIMEZONE).date()
    items = []
    sources = []
    errors = []

    for window in windows:
        start = today - timedelta(days=window - 1)
        if api_key:
            try:
                source = "博查网页搜索"
                pages = _search_bocha(query, limit, start, today, api_key)
            except (httpx.HTTPError, ValueError):
                errors.append("博查网页搜索暂不可用，已尝试新闻 RSS。请检查 BOCHA_API_KEY 和服务状态。")
                api_key = ""
        if not api_key:
            source, pages, rss_failed = _search_news_rss(query, limit, start, today)
            if rss_failed:
                errors.append("新闻 RSS 暂不可用。")

        if source and source not in sources:
            sources.append(source)
        items = dedupe_topic_items(sorted(items + pages, key=lambda item: bool(item["publishedAt"]), reverse=True))
        if sum(bool(item["publishedAt"]) for item in items) >= min(MIN_RECENT_RESULTS, limit):
            break

    result = {"query": query, "source": " + ".join(sources), "items": items[:limit], "windowDays": window}
    if not items and not configured:
        errors.append("配置 BOCHA_API_KEY 可启用博查网页搜索。")
    if errors:
        result["error"] = " ".join(dict.fromkeys(errors))
    return result


def search_editorial_news(queries, limit=6):
    """Search a few evidence-backed topics separately and keep relevant results."""
    queries = list(dict.fromkeys(query for query in queries if query))[:3]
    if not queries:
        raise ValueError("缺少有效的账号选题查询")
    per_query = max(3, min(int(limit), 6))
    with ThreadPoolExecutor(max_workers=len(queries), thread_name_prefix="editorial-search") as executor:
        batches = list(executor.map(lambda query: search_topic_news(query, per_query), queries))
    ranked = []
    for result in batches:
        profile = build_query_profile(result["query"])
        for item in result["items"]:
            title = item["title"].split(" - ", 1)[0]
            score, _ = semantic_title_score(profile, title)
            title_text = normalize_text(title)
            terms = [term for term in result["query"].split() if len(term) >= 2]
            hits = sum(normalize_text(term) in title_text for term in terms)
            if hits >= min(2, len(terms)) or (hits and score >= 1.6):
                ranked.append((score + hits, {**item, "matchedQuery": result["query"]}))
    ranked.sort(key=lambda row: (-row[0], row[1]["title"]))
    items_by_score = [item for _, item in ranked]
    first_by_query = {}
    for item in items_by_score:
        first_by_query.setdefault(item["matchedQuery"], item)
    items = dedupe_topic_items([*first_by_query.values(), *items_by_score])
    errors = " ".join(dict.fromkeys(result["error"] for result in batches if result.get("error")))
    return {"query": "；".join(queries), "queries": queries, "source": " + ".join(dict.fromkeys(
            result["source"] for result in batches if result.get("source"))),
            "items": items[:limit], "windowDays": max(result["windowDays"] for result in batches),
            **({"error": errors} if errors else {})}


def _search_bocha(query, limit, start, today, api_key):
    response = httpx.post(
        BOCHA_WEB_SEARCH,
        headers={"Authorization": f"Bearer {api_key}"},
        json={"query": query, "summary": True, "freshness": f"{start}..{today}", "count": limit},
        timeout=8,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("code", 200) != 200 or not isinstance(payload.get("data"), dict):
        raise ValueError("博查网页搜索响应异常")
    web_pages = payload["data"].get("webPages", {})
    pages = web_pages.get("value", []) if isinstance(web_pages, dict) else []
    if not isinstance(pages, list):
        raise ValueError("博查网页搜索结果格式异常")

    items = []
    for page in pages:
        if not isinstance(page, dict):
            continue
        item = _search_item(page.get("name"), page.get("url"), page.get("siteName"), page.get("datePublished"),
                            page.get("summary") or page.get("snippet"), start, today)
        if item:
            items.append(item)
    return items


def _search_news_rss(query, limit, start, today):
    endpoints = [
        (
            "Bing News RSS",
            "https://www.bing.com/news/search?" + urllib.parse.urlencode({
                "q": query,
                "format": "rss",
                "mkt": "zh-CN",
                "setlang": "zh-CN",
            }),
        ),
        (
            "Google News RSS",
            "https://news.google.com/rss/search?" + urllib.parse.urlencode({
                "q": f"{query} when:{(today - start).days + 1}d",
                "hl": "zh-CN",
                "gl": "CN",
                "ceid": "CN:zh-Hans",
            }),
        ),
    ]

    source_name = ""
    for name, endpoint in endpoints:
        try:
            req = urllib.request.Request(endpoint, headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
            })
            with urllib.request.urlopen(req, timeout=5) as response:
                xml_text = response.read().decode("utf-8", errors="ignore").lstrip()
            root = ET.fromstring(xml_text)
        except (OSError, ET.ParseError, ValueError):
            continue
        if root.find("channel") is None:
            continue
        source_name = name
        items = []
        for node in root.findall("channel/item"):
            site = node.findtext("{http://www.bing.com/news/search}source") or node.findtext("source") or name
            item = _search_item(node.findtext("title"), node.findtext("link"), site, node.findtext("pubDate"),
                                node.findtext("description"), start, today)
            if item:
                items.append(item)
        items = dedupe_topic_items(items)
        if items:
            return name, items[:limit], False
    return source_name, [], not source_name


def _search_item(title, url, site, published_at, snippet, start, today):
    title = html.unescape(title).strip() if isinstance(title, str) else ""
    url = html.unescape(url).strip() if isinstance(url, str) else ""
    try:
        parsed = urllib.parse.urlsplit(url)
        if not title or parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
            return None
    except ValueError:
        return None
    published_day = _publication_day(published_at)
    if published_day and not start <= published_day <= today:
        return None
    return {
        "title": title,
        "url": parsed._replace(fragment="").geturl(),
        "source": (html.unescape(site).strip() if isinstance(site, str) else "") or parsed.hostname,
        "publishedAt": published_day.isoformat() if published_day else "",
        "snippet": re.sub(r"<[^>]+>", "", html.unescape(snippet)).strip()[:1200] if isinstance(snippet, str) else "",
    }


def _publication_day(value):
    if not isinstance(value, str):
        return None
    value = value.strip()
    try:
        return date.fromisoformat(value)
    except ValueError:
        pass
    try:
        published = datetime.fromisoformat(value)
    except ValueError:
        try:
            published = parsedate_to_datetime(value)
        except (ValueError, OverflowError):
            return None
    return published.astimezone(SEARCH_TIMEZONE).date() if published.tzinfo else published.date()


def dedupe_topic_items(items):
    unique = []
    seen_titles, seen_urls = set(), set()
    for item in items:
        title = " ".join(item.get("title", "").split()).casefold()
        url = item.get("url")
        if not title or title in seen_titles or (url and url in seen_urls):
            continue
        seen_titles.add(title)
        if url:
            seen_urls.add(url)
        unique.append(item)
    return unique


def search_local_trend_news(query, limit=6, config=None):
    query_profile = build_query_profile(query)
    paths = []
    paths.extend(glob.glob(os.path.join(TRENDRADAR_DIR, "output", "news", "*.db")))
    paths.extend(glob.glob(os.path.join(TRENDRADAR_DIR, "output", "sqlite", "*.db")))
    db_files = sorted(set(paths), key=os.path.getmtime, reverse=True)
    pool = []
    results = []

    for db_path in db_files[:5]:
        try:
            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            cur = conn.cursor()
            table_names = [row[0] for row in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
            if "news_items" not in table_names:
                conn.close()
                continue
            rows = cur.execute(
                """
                SELECT n.title, n.platform_id, n.rank, n.url, n.mobile_url,
                       COALESCE(p.name, n.platform_id) AS platform_name
                FROM news_items n
                LEFT JOIN platforms p ON p.id = n.platform_id
                ORDER BY n.rank ASC, n.id ASC
                LIMIT 300
                """
            ).fetchall()
            conn.close()
            for row in rows:
                title = row["title"] or ""
                if is_generic_roundup_title(title):
                    continue
                pool.append({
                    "title": title,
                    "url": row["url"] or row["mobile_url"] or "",
                    "source": row["platform_name"] or row["platform_id"] or "TrendRadar",
                    "publishedAt": os.path.basename(db_path).replace(".db", ""),
                    "rank": int(row["rank"] or 999),
                })
        except Exception:
            continue

    llm_results = llm_rank_local_trends(query, pool, limit, config)
    if llm_results:
        return {"query": query, "source": "TrendRadar Semantic DB", "items": llm_results}

    for item in pool:
        score, reason = semantic_title_score(query_profile, item["title"])
        if score <= 0:
            continue
        results.append({
            "title": item["title"],
            "url": item["url"],
            "source": item["source"],
            "publishedAt": item["publishedAt"],
            "snippet": f"TrendRadar 本地热点库相似度 {score:.2f}（{reason}），热榜排名 #{item['rank']}",
            "_score": score,
            "_rank": item["rank"],
        })

    results.sort(key=lambda item: (-item["_score"], item["_rank"]))
    for item in results:
        item.pop("_score", None)
        item.pop("_rank", None)
    return {"query": query, "source": "TrendRadar Local DB", "items": results[:limit]}


def llm_rank_local_trends(query, pool, limit, config=None):
    if not pool or not config:
        return []
    provider = config.get("provider")
    if not provider or provider == "mock":
        return []
    if provider != "custom" and not config.get("apiKey"):
        return []

    candidates = pool[:180]
    lines = [
        f"{idx}\t[{item['source']}#{item['rank']}] {item['title']}"
        for idx, item in enumerate(candidates)
    ]
    prompt = (
        "你在 TrendRadar 本地热榜标题池中做语义召回。给定检索意图和一批热点标题，"
        "请选择能直接作为该账号内容素材的真实热点。不要只看字面包含，也要考虑同义表达、上位/下位话题、公共议题关联；"
        "但必须能清楚说明它和检索意图的关系。泛资讯合集、早报/早餐/FM-Radio/日报/快讯类标题，"
        "除非标题本身出现明确相关事件，否则一律不要选择。\n\n"
        f"【检索意图】{query}\n\n"
        "【候选热点】\n"
        + "\n".join(lines)
        + f"\n\n最多选择 {limit} 条。只输出 JSON："
        '{"picks":[{"index":0,"reason":"相关原因，一句话"}]}'
    )
    try:
        raw = call_llm(
            provider,
            config.get("modelName"),
            config.get("apiKey"),
            config.get("baseUrl"),
            prompt,
            "你只输出合法 JSON，不要输出 markdown。",
        )
        data = parse_json_object(raw)
        picks = data.get("picks") if isinstance(data, dict) else []
    except Exception:
        return []

    results = []
    seen = set()
    for pick in picks or []:
        if not isinstance(pick, dict):
            continue
        idx = pick.get("index")
        if not isinstance(idx, int) or idx < 0 or idx >= len(candidates) or idx in seen:
            continue
        seen.add(idx)
        item = candidates[idx]
        if is_generic_roundup_title(item["title"]):
            continue
        reason = str(pick.get("reason") or "语义相关").strip()
        results.append({
            "title": item["title"],
            "url": item["url"],
            "source": item["source"],
            "publishedAt": item["publishedAt"],
            "snippet": f"TrendRadar 本地热榜语义匹配：{reason}，热榜排名 #{item['rank']}",
        })
        if len(results) >= limit:
            break
    return results


def is_generic_roundup_title(title):
    return bool(GENERIC_ROUNDUP_PATTERN.search(str(title or "")))


def parse_json_object(text):
    clean = (text or "").strip()
    if "```json" in clean:
        clean = clean.split("```json", 1)[1].split("```", 1)[0].strip()
    elif "```" in clean:
        clean = clean.split("```", 1)[1].split("```", 1)[0].strip()
    return json.loads(clean)


def build_query_profile(query):
    text = normalize_text(query)
    terms = tokenize_text(text)
    return {
        "text": text,
        "terms": terms,
        "ngrams": char_ngrams(text),
    }


def normalize_text(text):
    return re.sub(r"\s+", "", str(text or "").lower())


def tokenize_text(text):
    raw = str(text or "")
    tokens = []
    if jieba is not None:
        tokens.extend([x.strip().lower() for x in jieba.lcut(raw) if len(x.strip()) >= 2])
    tokens.extend([x.lower() for x in re.findall(r"[\u4e00-\u9fffA-Za-z0-9]{2,16}", raw)])
    cleaned = []
    for token in tokens:
        token = normalize_text(token)
        if 2 <= len(token) <= 16 and token not in cleaned:
            cleaned.append(token)
    return cleaned


def char_ngrams(text, min_n=2, max_n=3):
    text = normalize_text(text)
    grams = set()
    for n in range(min_n, max_n + 1):
        if len(text) < n:
            continue
        grams.update(text[i:i + n] for i in range(len(text) - n + 1))
    return grams


def semantic_title_score(query_profile, title):
    title_text = normalize_text(title)
    if not query_profile["text"] or not title_text:
        return 0, ""

    title_terms = tokenize_text(title_text)
    title_grams = char_ngrams(title_text)
    query_terms = query_profile["terms"]
    query_grams = query_profile["ngrams"]

    exact_hits = [term for term in query_terms if term and term in title_text]
    term_overlap = len(set(query_terms) & set(title_terms))

    fuzzy_hits = 0
    for query_term in query_terms:
        best = max(
            [SequenceMatcher(None, query_term, title_term).ratio() for title_term in title_terms] or [0]
        )
        if best >= 0.62:
            fuzzy_hits += 1

    ngram_similarity = 0
    if query_grams and title_grams:
        ngram_similarity = len(query_grams & title_grams) / max(1, len(query_grams | title_grams))

    full_similarity = SequenceMatcher(None, query_profile["text"], title_text).ratio()

    score = (
        len(exact_hits) * 1.0
        + term_overlap * 0.75
        + fuzzy_hits * 0.45
        + ngram_similarity * 2.4
        + full_similarity * 0.8
    )

    if score < 0.42:
        return 0, ""

    reasons = []
    if exact_hits:
        reasons.append(f"直接命中 {'、'.join(exact_hits[:3])}")
    if term_overlap:
        reasons.append("分词相近")
    if fuzzy_hits:
        reasons.append("模糊词形相近")
    if ngram_similarity >= 0.08 or full_similarity >= 0.32:
        reasons.append("标题整体相似")
    return round(score, 4), "、".join(reasons) or "语义相似"
