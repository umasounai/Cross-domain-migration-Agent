"""Crash-boundary tests: these deliberately bypass normal error handling."""
import copy
import json
import sqlite3

import pytest

from backend.agent.loop import PersistentLoop
from backend.agent.runtime import AgentRuntime
from backend.agent.store import Store
from backend.agent.tools import DEFINITIONS, ToolRegistry


class ProcessCrash(BaseException):
    pass


def answer(text="", calls=None, **extra):
    return {"role": "assistant", "content": text, "tool_calls": calls or [], "usage": {}, **extra}


def call(id, name="retrieve_memory", **arguments):
    return {"id": id, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}


class Tools:
    replay_policy = staticmethod(ToolRegistry.replay_policy)

    def __init__(self, execute):
        self.call = execute

    def definitions(self, names=None):
        return [d for d in DEFINITIONS if names is None or d["name"] in names]


@pytest.fixture
def harness(tmp_path):
    store = Store(tmp_path / "checkpoints.sqlite3")
    task = store.create_task({"id": "alice", "persona": "认真"}, "写作")
    runtimes = []
    def runtime(model, execute=lambda *a: {"items": []}):
        result = AgentRuntime(Store(store.path), model=model, tools=Tools(execute))
        runtimes.append(result)
        return result
    yield store, task, runtime
    for rt in runtimes:
        rt.executor.shutdown()


def test_resume_batch_keeps_completed_tools_and_native_metadata(harness, monkeypatch):
    store, task, runtime = harness
    executed = []
    signature = [{"functionCall": {"name": "retrieve_memory", "args": {}}, "thoughtSignature": "opaque_signature"}]
    def execute(name, args, *unused):
        executed.append(args.get("query"))
        return {"items": [{"text": "saved result"}]}
    first = runtime(lambda *a: answer(calls=[call("first", query="A"), call("second", query="B")], provider_parts=signature), execute)
    original = PersistentLoop.apply_result
    def crash_before_append(self, t, execution, record):
        raise ProcessCrash()
    monkeypatch.setattr(PersistentLoop, "apply_result", crash_before_append)
    config = {"provider": "gemini", "modelName": "fixture", "apiKey": "not-persisted"}
    with pytest.raises(ProcessCrash):
        first.stage({"taskId": task["id"], "stage": "draft", "config": config})
    checkpoint = store.get_execution(store.get_task(task["id"])["executionId"], task["id"])
    assert checkpoint["toolCursor"] == 0
    assert checkpoint["toolRecords"]["first"]["status"] == "completed"
    assert checkpoint["messages"][-1]["provider_parts"] == signature
    monkeypatch.setattr(PersistentLoop, "apply_result", original)
    def resumed_model(config, system, messages, tools=None):
        assert messages[1]["provider_parts"] == signature
        assert [m["tool_call_id"] for m in messages if m["role"] == "tool"] == ["first", "second"]
        return answer("恢复完成")
    second = runtime(resumed_model, execute)
    assert second.stage({"taskId": task["id"], "stage": "draft", "resume": True, "config": config})["text"] == "恢复完成"
    assert executed == ["A", "B"]
    final = store.get_execution(checkpoint["id"], task["id"])
    assert final["modelAttempts"] == 2 and final["toolExecutions"] == 2
    assert "not-persisted" not in json.dumps(final)


@pytest.mark.parametrize("decision", ["retry", "skip"])
def test_uncertain_external_tool_requires_decision_without_replaying_batch(harness, decision):
    store, task, runtime = harness
    executed, model_calls = [], []
    def model(config, system, messages, tools=None):
        model_calls.append(copy.deepcopy(messages))
        if len(messages) == 1:
            return answer(calls=[call("news", "search_trends", query="新闻"), call("post", "fetch_post", url="https://www.zhihu.com/question/1/answer/2")])
        assert len([m for m in messages if m["role"] == "tool"]) == 2
        if decision == "skip":
            assert json.loads(messages[-1]["content"])["status"] == "skipped"
        return answer("后续稿件")
    crashed = False
    def execute(name, args, *unused):
        nonlocal crashed
        executed.append(name)
        if name == "fetch_post" and not crashed:
            crashed = True
            raise ProcessCrash()
        return {"items": [{"id": "news_source", "title": "来源"}]} if name == "search_trends" else {"items": []}
    first = runtime(model, execute)
    with pytest.raises(ProcessCrash):
        first.stage({"taskId": task["id"], "stage": "draft"})
    second = runtime(model, execute)
    pending = second.stage({"taskId": task["id"], "stage": "draft", "resume": True})
    assert pending["status"] == "needs_tool_resolution"
    assert len(model_calls) == 1
    assert executed == ["search_trends", "fetch_post"]
    again = second.stage({"taskId": task["id"], "stage": "draft", "resume": True, "resolution": {"callId": "wrong", "action": "retry"}})
    assert again["status"] == "needs_tool_resolution"
    result = second.stage({"taskId": task["id"], "stage": "draft", "resume": True,
                           "resolution": {"callId": "post", "action": decision}})
    assert result["text"] == "后续稿件"
    assert executed.count("search_trends") == 1
    assert executed.count("fetch_post") == (2 if decision == "retry" else 1)
    assert len(model_calls) == 2
    assert len(store.get_task(task["id"])["sources"]) == 1


