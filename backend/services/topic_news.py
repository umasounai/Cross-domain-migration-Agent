import glob
import html
import os
import re
import sqlite3
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from backend.settings import TRENDRADAR_DIR


def search_topic_news(query, limit=6):
    query = (query or "").strip()
    if not query:
        raise ValueError("搜索话题不能为空")

    limit = max(1, min(int(limit or 6), 10))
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
                "q": query,
                "hl": "zh-CN",
                "gl": "CN",
                "ceid": "CN:zh-Hans",
            }),
        ),
    ]

    last_error = ""
    root = None
    source_name = ""
    for name, endpoint in endpoints:
        try:
            req = urllib.request.Request(endpoint, headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"
            })
            with urllib.request.urlopen(req, timeout=5) as response:
                xml_text = response.read().decode("utf-8", errors="ignore").lstrip()
            if not xml_text.startswith("<"):
                raise ValueError("搜索服务返回的不是 RSS/XML")
            root = ET.fromstring(xml_text)
            source_name = name
            break
        except Exception as e:
            last_error = str(e)

    if root is None:
        fallback = search_local_trend_news(query, limit)
        fallback["error"] = f"实时 RSS 暂不可用，已回退到 TrendRadar 本地热点库: {last_error}"
        return fallback

    channel = root.find("channel")
    items = []
    if channel is not None:
        for item in channel.findall("item")[:limit]:
            title = html.unescape(item.findtext("title") or "").strip()
            link = html.unescape(item.findtext("link") or "").strip()
            pub_date = html.unescape(item.findtext("pubDate") or "").strip()
            desc_raw = item.findtext("description") or ""
            desc = re.sub(r"<[^>]+>", "", html.unescape(desc_raw)).strip()
            source = ""
            source_el = item.find("{http://www.bing.com/news/search}source")
            if source_el is not None and source_el.text:
                source = html.unescape(source_el.text).strip()
            items.append({
                "title": title,
                "url": link,
                "source": source or "Bing News",
                "publishedAt": pub_date,
                "snippet": desc,
            })

    if not items:
        fallback = search_local_trend_news(query, limit)
        fallback["error"] = "实时 RSS 没有返回可用结果，已回退到 TrendRadar 本地热点库"
        return fallback
    return {"query": query, "source": source_name, "items": items}


def search_local_trend_news(query, limit=6):
    terms = [x for x in re.findall(r"[\u4e00-\u9fffA-Za-z0-9]{2,16}", query or "") if x]
    paths = []
    paths.extend(glob.glob(os.path.join(TRENDRADAR_DIR, "output", "news", "*.db")))
    paths.extend(glob.glob(os.path.join(TRENDRADAR_DIR, "output", "sqlite", "*.db")))
    db_files = sorted(set(paths), key=os.path.getmtime, reverse=True)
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
                score = sum(1 for term in terms if term.lower() in title.lower())
                if score <= 0:
                    continue
                results.append({
                    "title": title,
                    "url": row["url"] or row["mobile_url"] or "",
                    "source": row["platform_name"] or row["platform_id"] or "TrendRadar",
                    "publishedAt": os.path.basename(db_path).replace(".db", ""),
                    "snippet": f"TrendRadar 本地热点库匹配 {score} 个话题关键词，热榜排名 #{row['rank']}",
                    "_score": score,
                    "_rank": int(row["rank"] or 999),
                })
        except Exception:
            continue

    results.sort(key=lambda item: (-item["_score"], item["_rank"]))
    for item in results:
        item.pop("_score", None)
        item.pop("_rank", None)
    return {"query": query, "source": "TrendRadar Local DB", "items": results[:limit]}
