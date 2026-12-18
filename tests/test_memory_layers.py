import hashlib
import json
import time

import pytest

from backend.agent.context import ContextBuilder
from backend.agent.memory import ProjectMemory
from backend.agent.runtime import AgentRuntime
from backend.agent.store import Store, dumps
from backend.agent.tools import ToolRegistry


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "agent.sqlite3")


def test_three_layers_and_no_automatic_file_body_loading(store, tmp_path, monkeypatch):
    static_file = tmp_path / "PROJECT_MEMORY.md"
    static_file.write_text("项目共同约定：默认使用简体中文", encoding="utf-8")
    task = store.create_task({"id": "alice", "persona": "认真"}, "选择键盘")
    task["constraints"] = [{"instruction": "标题短一点"}]
    store.save_task(task)
    store.put_context_note(task["id"], "alice", "本篇面向刚入职的读者")
    task = store.get_task(task["id"])
    text = "历史背景" * 100 + "完整正文末尾独有的偏好规则"
    memory = store.put_memory("alice", text)
    store.put_memory("bob", "另一个账号的私有偏好")
    monkeypatch.setattr(store.memory_files, "read", lambda *a: (_ for _ in ()).throw(AssertionError("索引选择不应打开正文")))
    context = ContextBuilder(store, ProjectMemory(static_file)).build(task, "refine", "标题短一点", draft="当前稿件")
    data = json.loads(context["messages"][0]["content"])
    assert data["workingMemory"]["notes"][0]["text"] == "本篇面向刚入职的读者"
    assert data["activeInstructions"][0]["instruction"] == "标题短一点"
    assert "默认使用简体中文" in context["system"]
    index = data["relevantMemories"][0]
    assert index["id"] == memory["id"] and index["pointer"].startswith("memory://")
    assert "text" not in index and "完整正文末尾" not in dumps(data)
    assert "另一个账号" not in dumps(context)
    assert context["meta"]["memoryLayers"]["externalFile"]["bodyAutoLoaded"] is False
    assert context["meta"]["memoryLayers"]["projectStatic"]["sha256"] == hashlib.sha256(static_file.read_bytes()).hexdigest()


def test_file_body_is_external_and_index_is_searchable_without_full_text(store):
    text = "常规背景" * 100 + "机械键盘特殊偏好"
    first = store.put_memory("alice", text)
    store.put_memory("alice", "普通写作要求")
    with store.connect() as db:
        index = json.loads(db.execute("SELECT data FROM memories WHERE id=?", (first["id"],)).fetchone()[0])
    assert "text" not in index
    assert "机械键盘特殊偏好" not in index["summary"]
    path, pointer = store.memory_files.location("alice", first["id"])
    assert json.loads(path.read_text())["text"] == text
    assert store.memory_index("alice", "机械键盘", limit=1)[0]["id"] == first["id"]


def test_pointer_reads_are_scoped_segmented_and_integrity_checked(store):
    memory = store.put_memory("alice", "第一段\n\n第二段：完整规则")
    tools = ToolRegistry(store)
    try:
        index = tools.call("retrieve_memory", {}, "alice")["items"][0]
        assert "text" not in index and index["pointer"] == memory["pointer"]
        result = tools.call("read_memory", {"memory_id": memory["id"], "offset": 3, "length": 4}, "alice")
        assert result["text"] == memory["text"][3:7]
        assert result["nextOffset"] == 7
        with pytest.raises(ValueError, match="当前账号"):
            tools.call("read_memory", {"memory_id": memory["id"]}, "bob")
        path, _ = store.memory_files.location("alice", memory["id"])
        path.write_text('{"text":"被篡改"}', encoding="utf-8")
        with pytest.raises(ValueError, match="校验失败"):
            store.read_memory(memory["id"], "alice")
    finally:
        tools.browser.close()


def test_legacy_memory_migration_preserves_ids_status_and_is_idempotent(store):
    now = time.time()
    with store.connect() as db:
        for id, status in [("memory_legacy", "active"), ("memory_old", "archived")]:
            value = {"id": id, "accountId": "alice", "kind": "preference", "key": id, "text": "以前保存的偏好全文", "status": "active", "source": "user_explicit", "taskId": None, "updatedAt": now}
            db.execute("INSERT INTO memories VALUES(?,?,?,?,?,?,?)", (id, "alice", "preference", id, status, now, dumps(value)))
    migrated = Store(store.path)
    assert [m["id"] for m in migrated.memory_index("alice")] == ["memory_legacy"]
    assert migrated.read_memory("memory_old", "alice")["status"] == "archived"
    assert migrated.read_memory("memory_legacy", "alice")["text"] == "以前保存的偏好全文"
    path, _ = migrated.memory_files.location("alice", "memory_legacy")
    before = path.stat().st_mtime_ns
    again = Store(store.path)
    assert path.stat().st_mtime_ns == before
    with again.connect() as db:
        assert all("text" not in json.loads(r[0]) for r in db.execute("SELECT data FROM memories"))