def test_uncertain_local_read_is_retryable_without_external_approval(harness):
    store, task, runtime = harness
    attempts = []
    def execute(name, args, *unused):
        attempts.append(name)
        if len(attempts) == 1:
            raise ProcessCrash()
        return {"items": []}
    first = runtime(lambda *a: answer(calls=[call("memory")]), execute)
    with pytest.raises(ProcessCrash):
        first.stage({"taskId": task["id"], "stage": "draft"})
    second = runtime(lambda *a: answer("继续完成"), execute)
    assert second.stage({"taskId": task["id"], "stage": "draft"})["text"] == "继续完成"
    assert len(attempts) == 2
    execution = store.get_execution(store.get_task(task["id"])["executionId"], task["id"])
    assert execution["toolExecutions"] == 2


@pytest.mark.parametrize("after_commit", [False, True])
def test_final_response_and_commit_are_reused_without_new_model_call(harness, monkeypatch, after_commit):
    store, task, runtime = harness
    first = runtime(lambda *a: answer("完整的模型回复"))
    original = first.store.save_execution
    def crash_on_final(t, execution, **kwargs):
        if execution["status"] == "completed":
            if after_commit:
                original(t, execution, **kwargs)
            raise ProcessCrash()
        return original(t, execution, **kwargs)
    monkeypatch.setattr(first.store, "save_execution", crash_on_final)
    with pytest.raises(ProcessCrash):
        first.stage({"taskId": task["id"], "stage": "draft", "requestId": "same-request"})
    store.save_job({"id": "lost-http-job", "kind": "stage", "taskId": task["id"], "stage": "draft", "status": "running"})
    def must_not_call(*unused):
        raise AssertionError("已保存的最终模型回复不应再次生成")
    second = runtime(must_not_call)
    result = second.stage({"taskId": task["id"], "stage": "draft", "requestId": "same-request", "resume": True})
    assert result["text"] == "完整的模型回复"
    assert len(store.get_task(task["id"])["versions"]) == 1
    assert store.get_task(task["id"])["status"] == "ready"
    assert "pendingStage" not in store.get_task(task["id"])


