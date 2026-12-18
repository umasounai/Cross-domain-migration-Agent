import asyncio
import json
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import pytest

from backend.agent.browser import BrowserAgent, zhihu_url
from backend.agent.context import ContextBuilder
from backend.agent.model import parse_response, request_payload
from backend.agent.runtime import AgentRuntime
from backend.agent.store import Store
from backend.agent.tools import ToolRegistry


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "agent.sqlite3")


def task(store, account="alice"):
    return store.create_task({"id": account, "persona": "认真", "platform": "zhihu"}, "如何写作")


def answer(text, calls=None):
    return {"role": "assistant", "content": text, "tool_calls": calls or [], "usage": {"input_tokens": 12}}


def call(name, args, id="call_1"):
    return {"id": id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def test_memory_scope_replacement_archive_and_restart(store):
    old = store.put_memory("alice", "不要 Emoji", key="emoji")
    current = store.put_memory("alice", "可以少量 Emoji", key="emoji")
    store.put_memory("bob", "使用大量 Emoji")
    reopened = Store(store.path)
    assert [m["id"] for m in reopened.memories("alice")] == [current["id"]]
    with pytest.raises(ValueError):
        reopened.archive_memory("bob", current["id"])
    reopened.archive_memory("alice", current["id"])
    assert reopened.memories("alice") == []
    with reopened.connect() as db:
        assert db.execute("SELECT status FROM memories WHERE id=?", (old["id"],)).fetchone()[0] == "superseded"


def test_context_keeps_previous_constraints_and_scopes_memory(store):
    t = task(store)
    t["constraints"] = [{"instruction": "不要 Emoji"}, {"instruction": "标题短一点"}]
    store.put_memory("alice", "避免制造焦虑")
    store.put_memory("bob", "秘密偏好")
    built = ContextBuilder(store).build(t, "refine", "标题短一点", draft="原文🙂\n\n第二段")
    content = json.loads(built["messages"][0]["content"])
    assert len(content["activeInstructions"]) == 2
    assert content["currentDraft"] == "原文🙂\n\n第二段"
    assert "秘密偏好" not in built["messages"][0]["content"]
    assert built["meta"]["exactTokens"] is None


def test_context_budget_never_silently_truncates_draft(store):
    t = task(store)
    store.put_memory("alice", "长偏好" * 1200)
    t["sources"] = [{"id": "oversized-source", "snippet": "资料" * 2000}]
    built = ContextBuilder(store).build(t, "refine", budget=4000, draft="正文")
    assert built["meta"]["omittedIds"]
    assert built["meta"]["inputBytes"] <= 4000
    with pytest.raises(ValueError, match="未截断稿件"):
        ContextBuilder(store).build(t, "refine", budget=4000, draft="很长" * 2000)


@pytest.mark.parametrize("provider", ["openai", "deepseek", "custom", "anthropic", "gemini"])
def test_provider_tool_roundtrip_and_vision(provider):
    config = {"provider": provider, "modelName": "test-model", "apiKey": "secret", "baseUrl": "https://example.com/v1" if provider == "custom" else ""}
    assistant = answer("", [call("retrieve_memory", {"query": "偏好"})])
    content = [{"type": "text", "text": "看看页面"}, {"type": "image", "mimeType": "image/png", "data": "YWJj"}]
    messages = [{"role": "user", "content": "看看页面" if provider == "deepseek" else content},
                assistant, {"role": "tool", "tool_call_id": "call_1", "content": '{"items":[]}'}]
    registry_tools = [{"name": "retrieve_memory", "description": "memory", "parameters": {"type": "object", "properties": {"query": {"type": "string"}}}}]
    url, headers, payload = request_payload(config, "system", messages, registry_tools)
    assert "tools" in payload
    assert "secret" not in url
    if provider == "anthropic":
        assert payload["messages"][-1]["content"][0]["type"] == "tool_result"
        data = {"content": [{"type": "tool_use", "id": "x", "name": "retrieve_memory", "input": {}}]}
    elif provider == "gemini":
        assert payload["contents"][-1]["parts"][0]["functionResponse"]["name"] == "retrieve_memory"
        data = {"candidates": [{"content": {"parts": [{"functionCall": {"name": "retrieve_memory", "args": {}}, "thoughtSignature": "opaque"}]}}]}
    else:
        if provider != "deepseek":
            assert payload["messages"][1]["content"][1]["type"] == "image_url"
        data = {"choices": [{"message": assistant}]}
    parsed = parse_response(provider, data)
    assert parsed["tool_calls"][0]["function"]["name"] == "retrieve_memory"
    if provider == "gemini":
        _, _, second = request_payload(config, "system", [{"role": "user", "content": "go"}, parsed], registry_tools)
        assert second["contents"][-1]["parts"][0]["thoughtSignature"] == "opaque"


@pytest.mark.parametrize("provider,data", [
    ("openai", {"choices": [{"finish_reason": "length"}]}),
    ("anthropic", {"stop_reason": "max_tokens"}),
    ("gemini", {"candidates": [{"finishReason": "MAX_TOKENS"}]}),
])
def test_truncated_model_output_is_rejected(provider, data):
    with pytest.raises(ValueError, match="长度上限"):
        parse_response(provider, data)


def test_runtime_feedback_survives_tasks_without_auto_promoting(store):
    seen = []
    def model(config, system, messages, tools=None, **kwargs):
        seen.append(json.loads(messages[0]["content"]))
        return answer("修改后的正文")
    runtime = AgentRuntime(store, model=model)
    t = task(store)
    runtime.stage({"taskId": t["id"], "stage": "draft"})
    runtime.stage({"taskId": t["id"], "stage": "refine", "instruction": "不要 Emoji"})
    runtime.stage({"taskId": t["id"], "stage": "refine", "instruction": "标题短一点", "remember": True})
    assert len(seen[-1]["activeInstructions"]) == 2
    assert [m["text"] for m in store.memories("alice")] == ["标题短一点"]
    t2 = task(store)
    runtime.stage({"taskId": t2["id"], "stage": "draft"})
    assert seen[-1]["relevantMemories"][0]["summary"] == "标题短一点"
    assert "text" not in seen[-1]["relevantMemories"][0]
    assert len(store.get_task(t["id"])["versions"]) == 3
    runtime.feedback({"taskId": t["id"]})
    assert any(m["kind"] == "episode" for m in store.memories("alice"))
    runtime.executor.shutdown()
    runtime.tools.browser.close()


def test_native_tool_loop_and_source_available_to_critique(store):
    seen = []
    def model(config, system, messages, tools=None, **kwargs):
        seen.append(messages)
        if len(messages) == 1:
            return answer("", [call("search_trends", {"query": "写作"})])
        assert messages[-1]["role"] == "tool"
        return answer("有来源的稿件")
    tools = ToolRegistry(store)
    tools.call = lambda *args, **kwargs: {"items": [{"id": "source_1", "title": "可靠资料", "url": "https://example.com", "snippet": "证据"}]}
    runtime = AgentRuntime(store, model=model, tools=tools)
    t = task(store)
    assert runtime.stage({"taskId": t["id"], "stage": "draft"})["text"] == "有来源的稿件"
    t = store.get_task(t["id"])
    built = ContextBuilder(store).build(t, "critique")
    assert json.loads(built["messages"][0]["content"])["sources"][0]["id"] == "source_1"
    assert any(e["kind"] == "tool" for e in store.events(t["id"]))
    runtime.executor.shutdown(); tools.browser.close()


def test_failed_stage_preserves_last_good_version_and_credentials_are_not_stored(store):
    runtime = AgentRuntime(store, model=lambda *a, **k: answer("有效稿件"))
    t = task(store)
    runtime.stage({"taskId": t["id"], "stage": "draft", "config": {"apiKey": "never-persist-this"}})
    artifact_id = store.get_task(t["id"])["currentArtifactId"]
    runtime.model = lambda *a, **k: answer("")
    with pytest.raises(ValueError):
        runtime.stage({"taskId": t["id"], "stage": "refine", "instruction": "缩短"})
    assert store.get_task(t["id"])["currentArtifactId"] == artifact_id
    with store.connect() as db:
        for table in ("tasks", "events", "jobs", "artifacts", "executions"):
            assert all("never-persist-this" not in r[0] for r in db.execute(f"SELECT data FROM {table}"))
    runtime.executor.shutdown(); runtime.tools.browser.close()


def test_tool_validation_scope_and_raw_formatting(store):
    registry = ToolRegistry(store)
    artifact = store.artifact("alice", None, "post", "🙂\n\n正文")
    with pytest.raises(ValueError):
        registry.call("read_artifact", {"artifact_id": artifact["id"]}, "bob")
    with pytest.raises(Exception):
        registry.call("search_trends", {"query": "x", "limit": 100}, "alice")
    registry._legacy = lambda *args: {"articles": [{"url": "https://www.zhihu.com/question/1/answer/2", "content": "🙂\n\n正文", "rawHtml": "<p>🙂</p><p>正文</p>"}]}
    result = registry.call("fetch_post", {"url": "https://www.zhihu.com/question/1/answer/2", "strategy": "crawler"}, "alice")
    saved = store.read_artifact(result["items"][0]["artifactId"], "alice")
    assert saved["content"]["rawHtml"] == "<p>🙂</p><p>正文</p>"
    assert result["items"][0]["content"] == "🙂\n\n正文"
    registry.browser.close()


def test_pending_browser_tool_pauses_and_resumes_with_same_session(store):
    arguments_seen = []
    def model(config, system, messages, tools=None):
        if len(messages) == 1:
            return answer("", [call("fetch_post", {"url": "https://www.zhihu.com/question/1/answer/2"})])
        return answer("恢复后的稿件")
    tools = ToolRegistry(store)
    def execute(name, args, *unused):
        arguments_seen.append(args)
        if len(arguments_seen) == 1:
            return {"status": "needs_human", "sessionId": "browser_resume", "message": "请登录"}
        return {"status": "completed", "items": []}
    tools.call = execute
    runtime = AgentRuntime(store, model=model, tools=tools)
    t = task(store)
    result = runtime.stage({"taskId": t["id"], "stage": "draft"})
    assert result["status"] == "needs_human"
    assert store.get_task(t["id"])["versions"] == []
    assert runtime.stage({"taskId": t["id"], "stage": "draft"})["text"] == "恢复后的稿件"
    assert arguments_seen[-1]["session_id"] == "browser_resume"
    assert "pendingTool" not in store.get_task(t["id"])
    runtime.executor.shutdown(); tools.browser.close()


def test_restart_marks_jobs_interrupted_and_preserves_versions(store):
    t = task(store)
    t["status"] = "running"; store.save_task(t)
    store.save_job({"id": "unfinished", "status": "running"})
    runtime = AgentRuntime(store)
    assert store.get_job("unfinished")["status"] == "interrupted"
    assert store.get_task(t["id"])["status"] == "interrupted"
    runtime.executor.shutdown(); runtime.tools.browser.close()


@pytest.mark.parametrize("url", ["http://www.zhihu.com/people/a", "https://evil.test/", "https://www.zhihu.com.evil.test/", "https://www.zhihu.com:444/", "https://user@www.zhihu.com/"])
def test_gui_rejects_out_of_scope_navigation(url):
    with pytest.raises(ValueError):
        zhihu_url(url)


def test_gui_needs_human_checkpoint_can_resume(store):
    class Page:
        url = "https://www.zhihu.com/people/alice"
        def wait_for_timeout(self, ms): pass
        def evaluate(self, script):
            return {"url": self.url, "title": "安全验证", "text": "请完成验证", "links": [], "articles": [], "account": "", "expandCount": 0}
    browser = BrowserAgent(store)
    state = {"id": "browser_test", "query": Page.url, "url": Page.url, "accountId": "alice", "visited": [], "articles": [], "candidates": [], "trace": []}
    store.save_job(state)
    browser.sessions["browser_test"] = (None, Page())
    result = browser.collect(Page.url, "alice", {}, session_id="browser_test")
    assert result["status"] == "needs_human"
    assert store.get_job("browser_test")["status"] == "needs_human"
    with pytest.raises(ValueError):
        browser.collect(Page.url, "bob", {}, session_id="browser_test")
    browser.sessions.clear(); browser.close()


def test_mcp_exposes_real_shared_tools_and_resources(store):
    from fastmcp import Client
    import backend.mcp_server as server
    server._registry = ToolRegistry(store)
    memory = store.put_memory("alice", "简短表达")
    t = store.create_task({"id": "alice"}, "测试")
    store.put_context_note(t["id"], "alice", "只在本任务中使用")
    async def run():
        async with Client(server.mcp) as client:
            names = {t.name for t in await client.list_tools()}
            assert names == {t["name"] for t in server.registry().definitions()}
            result = await client.call_tool("retrieve_memory", {"account_id": "alice"})
            assert "简短表达" in str(result)
            assert "简短表达" in str(await client.read_resource("xtransfer://accounts/alice/memories"))
            assert "简短表达" in str(await client.call_tool("read_memory", {"account_id": "alice", "memory_id": memory["id"]}))
            assert "简短表达" in str(await client.read_resource(f"xtransfer://accounts/alice/memories/{memory['id']}"))
            assert "只在本任务中使用" in str(await client.read_resource(f"xtransfer://accounts/alice/tasks/{t['id']}/context"))
            assert "三层记忆约定" in str(await client.read_resource("xtransfer://project/memory"))
    asyncio.run(run())
    server._registry.browser.close(); server._registry = None


def test_http_async_job_task_recovery_and_private_static_data(store):
    import backend.app as app
    app._agent_runtime = AgentRuntime(store, model=lambda *a, **k: answer("HTTP 测试稿件"))
    server = app.ReuseAddrHTTPServer(("::1", 0), app.ApiHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    # IPv4 loopback proxy configuration must not affect local test traffic.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    base = f"http://[::1]:{server.server_port}"
    def post(path, data):
        req = urllib.request.Request(base+"/api/agent/"+path, data=json.dumps(data).encode(), headers={"Content-Type": "application/json"})
        with opener.open(req, timeout=5) as response: return json.load(response)
    try:
        created = post("tasks/create", {"profile": {"id": "alice", "persona": "认真"}, "topic": "写作"})
        post("memory", {"scope": "context", "action": "save", "accountId": "alice", "taskId": created["id"], "text": "本任务需要保留案例"})
        context = post("memory", {"scope": "context", "accountId": "alice", "taskId": created["id"]})
        assert context["notes"][0]["text"] == "本任务需要保留案例"
        assert post("memory", {"scope": "project"})["layer"] == "project_static"
        with pytest.raises(urllib.error.HTTPError):
            post("memory", {"scope": "project", "action": "save", "text": "不应写入"})
        with pytest.raises(urllib.error.HTTPError):
            post("memory", {"scope": "context", "accountId": "bob", "taskId": created["id"]})
        job = post("jobs/start", {"kind": "stage", "payload": {"taskId": created["id"], "stage": "draft"}})
        import time
        for _ in range(50):
            job = post("jobs/get", {"jobId": job["id"]})
            if job["status"] in {"completed", "failed"}: break
            time.sleep(.02)
        assert job["status"] == "completed", job
        assert post("tasks/get", {"taskId": created["id"]})["draft"] == "HTTP 测试稿件"
        with pytest.raises(urllib.error.HTTPError) as error:
            opener.open(base+"/agent_data/agent.sqlite3")
        assert error.value.code == 403
        for method in ("GET", "HEAD"):
            with pytest.raises(urllib.error.HTTPError) as error:
                opener.open(urllib.request.Request(base+"/%2eenv.local", method=method))
            assert error.value.code == 403
    finally:
        server.shutdown(); server.server_close()
        app._agent_runtime.executor.shutdown(); app._agent_runtime.tools.browser.close(); app._agent_runtime = None
