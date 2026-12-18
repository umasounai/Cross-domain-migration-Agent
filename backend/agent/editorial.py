"""Evidence from an account's own articles for discovery and writing."""
import re
import unicodedata
from collections import Counter
from statistics import median

from backend.agent.retrieval import tokens


HISTORY_LIMIT = 24
EDITORIAL_PREAMBLE = re.compile(r"^\s*(?:#{1,6}\s*)?(?:"
                               r"文章已有问题与分析重点|当前问题|修订思路|修改计划|修改说明|"
                               r"(?:以下|下面)(?:是|为).{0,12}(?:修订思路|修改说明|分析重点))\s*[：:\n]|"
                               r"^\s*文章已有问题与分析重点如下[：:]")
DOMAIN_SIGNALS = (
    ("文学阅读与思想评论", r"小说|卡夫卡|王小波|杂文|诗歌|文学|译本|鲁迅|读书|作家|哲学",
     ("小说 文学评论 新译本", "作家 文学争论 阅读")),
    ("游戏与社群文化", r"游戏|玩家|米哈游|原神|崩坏|社区文化|电子竞技|二次元",
     ("游戏 玩家 社区争议", "游戏创作 玩家评价 社群")),
    ("AI 产品与技术评测", r"(?<![A-Za-z])AI(?![A-Za-z])|人工智能|大模型|模型|语音合成|评测|算法|生成式",
     ("AI模型 评测 排行榜", "人工智能 产品 发布 技术争议")),
    ("社会现象与公共讨论", r"社会现象|公共讨论|教育|就业|消费|社会文化|性别|舆论",
     ("社会现象 公共讨论 争议",)),
)


def author_key(value):
    if not isinstance(value, str):
        return ""
    clean = "".join(c for c in unicodedata.normalize("NFKC", value) if unicodedata.category(c) != "Cf")
    return " ".join(clean.split()).casefold()


def verified_history(articles, expected_author=""):
    records = [item for item in articles if isinstance(item, dict) and str(item.get("content") or "").strip()]
    expected = author_key(expected_author)
    if not expected:
        authors = Counter(filter(None, (author_key(item.get("author")) for item in records)))
        if authors:
            candidate, count = authors.most_common(1)[0]
            if count > sum(authors.values()) / 2:
                expected = candidate
    if expected:
        records = [item for item in records if not author_key(item.get("author")) or author_key(item["author"]) == expected]
    elif any(author_key(item.get("author")) for item in records):
        # Conflicting named authors with no known owner are not style evidence.
        records = [item for item in records if not author_key(item.get("author"))]
    unique = {}
    for item in records:
        key = item.get("url") or re.sub(r"\s+", " ", item["content"][:240])
        unique.setdefault(key, item)
    return list(unique.values())[:HISTORY_LIMIT]


def editorial_profile(profile):
    raw = profile.get("articles") or []
    articles = verified_history(raw, profile.get("authorName", ""))
    entries = [(item, item["title"]) for item in articles if isinstance(item.get("title"), str) and
               item["title"] not in {"", "用户代表帖子", "账号历史文章", "未命名内容"}]
    domains = []
    covered = set()
    known_titles = {title for _, title in entries}
    for entry in profile.get("editorialDomains") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            continue
        if not isinstance(entry.get("sampleTitles"), list) or not isinstance(entry.get("queries"), list):
            continue
        evidence = [title for title in entry["sampleTitles"] if isinstance(title, str) and title in known_titles]
        queries = [query.strip()[:80] for query in entry["queries"] if isinstance(query, str) and query.strip()]
        if evidence and queries:
            domains.append({"name": entry["name"][:60], "sampleTitles": evidence[:4], "queries": queries[:2],
                            "support": len(set(evidence))})
            covered.update(evidence)
    for name, signal, queries in DOMAIN_SIGNALS:
        matches = [title for item, title in entries if title not in covered and
                   (re.search(signal, title, re.I) or (len(entries) <= 2 and re.search(signal, item["content"][:240], re.I)))]
        if matches:
            domains.append({"name": name, "sampleTitles": matches[:4], "queries": list(queries), "support": len(matches)})
            covered.update(matches)
    for _, title in entries:
        if title not in covered and len(domains) < 4:
            focus = re.split(r"[：:｜|，,？?]", title, maxsplit=1)[0][:28].strip()
            if len(focus) >= 4:
                domains.append({"name": focus, "sampleTitles": [title], "queries": [focus], "support": 1})

    paragraphs = [p.strip() for article in articles for p in re.split(r"\n\s*\n", article["content"]) if p.strip()]
    style = {}
    if paragraphs:
        style = {"sampleCount": len(articles), "medianParagraphChars": int(median(map(len, paragraphs))),
                 "articlesWithMarkdownHeadings": sum(bool(re.search(r"(?m)^#{1,6}\s", x["content"])) for x in articles),
                 "articlesWithFirstPersonReasoning": sum(bool(re.search(r"我(?:认为|以为|想|注意到|倒是)", x["content"])) for x in articles),
                 "articlesWithCornerQuotes": sum("「" in x["content"] for x in articles)}
    excluded = [item.get("title", "") for item in raw if isinstance(item, dict) and not any(
        (item.get("url") and item["url"] == article.get("url")) or item.get("content") == article.get("content")
        for article in articles
    )] if len(raw) <= HISTORY_LIMIT else []
    return {"domains": sorted(domains, key=lambda item: -item["support"])[:5], "style": style, "excludedTitles": excluded}


def topic_queries(profile, request):
    sources = editorial_profile(profile)["domains"]
    if not sources:
        return []
    if not re.search(r"账号画像|我的账号|账号领域|适合.{0,10}(?:写|账号)|继续.{0,8}(?:热门|热点|选题)", request):
        return []
    if re.search(r"领域[：:]|关于|围绕|只看|聚焦", request):
        return []
    return [item["queries"][0] for item in sources[:3]]


def sample_excerpt(text, byte_limit):
    raw = text.encode("utf-8")
    if len(raw) <= byte_limit:
        return text
    marker = "\n\n〔省略部分原文〕\n\n"
    share = (byte_limit - 2 * len(marker.encode("utf-8"))) // 3
    start = (len(raw) - share) // 2
    return marker.join(part.decode("utf-8", errors="ignore")
                       for part in (raw[:share], raw[start:start+share], raw[-share:]))


def style_examples(profile, request, limit=3):
    history = verified_history(profile.get("articles") or [], profile.get("authorName", ""))
    query = set(tokens(request[:1400]))
    counts = Counter(term for item in history for term in set(tokens(str(item.get("title", "")))))
    def relevance(item):
        title = set(tokens(str(item.get("title", ""))))
        opening = set(tokens(item["content"][:950]))
        return sum(2 / counts[term] for term in query & title) + .25 * len(query & opening)

    ranked = sorted(history, key=relevance, reverse=True)
    examples = []
    for item in ranked[:limit]:
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", item["content"]) if p.strip()]
        middle = paragraphs[len(paragraphs) // 2] if len(paragraphs) > 2 else ""
        examples.append({"title": item.get("title"), "url": item.get("url"),
                         "opening": "\n\n".join(paragraphs[:3])[:470],
                         "development": middle[:225], "ending": paragraphs[-1][:220] if len(paragraphs) > 1 else ""})
    return examples
