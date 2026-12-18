"""Scoped episodic and long-term memory retrieval and explicit feedback."""
import hashlib
import json
import logging
import math
import os
import re
import time
import unicodedata
from collections import Counter
from typing import Literal

import httpx
from langchain_core.embeddings import Embeddings
from pydantic import BaseModel, Field

from backend.agent.retrieval import bm25_term, tokens


LOGGER = logging.getLogger(__name__)
LOCAL_VECTOR = "local-subword-v1"
CONFIDENCE = {"user_explicit": .98, "user_accepted": .90}
TERM_STATS = {"searchTerms", "termFrequency", "fingerprint"}
MEMORY_KINDS = {"长期偏好": "preference", "长期观点": "viewpoint", "写作策略": "strategy", "风格特征": "style"}


class MemoryScope(BaseModel):
    user_id: str
    account_id: str
    platform: str


class MemoryUpdate(BaseModel):
    operation: Literal["ADD", "UPDATE", "DELETE", "NOOP"]
    key: str | None = Field(default=None, max_length=100)
    text: str | None = Field(default=None, max_length=8000)
    memory_id: str | None = None
    kind: Literal["preference", "viewpoint", "strategy", "style"] = "preference"


def fingerprint(text):
    normalized = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    return hashlib.sha256(normalized.encode()).hexdigest()


def index_view(item):
    return {**{key: value for key, value in item.items() if key not in TERM_STATS},
            "memoryLayer": "episodic" if item["kind"] == "episode" else "long_term",
            "confidence": item.get("confidence", CONFIDENCE.get(item.get("source"), .7))}


def unit(vector):
    if not vector or len(vector) > 8192 or any(not math.isfinite(x) for x in vector):
        raise ValueError("无效记忆向量")
    length = math.sqrt(sum(x * x for x in vector))
    return [x / length for x in vector] if length else vector


def feature_bucket(value):
    value = int.from_bytes(hashlib.blake2s(value.encode(), digest_size=4).digest())
    return divmod(value, 384)


class LocalEmbeddings(Embeddings):
    """Offline dense subword similarity for both Chinese and Latin text."""
    def embed_query(self, text):
        features = Counter("word:" + token for token in tokens(text[:8000]))
        for word in re.findall(r"[\u3400-\u9fff]{2,}|[a-z0-9]{3,}", text[:8000].lower()):
            features.update("tri:" + word[i:i+3] for i in range(len(word)-2))
        vector = [0.0] * 384
        for value, count in features.items():
            sign, position = feature_bucket(value)
            vector[position] += (1 if sign % 2 else -1) * (1 + math.log(count))
        return unit(vector)

    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]


class ApiEmbeddings(Embeddings):
    def __init__(self, endpoint, model, key):
        self.endpoint = endpoint.rstrip("/") + "/embeddings"
        self.model = model
        self.key = key
        self.namespace = "api-" + fingerprint(self.endpoint + "\n" + model)[:24]

    @classmethod
    def configured(cls):
        endpoint = os.environ.get("XTRANSFER_EMBEDDING_BASE_URL", "").strip()
        model = os.environ.get("XTRANSFER_EMBEDDING_MODEL", "").strip()
        return cls(endpoint, model, os.environ.get("XTRANSFER_EMBEDDING_API_KEY", "")) if endpoint and model else None

    def embed_documents(self, texts):
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        response = httpx.post(self.endpoint, headers=headers, json={"model": self.model, "input": texts}, timeout=4.0)
        response.raise_for_status()
        rows = sorted(response.json()["data"], key=lambda item: item["index"])
        if [row["index"] for row in rows] != list(range(len(texts))):
            raise ValueError("嵌入服务返回的向量索引不完整")
        return [unit(row["embedding"]) for row in rows]

    def embed_query(self, text):
        return self.embed_documents([text])[0]


def bm25(items, query):
    query_terms = set(tokens(query[:4000]))
    frequencies = {item["id"]: item.get("termFrequency") or dict.fromkeys(item.get("searchTerms", []), 1)
                   for item in items}
    df = Counter(term for counts in frequencies.values() for term in counts if term in query_terms)
    lengths = {identifier: sum(value.values()) for identifier, value in frequencies.items()}
    avg = sum(lengths.values()) / max(1, len(items))
    scores = {}
    for identifier, counts in frequencies.items():
        scores[identifier] = sum(bm25_term(len(items), df[term], counts[term], lengths[identifier], avg)
                                 for term in query_terms & counts.keys())
    return sorted((key for key in scores if scores[key] > 0), key=lambda key: (-scores[key], key))


def scope_for(db, user_id, account_id, platform=None, write=False):
    row = db.execute("SELECT user_id,platform FROM memory_scopes WHERE account_id=?", (account_id,)).fetchone()
    normalized = str(platform).strip().lower() if platform else ""
    if row:
        if row["user_id"] != user_id or (normalized and row["platform"] and normalized != row["platform"]):
            raise ValueError("记忆不属于当前用户、当前账号或平台")
        if write and normalized and not row["platform"]:
            db.execute("UPDATE memory_scopes SET platform=? WHERE account_id=?", (normalized, account_id))
        return MemoryScope(user_id=user_id, account_id=account_id, platform=row["platform"] or normalized)
    scope = MemoryScope(user_id=user_id, account_id=account_id, platform=normalized)
    if write:
        db.execute("INSERT INTO memory_scopes VALUES(?,?,?)", (scope.account_id, scope.user_id, scope.platform))
    return scope


