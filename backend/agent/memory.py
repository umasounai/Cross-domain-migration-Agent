"""Three memory layers: working context, indexed files, project-owned defaults."""
import hashlib
import json
import os
import re
import tempfile
from collections import Counter
from pathlib import Path

from backend.settings import ROOT_DIR
from backend.agent.retrieval import tokens


def summary(text, kind):
    if kind == "episode":
        try:
            episode = json.loads(text)
            text = f"已接受案例：{episode.get('topic', '')}；{episode.get('excerpt', '')}"
        except (ValueError, AttributeError):
            pass
    return re.sub(r"\s+", " ", text).strip()[:120]


def working_memory(task):
    """Task-local data enters the prompt directly; it is not a retrieval corpus."""
    return {"layer": "in_context", "scope": "task", "taskId": task.get("id"),
            "notes": task.get("workingMemory", {}).get("notes", []),
            "currentArtifactId": task.get("currentArtifactId")}


class ProjectMemory:
    def __init__(self, path=None):
        self.path = Path(path or os.environ.get("XTRANSFER_PROJECT_MEMORY", ROOT_DIR / "memory" / "PROJECT_MEMORY.md"))

    def snapshot(self):
        if not self.path.is_file():
            raise ValueError("项目静态记忆文件不存在，请检查 memory/PROJECT_MEMORY.md")
        raw = self.path.read_bytes()
        if len(raw) > 12000:
            raise ValueError("项目静态记忆超过 12000 字节，请精简文件；未截断内容")
        content = raw.decode("utf-8")
        if not content.strip():
            raise ValueError("项目静态记忆不能为空")
        try:
            source = str(self.path.resolve().relative_to(ROOT_DIR))
        except ValueError:
            source = self.path.name
        return {"layer": "project_static", "scope": "project", "source": source,
                "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw), "content": content}


class MemoryFiles:
    """Immutable account-scoped JSON documents; SQLite holds their pointer index."""
    def __init__(self, root):
        self.root = Path(root).resolve()

    def location(self, account_id, memory_id):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", memory_id):
            raise ValueError("无效的记忆 ID")
        account_key = hashlib.sha256(account_id.encode()).hexdigest()[:32]
        path = self.root / account_key / f"{memory_id}.json"
        if not path.resolve().is_relative_to(self.root):
            raise ValueError("记忆文件指针越界")
        return path, f"memory://{account_key}/{memory_id}"

    def write(self, document):
        body = {k: document.get(k) for k in ("id", "accountId", "kind", "key", "text", "source", "taskId", "updatedAt")}
        raw = json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8")
        path, pointer = self.location(body["accountId"], body["id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        # Write then rename before publishing the index. A failed SQLite commit
        # can leave an unindexed file, but cannot publish a partial document.
        if path.exists():
            if path.read_bytes() != raw:
                raise ValueError("同一记忆版本的文件内容已变化，请创建新版本")
        else:
            tmp = None
            try:
                with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".memory-", delete=False) as stream:
                    tmp = Path(stream.name)
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(tmp, path)
            finally:
                if tmp and tmp.exists():
                    tmp.unlink()
        return {**{k: v for k, v in body.items() if k != "text"}, "layer": "external_file", "scope": "account",
                "pointer": pointer, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw),
                "summary": summary(body["text"], body["kind"]), "termFrequency": dict(Counter(tokens(body["text"])))}

    def read(self, index):
        path, pointer = self.location(index["accountId"], index["id"])
        if index.get("pointer") != pointer:
            raise ValueError("记忆索引指针与账号不一致")
        if not path.is_file():
            raise ValueError("外部记忆文件缺失，请恢复该文件或停用这条记忆")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != index.get("sha256"):
            raise ValueError("外部记忆文件校验失败；请通过偏好编辑保存新版本")
        body = json.loads(raw.decode("utf-8"))
        if body.get("id") != index["id"] or body.get("accountId") != index["accountId"]:
            raise ValueError("记忆正文不属于当前账号或版本")
        return body
