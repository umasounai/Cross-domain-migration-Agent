"""Account projects and isolated conversations backed by existing agent tasks."""
import json
import hashlib
import shutil
import time

from backend.agent.store import dumps, new_id


class WorkspaceStore:
    def __init__(self, store):
        self.store = store

    def projects(self):
        with self.store.connect() as db:
            rows = db.execute("SELECT data FROM projects ORDER BY updated DESC").fetchall()
        return sorted((json.loads(row[0]) for row in rows), key=lambda p: bool(p.get("pinned")), reverse=True)

    def deleted_accounts(self):
        with self.store.connect() as db:
            return {row[0] for row in db.execute("SELECT account_id FROM deleted_project_accounts")}

    def project(self, project_id):
        with self.store.connect() as db:
            row = db.execute("SELECT data FROM projects WHERE id=?", (project_id,)).fetchone()
        if not row:
            raise ValueError("项目不存在")
        return json.loads(row[0])

    def save_project(self, project):
        project["updatedAt"] = time.time()
        with self.store.connect() as db:
            db.execute("INSERT INTO projects VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET updated=excluded.updated,data=excluded.data", (project["id"], project["accountId"], project["updatedAt"], dumps(project)))
        return project

    def delete_project(self, project):
        """Remove this workspace and prevent an old report from reimporting it."""
        with self.store.connect() as db:
            graph_tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            rows = db.execute("SELECT id,task_id FROM conversations WHERE project_id=?", (project["id"],)).fetchall()
            conversation_ids = [row["id"] for row in rows]
            task_ids = {row["task_id"] for row in rows}
            if project.get("analysisTaskId"):
                task_ids.add(project["analysisTaskId"])
            if not project.get("imported"):
                task_ids.update(row[0] for row in db.execute("SELECT id FROM tasks WHERE account_id=?", (project["accountId"],)))
            for conversation_id in conversation_ids:
                db.execute("DELETE FROM conversation_messages WHERE conversation_id=?", (conversation_id,))
            db.execute("DELETE FROM conversations WHERE project_id=?", (project["id"],))
            for task_id in task_ids:
                if "checkpoints" in graph_tables:
                    prefix = task_id + ":"
                    db.execute("DELETE FROM writes WHERE substr(thread_id,1,?)=?", (len(prefix), prefix))
                    db.execute("DELETE FROM checkpoints WHERE substr(thread_id,1,?)=?", (len(prefix), prefix))
                db.execute("DELETE FROM graph_reviews WHERE task_id=?", (task_id,))
                db.execute("DELETE FROM executions WHERE task_id=?", (task_id,))
                db.execute("DELETE FROM events WHERE task_id=?", (task_id,))
                db.execute("DELETE FROM artifacts WHERE task_id=?", (task_id,))
                db.execute("DELETE FROM tasks WHERE id=?", (task_id,))
            for row in db.execute("SELECT id,data FROM jobs").fetchall():
                job = json.loads(row["data"])
                if job.get("taskId") in task_ids or job.get("projectId") == project["id"]:
                    db.execute("DELETE FROM jobs WHERE id=?", (row["id"],))
            if not project.get("imported"):
                db.execute("DELETE FROM artifacts WHERE account_id=?", (project["accountId"],))
                db.execute("DELETE FROM memories WHERE account_id=?", (project["accountId"],))
                db.execute("DELETE FROM memory_scopes WHERE account_id=?", (project["accountId"],))
                db.execute("DELETE FROM memory_vectors WHERE memory_id NOT IN (SELECT id FROM memories)")
                db.execute("DELETE FROM accounts WHERE id=?", (project["accountId"],))
            db.execute("DELETE FROM source_terms WHERE chunk_id IN (SELECT id FROM source_chunks WHERE artifact_id NOT IN (SELECT id FROM artifacts))")
            db.execute("DELETE FROM source_chunks WHERE artifact_id NOT IN (SELECT id FROM artifacts)")
            db.execute("DELETE FROM source_documents WHERE artifact_id NOT IN (SELECT id FROM artifacts)")
            db.execute("INSERT OR REPLACE INTO deleted_project_accounts VALUES(?,?)", (project["accountId"], time.time()))
            db.execute("DELETE FROM projects WHERE id=?", (project["id"],))
        if not project.get("imported"):
            account_key = hashlib.sha256(project["accountId"].encode()).hexdigest()[:32]
            shutil.rmtree(self.store.memory_files.root / account_key, ignore_errors=True)
        return {"id": project["id"], "deleted": True}

    def conversation(self, conversation_id):
        with self.store.connect() as db:
            row = db.execute("SELECT data FROM conversations WHERE id=?", (conversation_id,)).fetchone()
        if not row:
            raise ValueError("对话不存在")
        return json.loads(row[0])

    def conversations(self, project_id):
        with self.store.connect() as db:
            rows = db.execute("SELECT data FROM conversations WHERE project_id=? ORDER BY updated DESC", (project_id,)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def create_conversation(self, project_id):
        project = self.project(project_id)
        if project["status"] != "ready":
            raise ValueError("请先完成账号分析，再新建对话")
        task = self.store.create_task(project["profile"], "", account_id=project["accountId"])
        obj = {"id": new_id("conversation"), "projectId": project_id, "taskId": task["id"], "title": "新对话", "createdAt": time.time(), "updatedAt": time.time()}
        with self.store.connect() as db:
            db.execute("INSERT INTO conversations VALUES(?,?,?,?,?)", (obj["id"], project_id, task["id"], obj["updatedAt"], dumps(obj)))
        return obj

    def messages(self, conversation_id):
        with self.store.connect() as db:
            rows = db.execute("SELECT data FROM conversation_messages WHERE conversation_id=? ORDER BY seq", (conversation_id,)).fetchall()
        return [json.loads(row[0]) for row in rows]

    def begin_turn(self, conversation_id, text, request_id):
        conversation = self.conversation(conversation_id)
        task = self.store.get_task(conversation["taskId"])
        prior = task.get("chatTurn")
        if prior and prior["id"] == request_id:
            if prior["input"] != text:
                raise ValueError("同一消息 ID 不能用于不同内容")
            return task
        if prior and prior["phase"] != "done":
            raise ValueError("此对话有未完成回复，请先继续")
        with self.store.connect() as db:
            used = db.execute("SELECT 1 FROM conversation_messages WHERE conversation_id=? AND turn_id=? LIMIT 1", (conversation_id, request_id)).fetchone()
        if used:
            raise ValueError("该消息 ID 已用于历史轮次，请刷新后使用新的 ID")
        text = str(text).strip()
        if not text or len(text) > 20000:
            raise ValueError("消息须为 1–20000 字")
        message = {"id": new_id("message"), "role": "user", "content": text, "turnId": request_id, "createdAt": time.time()}
        from backend.agent.reflection import update_chat_rules
        update_chat_rules(task, text, message["id"])
        task["chatTurn"] = {"id": request_id, "input": text, "phase": "respond", "userMessageId": message["id"],
                            "priorArtifactId": task.get("currentArtifactId")}
        task["currentRequest"] = text
        task["topic"] = text
        # Bound conversational history by complete messages; the latest request
        # remains mandatory. Drafts have a full artifact pointer below.
        history = self.messages(conversation_id)[-8:]
        task["conversationHistory"] = [{"id": m["id"], "role": m["role"], "content": m["content"][:3000], "truncated": len(m["content"]) > 3000, "artifactId": m.get("artifactId")} for m in history]
        if conversation["title"] == "新对话":
            conversation["title"] = text.replace("\n", " ")[:28]
        conversation["updatedAt"] = task["updatedAt"] = time.time()
        with self.store.connect() as db:
            db.execute("INSERT INTO conversation_messages(id,conversation_id,turn_id,data) VALUES(?,?,?,?)", (message["id"], conversation_id, request_id, dumps(message)))
            db.execute("UPDATE tasks SET updated=?,data=? WHERE id=?", (task["updatedAt"], dumps(task), task["id"]))
            db.execute("UPDATE conversations SET updated=?,data=? WHERE id=?", (conversation["updatedAt"], dumps(conversation), conversation_id))
        return task

    def finish_turn(self, conversation_id, task, content, artifact_id, report_id=None):
        turn = task["chatTurn"]
        message = {"id": turn.get("assistantMessageId") or new_id("message"), "role": "assistant", "content": content, "turnId": turn["id"],
                   "artifactId": artifact_id, "kind": turn.get("reply", {}).get("kind", "answer"), "reportId": report_id, "createdAt": time.time()}
        turn.update(phase="done", assistantMessageId=message["id"])
        task["updatedAt"] = time.time()
        with self.store.connect() as db:
            db.execute("INSERT INTO conversation_messages(id,conversation_id,turn_id,data) VALUES(?,?,?,?) ON CONFLICT(id) DO NOTHING", (message["id"], conversation_id, turn["id"], dumps(message)))
            db.execute("UPDATE tasks SET updated=?,data=? WHERE id=?", (task["updatedAt"], dumps(task), task["id"]))
        return message

    def snapshot(self, conversation_id, after=0):
        conversation = self.conversation(conversation_id)
        task = self.store.get_task(conversation["taskId"])
        messages = self.messages(conversation_id)
        for message in messages:
            if message.get("artifactId"):
                message["citations"] = self.store.read_artifact(message["artifactId"], task["accountId"]).get("citations", [])
            if message.get("reportId"):
                message["report"] = self.store.read_artifact(message["reportId"], task["accountId"])["content"]
        return {"conversation": conversation, "task": task, "messages": messages,
                "job": self.store.get_job(task["conversationJobId"]) if task.get("conversationJobId") else None,
                "execution": self.store.execution_summary(task), "events": self.store.events(task["id"], after)}
