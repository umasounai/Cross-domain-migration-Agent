"""SQLite task checkpoints, account-scoped memory, artifacts and audit events.

Provider credentials are request-local and must never be passed to this store.
"""
import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from backend.settings import ROOT_DIR
from backend.agent.memory import MemoryFiles, working_memory
from backend.agent.memory_manager import LOCAL_VECTOR, MemoryManager, fingerprint, index_view, scope_for
from backend.agent import retrieval


def new_id(prefix):
    return f"{prefix}_{uuid.uuid4().hex}"


def dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class Store:
    def __init__(self, path=None, *, user_id=None):
        self.path = Path(path or os.environ.get("XTRANSFER_AGENT_DB", ROOT_DIR / "agent_data" / "agent.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.memory_files = MemoryFiles(self.path.parent / "memory")
        self.user_id = user_id or os.environ.get("XTRANSFER_USER_ID") or "local"
        self.memory = MemoryManager(self)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS accounts(id TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, account_id TEXT NOT NULL, updated REAL NOT NULL, data TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS task_account ON tasks(account_id, updated);
                CREATE TABLE IF NOT EXISTS artifacts(id TEXT PRIMARY KEY, account_id TEXT NOT NULL, task_id TEXT, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS memories(id TEXT PRIMARY KEY, account_id TEXT NOT NULL, kind TEXT NOT NULL, memory_key TEXT NOT NULL, status TEXT NOT NULL, updated REAL NOT NULL, data TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS memory_account ON memories(account_id, status);
                CREATE TABLE IF NOT EXISTS memory_scopes(
                    account_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, platform TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS memory_vectors(
                    memory_id TEXT NOT NULL, model TEXT NOT NULL, vector TEXT NOT NULL, PRIMARY KEY(memory_id,model)
                );
                CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS executions(
                    id TEXT PRIMARY KEY, task_id TEXT NOT NULL, status TEXT NOT NULL,
                    updated REAL NOT NULL, request_key TEXT, data TEXT NOT NULL,
                    UNIQUE(task_id, request_key)
                );
                CREATE INDEX IF NOT EXISTS execution_task ON executions(task_id, updated);
                CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY, account_id TEXT NOT NULL UNIQUE, updated REAL NOT NULL, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS deleted_project_accounts(account_id TEXT PRIMARY KEY, deleted REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS conversations(id TEXT PRIMARY KEY, project_id TEXT NOT NULL, task_id TEXT NOT NULL UNIQUE, updated REAL NOT NULL, data TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS conversation_project ON conversations(project_id,updated);
                CREATE TABLE IF NOT EXISTS conversation_messages(seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE, conversation_id TEXT NOT NULL, turn_id TEXT, data TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS message_conversation ON conversation_messages(conversation_id,seq);
                CREATE TABLE IF NOT EXISTS graph_reviews (
                    task_id TEXT NOT NULL, artifact_id TEXT PRIMARY KEY, thread_id TEXT NOT NULL
                );
            """)
            db.execute("""INSERT OR IGNORE INTO memory_scopes
                SELECT id,'local',lower(coalesce(json_extract(data,'$.platform'),'')) FROM accounts""")
            db.execute("INSERT OR IGNORE INTO memory_scopes SELECT DISTINCT account_id,'local','' FROM memories")
        self._migrate_memory_files()
        self._migrate_sources()

    def _migrate_sources(self):
        with self.connect() as db:
            db.executescript(retrieval.SCHEMA)
            for row in db.execute("SELECT data FROM artifacts WHERE json_extract(data,'$.kind') IN ('post','account_article','reference_source') AND id NOT IN (SELECT artifact_id FROM source_documents)").fetchall():
                retrieval.index_artifact(db, json.loads(row[0]))
            profiles = db.execute("SELECT id,data FROM accounts").fetchall()
        for row in profiles:
            self._index_profile(row["id"], json.loads(row["data"]))

    def _index_profile(self, account_id, profile):
        from backend.agent.editorial import verified_history
        for article in verified_history(profile.get("articles", []), profile.get("authorName", "")):
            if isinstance(article, dict) and isinstance(article.get("content"), str) and article["content"].strip():
                self.add_source(account_id, article["content"], article.get("title", "账号历史文章"),
                                article.get("url", ""), "account_article", complete=article.get("complete", True))

    def add_source(self, account_id, text, title="", url="", kind="reference_source", task_id=None, complete=True):
        if kind not in retrieval.SOURCE_KINDS or not isinstance(text, str) or not text.strip():
            raise ValueError("来源类型或正文无效")
        identity = hashlib.sha256(dumps([account_id, kind, url, text]).encode()).hexdigest()
        obj = dict(id="source_" + identity, accountId=account_id, taskId=task_id, kind=kind,
                   content={"title": title, "url": url, "content": text, "complete": complete}, createdAt=time.time())
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO artifacts VALUES(?,?,?,?)", (obj["id"], account_id, task_id, dumps(obj)))
            obj = json.loads(db.execute("SELECT data FROM artifacts WHERE id=? AND account_id=?", (obj["id"], account_id)).fetchone()[0])
            retrieval.index_artifact(db, obj)
        return obj

    def retrieve_sources(self, account_id, query, limit=5):
        from backend.agent.editorial import verified_history
        with self.connect() as db:
            scope_for(db, self.user_id, account_id)
            row = db.execute("SELECT data FROM accounts WHERE id=?", (account_id,)).fetchone()
            profile = json.loads(row[0]) if row else {}
            raw = [item for item in profile.get("articles", []) if isinstance(item, dict)]
            accepted = {item.get("url") for item in verified_history(raw, profile.get("authorName", ""))}
            excluded = {item["url"] for item in raw if item.get("url") and item["url"] not in accepted}
            return retrieval.search(db, account_id, query, max(1, min(int(limit), 10)), excluded_urls=excluded)

    def source_chunk(self, account_id, chunk_id):
        with self.connect() as db:
            scope_for(db, self.user_id, account_id)
            return retrieval.read_chunk(db, account_id, chunk_id)

    def opening_source_chunks(self, account_id, artifact_ids, limit=4):
        with self.connect() as db:
            scope_for(db, self.user_id, account_id)
            items = []
            for artifact_id in list(dict.fromkeys(artifact_ids))[:limit]:
                row = db.execute("""SELECT id FROM source_chunks WHERE account_id=? AND artifact_id=?
                    ORDER BY start LIMIT 1""", (account_id, artifact_id)).fetchone()
                if row:
                    chunk = retrieval.read_chunk(db, account_id, row[0])
                    if chunk["complete"]:
                        items.append(chunk)
            return items

    def _migrate_memory_files(self):
        """Preserve legacy IDs/status/history while externalizing their bodies."""
        with self.connect() as db:
            for row in db.execute("SELECT id,status,data FROM memories").fetchall():
                item = json.loads(row["data"])
                if "text" not in item:
                    continue
                index = self.memory_files.write(item)
                index["status"] = row["status"]
                db.execute("UPDATE memories SET data=? WHERE id=?", (dumps(index), row["id"]))

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=15)) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    def account(self, profile, account_id=None):
        # A saved report is a stable identity; manual profiles get an explicit UUID.
        account_id = account_id or profile.get("accountId") or profile.get("id") or new_id("account")
        if not isinstance(account_id, str) or not re.fullmatch(r"[\w.:-]{1,160}", account_id):
            raise ValueError("无效的账号 ID")
        profile = {**profile, "accountId": account_id}
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            scope_for(db, self.user_id, account_id, profile.get("platform"), write=True)
            db.execute("INSERT OR REPLACE INTO accounts VALUES(?,?)", (account_id, dumps(profile)))
        self._index_profile(account_id, profile)
        return account_id, profile

    def create_task(self, profile, topic, skeleton=None, **options):
        account_id, profile = self.account(profile, options.get("account_id"))
        task = dict(id=new_id("task"), accountId=account_id, profile=profile, topic=topic,
                    skeleton=skeleton, tone=options.get("tone", "default"), insights=options.get("insights", ""),
                    status="ready", constraints=[], sources=[], versions=[], currentArtifactId=None,
                    critiques=[], workingMemory={"notes": []}, createdAt=time.time(), updatedAt=time.time())
        self.save_task(task)
        return task

    def save_task(self, task):
        task["updatedAt"] = time.time()
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO tasks VALUES(?,?,?,?)", (task["id"], task["accountId"], task["updatedAt"], dumps(task)))
        return task

    def get_task(self, task_id):
        with self.connect() as db:
            row = db.execute("SELECT account_id,data FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row:
                scope_for(db, self.user_id, row["account_id"])
        if not row:
            raise ValueError("任务不存在，请重新创建任务")
        return json.loads(row["data"])

    def bind_graph_review(self, task_id, artifact_id, thread_id):
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO graph_reviews VALUES(?,?,?)", (task_id, artifact_id, thread_id))

    def graph_review(self, task_id, artifact_id):
        with self.connect() as db:
            row = db.execute("SELECT thread_id FROM graph_reviews WHERE task_id=? AND artifact_id=?",
                             (task_id, artifact_id)).fetchone()
        return row[0] if row else None

    def list_tasks(self, account_id, limit=20):
        with self.connect() as db:
            rows = db.execute("SELECT data FROM tasks WHERE account_id=? ORDER BY updated DESC LIMIT ?", (account_id, limit)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def artifact(self, account_id, task_id, kind, content, **metadata):
        obj = dict(id=new_id("artifact"), accountId=account_id, taskId=task_id, kind=kind,
                   content=content, createdAt=time.time(), **metadata)
        with self.connect() as db:
            db.execute("INSERT INTO artifacts VALUES(?,?,?,?)", (obj["id"], account_id, task_id, dumps(obj)))
            retrieval.index_artifact(db, obj)
        return obj

    def read_artifact(self, artifact_id, account_id):
        with self.connect() as db:
            scope_for(db, self.user_id, account_id)
            row = db.execute("SELECT data FROM artifacts WHERE id=? AND account_id=?", (artifact_id, account_id)).fetchone()
        if not row:
            raise ValueError("材料不存在或不属于当前账号")
        return json.loads(row[0])

    def put_memory(self, account_id, text, key=None, kind="preference", task_id=None, *, platform=None):
        text = text.strip() if isinstance(text, str) else ""
        if not text or len(text) > 8000 or kind not in {"preference", "episode", "style", "viewpoint", "strategy"}:
            raise ValueError("记忆内容须为 1–8000 字，并使用受支持的记忆类型")
        signature = fingerprint(text)
        key = str(key or signature[:20])[:100]
        now = time.time()
        obj = dict(id=new_id("memory"), accountId=account_id, kind=kind, key=key, text=text,
                   status="active", source="user_explicit" if kind == "preference" else "user_accepted",
                   taskId=task_id, updatedAt=now)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            scope = scope_for(db, self.user_id, account_id, platform, write=True)
            active = db.execute("""SELECT data FROM memories WHERE account_id=? AND kind=? AND status='active'
                AND (memory_key=? OR json_extract(data,'$.fingerprint')=?) ORDER BY memory_key=? DESC""",
                                (account_id, kind, key, signature, key)).fetchall()
            prior = [json.loads(row[0]) for row in active]
            same = next((item for item in prior if item.get("fingerprint") == signature), None)
            previous = next((item for item in prior if item["key"] == key), None)
            if previous and not previous.get("fingerprint") and self.memory_files.read(previous)["text"] == text:
                same = previous
            if same and (not previous or previous["id"] == same["id"]):
                return {**index_view(same), "text": self.memory_files.read(same)["text"], "operation": "NOOP"}
            index = self.memory_files.write(obj)
            index.update(status="active", fingerprint=signature, userId=scope.user_id, platform=scope.platform)
            db.execute("UPDATE memories SET status='superseded' WHERE account_id=? AND kind=? AND memory_key=? AND status='active'", (account_id, kind, key))
            if same:
                db.execute("UPDATE memories SET status='superseded' WHERE id=?", (same["id"],))
            db.execute("INSERT INTO memories VALUES(?,?,?,?,?,?,?)", (obj["id"], account_id, kind, key, "active", now, dumps(index)))
            db.execute("INSERT INTO memory_vectors VALUES(?,?,?)",
                       (obj["id"], LOCAL_VECTOR, dumps(self.memory.local.embed_query(text))))
        return {**index_view(index), "text": text, "operation": "UPDATE" if previous else "ADD"}

    def memories(self, account_id, query="", limit=12):
        # Compatibility for the explicit UI editor; model contexts use indexes.
        return [self.read_memory(item["id"], account_id) for item in self.memory_index(account_id, query, limit)]

    def memory_index(self, account_id, query="", limit=12, *, platform=None):
        with self.connect() as db:
            scope = scope_for(db, self.user_id, account_id, platform)
            rows = db.execute("SELECT data FROM memories WHERE account_id=? AND status='active' ORDER BY updated DESC", (account_id,)).fetchall()
            items = [json.loads(r[0]) for r in rows]
            selected = self.memory.rank(db, scope, items, str(query).strip(), max(1, min(int(limit), 100)))
        return [{**index_view(item), "userId": scope.user_id, "platform": scope.platform} for item in selected]

    def read_memory(self, memory_id, account_id, *, platform=None):
        with self.connect() as db:
            scope = scope_for(db, self.user_id, account_id, platform)
            row = db.execute("SELECT status,data FROM memories WHERE id=? AND account_id=?", (memory_id, account_id)).fetchone()
        if not row:
            raise ValueError("记忆不存在或不属于当前账号")
        index = json.loads(row["data"])
        body = self.memory_files.read(index)
        return {**index_view(index), "status": row["status"], "text": body["text"],
                "userId": scope.user_id, "platform": scope.platform}

    def selected_memory_indexes(self, account_id, ids):
        with self.connect() as db:
            scope = scope_for(db, self.user_id, account_id)
            ids = ids[:12]
            if not ids:
                return []
            marks = ",".join("?" for _ in ids)
            rows = db.execute(f"SELECT id,data FROM memories WHERE account_id=? AND status='active' AND id IN ({marks})",
                              (account_id, *ids)).fetchall()
        indexed = {row["id"]: index_view(json.loads(row["data"])) for row in rows}
        return [{**indexed[key], "userId": scope.user_id, "platform": scope.platform} for key in ids if key in indexed]

    def active_episode(self, account_id, key):
        with self.connect() as db:
            scope_for(db, self.user_id, account_id)
            row = db.execute("""SELECT id FROM memories
                WHERE account_id=? AND kind='episode' AND memory_key=? AND status='active'""", (account_id, key)).fetchone()
        return self.read_memory(row[0], account_id) if row else None

    def context_memory(self, task_id, account_id):
        task = self.get_task(task_id)
        if task["accountId"] != account_id:
            raise ValueError("任务不属于当前账号")
        return {**working_memory(task), "activeInstructions": task.get("constraints", [])}

    def put_context_note(self, task_id, account_id, text, key=None):
        task = self.get_task(task_id)
        if task["accountId"] != account_id:
            raise ValueError("任务不属于当前账号")
        text = str(text).strip()
        if not text or len(text) > 2000:
            raise ValueError("任务笔记须为 1–2000 字")
        notes = task.setdefault("workingMemory", {}).setdefault("notes", [])
        key = str(key or new_id("note"))[:100]
        prior = next((note for note in notes if note["key"] == key), None)
        if prior is None and len(notes) >= 20:
            raise ValueError("每个任务最多保存 20 条上下文笔记")
        note = {"key": key, "text": text, "updatedAt": time.time()}
        task["workingMemory"]["notes"] = [item for item in notes if item["key"] != key] + [note]
        self.save_task(task)
        return note

    def remove_context_note(self, task_id, account_id, key):
        task = self.get_task(task_id)
        if task["accountId"] != account_id:
            raise ValueError("任务不属于当前账号")
        notes = task.setdefault("workingMemory", {}).setdefault("notes", [])
        task["workingMemory"]["notes"] = [note for note in notes if note["key"] != key]
        self.save_task(task)
        return {"key": key, "status": "removed"}

    def archive_memory(self, account_id, memory_id):
        with self.connect() as db:
            scope_for(db, self.user_id, account_id)
            changed = db.execute("UPDATE memories SET status='archived' WHERE id=? AND account_id=? AND status='active'", (memory_id, account_id)).rowcount
        if not changed:
            raise ValueError("记忆不存在或不属于当前账号")
        return {"id": memory_id, "status": "archived"}

    def event(self, task_id, kind, **data):
        obj = dict(kind=kind, time=time.time(), **data)
        with self.connect() as db:
            cursor = db.execute("INSERT INTO events(task_id,data) VALUES(?,?)", (task_id, dumps(obj)))
        return {"seq": cursor.lastrowid, **obj}

    def events(self, task_id, after=0):
        with self.connect() as db:
            rows = db.execute("SELECT seq,data FROM events WHERE task_id=? AND seq>? ORDER BY seq LIMIT 300", (task_id, int(after))).fetchall()
        return [{"seq": r[0], **json.loads(r[1])} for r in rows]

    def save_job(self, job):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO jobs VALUES(?,?)", (job["id"], dumps(job)))

    def get_job(self, job_id):
        with self.connect() as db:
            row = db.execute("SELECT data FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise ValueError("操作不存在")
        return json.loads(row[0])

    def save_execution(self, task, execution, artifacts=(), events=()):
        """Commit a loop cursor, its task state, optional output and events atomically."""
        if execution["taskId"] != task["id"] or execution["accountId"] != task["accountId"]:
            raise ValueError("执行检查点不属于当前任务")
        now = time.time()
        task["updatedAt"] = execution["updatedAt"] = now
        with self.connect() as db:
            for artifact in artifacts:
                if artifact["accountId"] != task["accountId"] or artifact["taskId"] != task["id"]:
                    raise ValueError("输出材料不属于当前执行")
                db.execute("INSERT INTO artifacts VALUES(?,?,?,?)", (artifact["id"], task["accountId"], task["id"], dumps(artifact)))
            db.execute("INSERT OR REPLACE INTO tasks VALUES(?,?,?,?)", (task["id"], task["accountId"], now, dumps(task)))
            db.execute("INSERT INTO executions VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status,updated=excluded.updated,data=excluded.data",
                       (execution["id"], task["id"], execution["status"], now, execution.get("requestId"), dumps(execution)))
            for event in events:
                db.execute("INSERT INTO events(task_id,data) VALUES(?,?)", (task["id"], dumps({"time": now, "executionId": execution["id"], **event})))

    def get_execution(self, execution_id, task_id):
        with self.connect() as db:
            row = db.execute("SELECT data FROM executions WHERE id=? AND task_id=?", (execution_id, task_id)).fetchone()
        if not row:
            raise ValueError("执行检查点不存在或不属于当前任务")
        return json.loads(row[0])

    def execution_for_request(self, task_id, request_id):
        if not request_id:
            return None
        with self.connect() as db:
            row = db.execute("SELECT data FROM executions WHERE task_id=? AND request_key=?", (task_id, request_id)).fetchone()
        return json.loads(row[0]) if row else None

    def turn_tool_count(self, task_id, turn_id):
        with self.connect() as db:
            return db.execute("""SELECT coalesce(sum(json_extract(data,'$.toolExecutions')), 0)
                FROM executions WHERE task_id=? AND json_extract(data,'$.graphTurnId')=?""",
                              (task_id, turn_id)).fetchone()[0]

    def recent_web_reads(self, task_id, since):
        with self.connect() as db:
            rows = db.execute("""SELECT e.id AS execution_id, x.value AS record FROM executions e, json_each(e.data,'$.toolRecords') x
                WHERE e.task_id=? AND e.updated>=? AND json_extract(x.value,'$.name')='fetch_post'
                    AND json_extract(x.value,'$.status')='completed'
                ORDER BY e.updated DESC LIMIT 40""", (task_id, since)).fetchall()
        return [(row["execution_id"], json.loads(row["record"])) for row in rows]

    def execution_summary(self, task):
        if not task.get("executionId"):
            return None
        execution = self.get_execution(task["executionId"], task["id"])
        result = {k: execution.get(k) for k in ("id", "stage", "status", "phase", "modelAttempts", "toolExecutions", "outputRepairAttempts", "rateLimitRetries", "retryAt", "toolCursor", "updatedAt", "tokenUsage")}
        response = execution.get("lastResponse", {})
        result["hasSavedOutput"] = bool(execution.get("repairingOutput") and response.get("content") and not response.get("tool_calls"))
        result["reviewUpgradeAvailable"] = (bool(task.get("chatTurn")) and execution["stage"] in {"critique", "verify"}
                                            and execution["status"] in {"failed", "interrupted", "needs_human", "needs_tool_resolution"}
                                            and any(tool["name"] in {"fetch_post", "search_trends"} for tool in execution["tools"]))
        calls = execution.get("pendingCalls", [])
        cursor = execution.get("toolCursor", 0)
        if execution["phase"] == "tools" and cursor < len(calls):
            record = execution["toolRecords"].get(calls[cursor]["id"], {})
            result["pendingCall"] = {k: record.get(k) for k in ("id", "name", "arguments", "status", "replayPolicy", "attempts")}
        return result

    def recover_interrupted(self):
        """Recover a single-server process without discarding loop messages/cursors."""
        with self.connect() as db:
            pending_stages = {}
            for row in db.execute("SELECT id,data FROM jobs").fetchall():
                job = json.loads(row["data"])
                if job.get("status") in {"queued", "running"}:
                    job.update(status="interrupted", error="服务已重启，可恢复已保存的执行检查点")
                    db.execute("UPDATE jobs SET data=? WHERE id=?", (dumps(job), row["id"]))
                    if job.get("kind") == "stage" and job.get("stage"):
                        pending_stages[job.get("taskId")] = job["stage"]
            for row in db.execute("SELECT id,data FROM executions WHERE status='running'").fetchall():
                execution = json.loads(row["data"])
                execution["status"] = "interrupted"
                db.execute("UPDATE executions SET status=?,data=? WHERE id=?", ("interrupted", dumps(execution), row["id"]))
                pending_stages[execution["taskId"]] = execution["stage"]
            for row in db.execute("SELECT id,data FROM tasks").fetchall():
                task = json.loads(row["data"])
                if task.get("executionId") and task.get("status") == "ready":
                    active_row = db.execute("SELECT data FROM executions WHERE id=?", (task["executionId"],)).fetchone()
                    active = json.loads(active_row[0]) if active_row else {}
                    if active.get("status") == "completed" and active.get("stage") == pending_stages.get(task["id"]):
                        # Output committed, but the process died before updating
                        # the HTTP job. Do not manufacture unfinished work.
                        pending_stages.pop(task["id"], None)
                if task.get("status") == "running" or task["id"] in pending_stages:
                    task["status"] = "interrupted"
                    if task["id"] in pending_stages:
                        task["pendingStage"] = pending_stages[task["id"]]
                    db.execute("UPDATE tasks SET data=? WHERE id=?", (dumps(task), row["id"]))