def test_output_and_execution_commit_roll_back_together(harness):
    store, task, runtime = harness
    first = runtime(lambda *a: answer("需要原子提交的稿件"))
    with store.connect() as db:
        db.execute("""CREATE TRIGGER fail_final BEFORE UPDATE ON executions
                      WHEN NEW.status='completed' BEGIN SELECT RAISE(ABORT,'simulated disk failure'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        first.stage({"taskId": task["id"], "stage": "draft"})
    assert store.get_task(task["id"])["versions"] == []
    with store.connect() as db:
        artifacts = [json.loads(row[0]) for row in db.execute("SELECT data FROM artifacts")]
        assert not any(a["kind"] == "draft" for a in artifacts)
        db.execute("DROP TRIGGER fail_final")
    second = runtime(lambda *a: (_ for _ in ()).throw(AssertionError("不能重复生成")))
    assert second.stage({"taskId": task["id"], "stage": "draft"})["text"] == "需要原子提交的稿件"
    assert len(store.get_task(task["id"])["versions"]) == 1


def test_model_request_boundary_retries_exact_input_and_preserves_budget(harness):
    store, task, runtime = harness
    inputs = []
    def interrupted_model(config, system, messages, tools=None):
        inputs.append((system, messages, tools))
        raise ProcessCrash()
    first = runtime(interrupted_model)
    with pytest.raises(ProcessCrash):
        first.stage({"taskId": task["id"], "stage": "draft"})
    checkpoint_id = store.get_task(task["id"])["executionId"]
    assert store.get_execution(checkpoint_id, task["id"])["phase"] == "model_inflight"
    def complete(config, system, messages, tools=None):
        assert (system, messages, tools) == inputs[0]
        return answer("继续后的回复")
    second = runtime(complete)
    with pytest.raises(ValueError, match="原模型"):
        second.stage({"taskId": task["id"], "stage": "draft", "config": {"provider": "other"}})
    assert second.stage({"taskId": task["id"], "stage": "draft"})["text"] == "继续后的回复"
    assert store.get_execution(checkpoint_id, task["id"])["modelAttempts"] == 2


def test_budget_does_not_reset_on_resume_and_restart_is_explicit(harness):
    store, task, runtime = harness
    def fail(*unused): raise TimeoutError("model timeout")
    first = runtime(fail)
    for _ in range(5):
        with pytest.raises(TimeoutError):
            first.stage({"taskId": task["id"], "stage": "draft"})
    execution_id = store.get_task(task["id"])["executionId"]
    second = runtime(lambda *a: answer("重新执行的稿件"))
    with pytest.raises(ValueError, match="预算已耗尽"):
        second.stage({"taskId": task["id"], "stage": "draft"})
    assert second.stage({"taskId": task["id"], "stage": "draft", "restart": True})["text"] == "重新执行的稿件"
    assert store.get_execution(execution_id, task["id"])["status"] == "superseded"
    assert store.get_execution(execution_id, task["id"])["modelAttempts"] == 5


def test_inflight_request_keeps_tool_schema_even_near_budget_limit(harness):
    store, task, runtime = harness
    inputs = []
    def failing(config, system, messages, tools=None):
        inputs.append((system, messages, tools))
        raise TimeoutError("response lost")
    first = runtime(failing)
    for _ in range(4):
        with pytest.raises(TimeoutError):
            first.stage({"taskId": task["id"], "stage": "draft"})
    assert inputs[0][2]
    assert all(value == inputs[0] for value in inputs)
    def final(config, system, messages, tools=None):
        assert (system, messages, tools) == inputs[0]
        return answer("第五次尝试的回复")
    assert runtime(final).stage({"taskId": task["id"], "stage": "draft"})["text"] == "第五次尝试的回复"


def test_gui_waiting_resumes_tool_before_calling_model_again(harness):
    store, task, runtime = harness
    models, tools_seen = [], []
    def model(config, system, messages, tools=None):
        models.append(messages)
        if len(models) == 1:
            return answer(calls=[call("gui", "fetch_post", url="https://www.zhihu.com/question/1/answer/2")])
        assert messages[-1]["role"] == "tool"
        return answer("已取得原文")
    def execute(name, arguments, *unused):
        tools_seen.append(arguments)
        if len(tools_seen) == 1:
            return {"status": "needs_human", "sessionId": "saved-browser", "message": "请登录"}
        assert arguments["session_id"] == "saved-browser"
        return {"status": "completed", "items": []}
    first = runtime(model, execute)
    assert first.stage({"taskId": task["id"], "stage": "draft"})["status"] == "needs_human"
    second = runtime(model, execute)
    assert second.stage({"taskId": task["id"], "stage": "draft"})["text"] == "已取得原文"
    assert len(models) == 2 and len(tools_seen) == 2


def test_new_stage_preparation_failure_does_not_reuse_previous_completed_loop(harness, monkeypatch):
    store, task, runtime = harness
    first = runtime(lambda *a: answer("旧稿件"))
    first.stage({"taskId": task["id"], "stage": "draft"})
    original = first.context.build
    monkeypatch.setattr(first.context, "build", lambda *a, **k: (_ for _ in ()).throw(ValueError("input too large")))
    with pytest.raises(ValueError, match="input too large"):
        first.stage({"taskId": task["id"], "stage": "refine", "instruction": "缩短"})
    failed = store.get_task(task["id"])
    assert failed["pendingStage"] == "refine" and not failed.get("executionId")
    assert len(failed["versions"]) == 1
    monkeypatch.setattr(first.context, "build", original)
    assert first.stage({"taskId": task["id"], "stage": "refine", "instruction": "缩短", "resume": True})["text"] == "旧稿件"
    assert len(store.get_task(task["id"])["versions"]) == 2


def test_request_id_reuse_with_changed_instruction_is_rejected(harness):
    store, task, runtime = harness
    first = runtime(lambda *a: answer("初稿"))
    first.stage({"taskId": task["id"], "stage": "draft"})
    payload = {"taskId": task["id"], "stage": "refine", "requestId": "refine-id", "instruction": "缩短"}
    first.stage(payload)
    with pytest.raises(ValueError, match="不同输入"):
        first.stage({**payload, "instruction": "扩写"})
