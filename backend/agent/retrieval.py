"""Account-scoped source chunks, local BM25 retrieval and citation provenance.

Only original materials enter this index. Generated drafts, search snippets,
memory and model analyses are deliberately excluded from the evidence corpus.
"""
from collections import Counter
import hashlib
import json
import math
import re


SOURCE_KINDS = {"post", "account_article", "reference_source"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS source_documents(
    artifact_id TEXT PRIMARY KEY, account_id TEXT NOT NULL, source_key TEXT NOT NULL,
    data TEXT NOT NULL, UNIQUE(account_id, source_key)
);
CREATE INDEX IF NOT EXISTS source_document_account ON source_documents(account_id);
CREATE TABLE IF NOT EXISTS source_chunks(
    id TEXT PRIMARY KEY, artifact_id TEXT NOT NULL, account_id TEXT NOT NULL,
    start INTEGER NOT NULL, end INTEGER NOT NULL, length INTEGER NOT NULL, text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS source_chunk_account ON source_chunks(account_id);
CREATE TABLE IF NOT EXISTS source_terms(
    term TEXT NOT NULL, chunk_id TEXT NOT NULL, frequency INTEGER NOT NULL,
    PRIMARY KEY(term, chunk_id)
);
"""


def tokens(text):
    result = []
    for run in re.findall(r"[a-z0-9_]+|[\u3400-\u9fff]+", text.lower()):
        if "\u3400" <= run[0] <= "\u9fff":
            result.extend(run[i:i+2] for i in range(len(run)-1))
            if len(run) == 1:
                result.append(run)
        else:
            result.append(run)
    return result


def chunks(text, size=800, overlap=120):
    """Keep exact character offsets, including whitespace and punctuation."""
    start = 0
    while start < len(text):
        end = min(start + size, len(text))
        if end < len(text):
            boundaries = [text.rfind(mark, start + size // 2, end) for mark in ("\n", "。", "！", "？")]
            boundary = max(boundaries)
            if boundary >= 0:
                end = boundary + 1
        if text[start:end].strip():
            yield start, end, text[start:end]
        if end == len(text):
            break
        start = max(start + 1, end - overlap)


def index_artifact(db, artifact):
    if artifact["kind"] not in SOURCE_KINDS:
        return
    raw = artifact["content"]
    body = raw if isinstance(raw, dict) else {"content": raw}
    text = body.get("content", "")
    if not isinstance(text, str) or not text.strip():
        return
    provenance = artifact.get("provenance", {})
    title = str(body.get("title") or "未命名材料")[:1000]
    url = str(body.get("url") or provenance.get("url") or "")
    key = hashlib.sha256((artifact["kind"] + "\0" + url + "\0" + text).encode()).hexdigest()
    metadata = {"title": title, "url": url, "sourceType": artifact["kind"],
                "complete": body.get("complete", True), "provenance": provenance}
    inserted = db.execute("INSERT OR IGNORE INTO source_documents VALUES(?,?,?,?)",
                          (artifact["id"], artifact["accountId"], key, json.dumps(metadata, ensure_ascii=False))).rowcount
    if not inserted:
        return
    for start, end, part in chunks(text):
        chunk_id = "chunk_" + hashlib.sha256(f"{artifact['id']}:{start}:{end}".encode()).hexdigest()[:24]
        counts = Counter(tokens(part)) + Counter({term: count * 2 for term, count in Counter(tokens(title)).items()})
        db.execute("INSERT INTO source_chunks VALUES(?,?,?,?,?,?,?)",
                   (chunk_id, artifact["id"], artifact["accountId"], start, end, sum(counts.values()), part))
        db.executemany("INSERT INTO source_terms VALUES(?,?,?)", ((term, chunk_id, count) for term, count in counts.items()))


def bm25_term(total, df, frequency, length, average):
    idf = math.log(1 + (total - df + .5) / (df + .5))
    return idf * frequency * 2.2 / (frequency + 1.2 * (.25 + .75 * length / max(average, 1)))


def search(db, account_id, query, limit=5, *, excluded_urls=()):
    terms = list(dict.fromkeys(tokens(query)))[:128]
    if not terms:
        return []
    total, average = db.execute("SELECT count(*),avg(length) FROM source_chunks WHERE account_id=?", (account_id,)).fetchone()
    if not total:
        return []
    marks = ",".join("?" for _ in terms)
    rows = db.execute(f"""SELECT t.term,t.frequency,c.* FROM source_terms t
        JOIN source_chunks c ON c.id=t.chunk_id JOIN artifacts a ON a.id=c.artifact_id AND a.account_id=c.account_id
        WHERE c.account_id=? AND t.term IN ({marks})""", (account_id, *terms)).fetchall()
    frequencies = Counter(row["term"] for row in rows)
    scores, matched = {}, {}
    for row in rows:
        tf, length = row["frequency"], row["length"]
        score = bm25_term(total, frequencies[row["term"]], tf, length, average)
        scores[row["id"]] = scores.get(row["id"], 0) + score
        matched[row["id"]] = row
    results = []
    for chunk_id in sorted(scores, key=lambda key: (-scores[key], key)):
        row = matched[chunk_id]
        if any(item["artifactId"] == row["artifact_id"] and
               min(item["end"], row["end"]) - max(item["start"], row["start"]) > (row["end"]-row["start"]) / 2
               for item in results):
            continue
        item = read_chunk(db, account_id, chunk_id)
        if item["url"] in excluded_urls:
            continue
        results.append({**item, "score": round(scores[chunk_id], 6)})
        if len(results) >= limit:
            break
    return results


def read_chunk(db, account_id, chunk_id):
    row = db.execute("""SELECT c.*,d.data,a.data AS artifact_data FROM source_chunks c
        JOIN source_documents d ON d.artifact_id=c.artifact_id AND d.account_id=c.account_id
        JOIN artifacts a ON a.id=c.artifact_id AND a.account_id=c.account_id
        WHERE c.id=? AND c.account_id=?""", (chunk_id, account_id)).fetchone()
    if not row:
        raise ValueError("来源片段不存在或不属于当前账号")
    raw = json.loads(row["artifact_data"])["content"]
    original = raw.get("content", "") if isinstance(raw, dict) else raw
    if not isinstance(original, str) or original[row["start"]:row["end"]] != row["text"]:
        raise ValueError("来源片段与保存的原文不一致，请恢复原始材料")
    return {**json.loads(row["data"]), "id": row["id"], "chunkId": row["id"], "artifactId": row["artifact_id"],
            "start": row["start"], "end": row["end"], "text": row["text"], "provesFact": False}


def attach_citations(task, items):
    sources = task.setdefault("sources", [])
    indexed = {item["chunkId"]: item for item in sources if item.get("chunkId")}
    number = max((int(key[2:]) for source in sources if
                  (key := source.get("citationKey", "")).startswith("资料") and key[2:].isdigit()), default=0)
    for item in items:
        current = indexed.get(item["chunkId"])
        if current is None:
            number += 1
            current = {**item, "citationKey": f"资料{number}"}
            indexed[item["chunkId"]] = current
            sources.append(current)
        item["citationKey"] = current["citationKey"]
        item["citationMarker"] = f"[{current['citationKey']}]"


def citations_for(text, execution, store, account_id):
    """Accept references only to exact evidence visible to this execution."""
    visible = {}
    for message in execution["messages"]:
        if message.get("role") not in {"user", "tool"}:
            continue
        # The first user message is the host-built context; later user messages
        # are format correction notices, never evidence supplied by a model.
        if message["role"] == "user" and message is not execution["messages"][0]:
            continue
        try:
            payload = json.loads(message.get("content", ""))
        except (ValueError, TypeError):
            continue
        if not isinstance(payload, dict):
            continue
        for item in payload.get("sources", []) + payload.get("items", []):
            if isinstance(item, dict) and item.get("citationKey") and item.get("chunkId"):
                visible[item["citationKey"]] = item
    citations = []
    for match in re.finditer(r"\[资料(\d+)\]", text):
        key = "资料" + match[1]
        item = visible.get(key)
        if not item:
            raise ValueError("引用了本轮未提供的资料，请先检索来源并使用返回的引用标记")
        chunk = store.source_chunk(account_id, item["chunkId"])
        if chunk["text"] != item.get("text"):
            raise ValueError("来源片段与本轮证据不一致")
        citations.append({**chunk, "citationKey": key, "marker": match[0],
                          "draftStart": match.start(), "draftEnd": match.end()})
    return citations