def test_task_notes_do_not_become_cross_task_memory_and_can_be_edited(store):
    first = store.create_task({"id": "alice"}, "任务一")
    note = store.put_context_note(first["id"], "alice", "仅本篇使用这个案例")
    store.put_context_note(first["id"], "alice", "仅本篇使用更新后的案例", note["key"])
    second = store.create_task({"id": "alice"}, "任务二")
    assert len(store.context_memory(first["id"], "alice")["notes"]) == 1
    assert store.context_memory(second["id"], "alice")["notes"] == []
    assert store.memory_index("alice") == []
    with pytest.raises(ValueError, match="当前账号"):
        store.put_context_note(first["id"], "bob", "跨账号写入")
    store.remove_context_note(first["id"], "alice", note["key"])
    assert store.context_memory(first["id"], "alice")["notes"] == []


@pytest.mark.parametrize("stage", ["draft", "critique", "polish", "refine"])
def test_every_creation_stage_can_read_external_memory_on_demand(store, stage):
    memory = store.put_memory("alice", "正文规则" * 100 + "只在完整文件里出现的结尾要求")
    task = store.create_task({"id": "alice"}, "写作")
    def model(config, system, messages, tools=None):
        if len(messages) == 1:
            assert "read_memory" in {tool["name"] for tool in tools}
            assert "只在完整文件里出现" not in messages[0]["content"]
            return {"role": "assistant", "content": "", "tool_calls": [{"id": "read-file", "type": "function", "function": {"name": "read_memory", "arguments": dumps({"memory_id": memory["id"]})}}]}
        assert "只在完整文件里出现" in json.loads(messages[-1]["content"])["text"]
        return {"role": "assistant", "content": '{"critiques":[]}' if stage == "critique" else "遵循完整文件的文章", "tool_calls": []}
    runtime = AgentRuntime(store, model=model)
    try:
        result = runtime.stage({"taskId": task["id"], "stage": stage, "instruction": "调整标题" if stage == "refine" else ""})
        assert result.get("text") or result["critiques"] == []
    finally:
        runtime.executor.shutdown(); runtime.tools.browser.close()


def test_project_updates_and_task_notes_do_not_change_an_existing_loop_snapshot(store, tmp_path):
    static = tmp_path / "PROJECT_MEMORY.md"
    static.write_text("项目约定版本一", encoding="utf-8")
    task = store.create_task({"id": "alice"}, "写作")
    captured = []
    def interrupted(config, system, messages, tools=None):
        captured.append((system, messages, tools))
        raise TimeoutError("模拟中断")
    first = AgentRuntime(store, model=interrupted)
    first.context.project_memory = ProjectMemory(static)
    with pytest.raises(TimeoutError):
        first.stage({"taskId": task["id"], "stage": "draft"})
    static.write_text("项目约定版本二", encoding="utf-8")
    store.put_context_note(task["id"], "alice", "新的任务笔记")
    def resume(config, system, messages, tools=None):
        assert (system, messages, tools) == captured[0]
        assert "项目约定版本一" in system and "版本二" not in system
        return {"role": "assistant", "content": "已恢复", "tool_calls": []}
    second = AgentRuntime(Store(store.path), model=resume)
    second.context.project_memory = ProjectMemory(static)
    try:
        second.stage({"taskId": task["id"], "stage": "draft", "resume": True})
        built = second.context.build(store.get_task(task["id"]), "refine", "修改标题")
        assert "项目约定版本二" in built["system"]
        assert "新的任务笔记" in built["messages"][0]["content"]
    finally:
        for runtime in (first, second): runtime.executor.shutdown(); runtime.tools.browser.close()


def test_project_static_memory_is_not_silently_truncated(tmp_path):
    path = tmp_path / "PROJECT_MEMORY.md"
    with pytest.raises(ValueError, match="不存在"):
        ProjectMemory(path).snapshot()
    path.write_text("字" * 5000, encoding="utf-8")
    with pytest.raises(ValueError, match="未截断"):
        ProjectMemory(path).snapshot()