class MemoryManager:
    def __init__(self, store):
        self.store = store
        self.embeddings = ApiEmbeddings.configured()
        self.local = LocalEmbeddings()

    def from_feedback(self, account_id, text, task_id, remember=False, key=None):
        text = text.strip()
        kinds = "|".join(MEMORY_KINDS)
        delete = re.fullmatch(rf"(?:请)?(?:忘记|删除|取消)({kinds})[\[【]([^\]】]+)[\]】][。！]?", text)
        update = re.fullmatch(rf"(?:请)?(?:更新|设置|记住)({kinds})[\[【]([^\]】]+)[\]】][：:]\s*(.+)", text, re.S)
        permanent = re.fullmatch(r"(?:请)?(?:记住|长期偏好|以后每次|今后每次)[：:]\s*(.+)", text, re.S)
        if delete:
            intent = MemoryUpdate(operation="DELETE", kind=MEMORY_KINDS[delete[1]], key=delete[2].strip())
        elif update:
            intent = MemoryUpdate(operation="UPDATE", kind=MEMORY_KINDS[update[1]], key=update[2].strip(), text=update[3])
        elif permanent:
            intent = MemoryUpdate(operation="ADD", text=permanent[1])
        elif remember and not re.match(
                r"^(?:(?:请|帮我|把|仅限|仅|只|用于|针对)\s*)*(?:这次|本次|本篇|本轮|这篇|当前稿)", text):
            intent = MemoryUpdate(operation="ADD", text=text, key=key)
        else:
            intent = MemoryUpdate(operation="NOOP")
        return self.apply(account_id, intent, task_id)

    def apply(self, account_id, update, task_id=None):
        if update.operation == "NOOP":
            return {"operation": "NOOP"}
        if update.operation == "DELETE":
            if update.memory_id:
                return {**self.store.archive_memory(account_id, update.memory_id), "operation": "DELETE"}
            with self.store.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                scope_for(db, self.store.user_id, account_id)
                changed = db.execute("""UPDATE memories SET status='archived'
                    WHERE account_id=? AND kind=? AND memory_key=? AND status='active'""",
                                     (account_id, update.kind, update.key)).rowcount
            return {"operation": "DELETE" if changed else "NOOP", "key": update.key}
        return self.store.put_memory(account_id, update.text, update.key, kind=update.kind, task_id=task_id)

    def rank(self, db, scope, items, query, limit):
        if not query or not items:
            return items[:limit]
        lexical = bm25(items, query)
        dense = self.dense(db, scope, items, query)
        ranks = Counter()
        for ranked in (lexical, dense):
            for position, identifier in enumerate(ranked[:max(20, limit * 3)], start=1):
                ranks[identifier] += 1 / (60 + position)
        now = time.time()

        def score(item):
            days = max(0, now - item["updatedAt"]) / 86400
            confidence = index_view(item)["confidence"]
            return 30 * ranks[item["id"]] + .11 * confidence + .08 / (1 + days / 30)

        candidates = [item for item in items if ranks[item["id"]] or item["kind"] != "episode"]
        return sorted(candidates, key=score, reverse=True)[:limit]

    def dense(self, db, scope, items, query):
        if self.embeddings:
            try:
                query_vector = self.embeddings.embed_query(query[:2000])
                vectors = self.vectors(db, scope, items, self.embeddings, self.embeddings.namespace)
                return self.similar(vectors, query_vector, .30)
            except (httpx.HTTPError, KeyError, TypeError, ValueError, OverflowError):
                LOGGER.warning("Memory embedding endpoint unavailable. Using local subword vectors.")
        query_vector = self.local.embed_query(query[:4000])
        vectors = self.vectors(db, scope, items, self.local, LOCAL_VECTOR)
        return self.similar(vectors, query_vector, .12)

    def vectors(self, db, scope, items, embedding, namespace):
        rows = db.execute("""SELECT v.memory_id,v.vector FROM memory_vectors v JOIN memories m
                ON m.id=v.memory_id WHERE m.account_id=? AND m.status='active' AND v.model=?""",
                          (scope.account_id, namespace)).fetchall()
        vectors = {row[0]: json.loads(row[1]) for row in rows}
        missing = [item for item in items if item["id"] not in vectors]
        if embedding is not self.local:
            missing = missing[:64]
        computed = []
        for start in range(0, len(missing), 16):
            batch = missing[start:start+16]
            texts = [item["summary"] if embedding is not self.local else
                     " ".join((item.get("termFrequency") or dict.fromkeys(item.get("searchTerms", []), 1)))
                     for item in batch]
            for item, vector in zip(batch, embedding.embed_documents(texts), strict=True):
                vectors[item["id"]] = vector
                computed.append((item["id"], namespace, json.dumps(vector, separators=(",", ":"))))
        if computed:
            db.executemany("""INSERT OR IGNORE INTO memory_vectors
                SELECT ?,?,? WHERE EXISTS (SELECT 1 FROM memories WHERE id=? AND status='active')""",
                           ((*value, value[0]) for value in computed))
        return vectors

    @staticmethod
    def similar(vectors, query, minimum):
        scores = {identifier: sum(a * b for a, b in zip(vector, query))
                  for identifier, vector in vectors.items() if len(vector) == len(query)}
        return sorted((key for key in scores if scores[key] >= minimum), key=lambda key: (-scores[key], key))
