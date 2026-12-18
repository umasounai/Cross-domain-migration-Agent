"""Durable graph orchestration and hybrid memory integration."""
import json
import threading

import pytest

from backend.agent.context import ContextBuilder
from backend.agent.runtime import AgentRuntime
from backend.agent.store import Store
from backend.agent.workspace import Workspace
from tests.test_workspace import CONFIG, PROFILE, reply


pytestmark = pytest.mark.usefixtures("stub_workspace_route")


@pytest.fixture
def workspace_factory(tmp_path):
    runtimes = []

    def create(model):
        runtime = AgentRuntime(Store(tmp_path / "agent.sqlite3"), model=model)
        runtimes.append(runtime)
        return Workspace(runtime)

    yield create
    for runtime in runtimes:
        runtime.executor.shutdown()
        runtime.tools.browser.close()


def ready_workspace(workspace):
    account, profile = workspace.store.account({"id": "graph-account", "platform": "manual", **PROFILE})
    project = workspace.data.save_project(dict(id="graph-project", accountId=account, profile=profile,
                                               platform="manual", name="创作测试", status="ready"))
    return workspace.data.create_conversation(project["id"])


def run(workspace, conversation, turn_id, text, **options):
    payload = {"conversationId": conversation["id"], "turnId": turn_id, "config": CONFIG, **options}
    workspace.submit_turn({**payload, "requestId": turn_id, "text": text})
    return workspace.run_turn(payload)


def test_parallel_research_structure_context_and_trace(workspace_factory):
    barrier = threading.Barrier(2)
    thread_ids = set()
    writer_context = []
    calls = []

    def model(config, system, messages, tools=None):
        data = json.loads(messages[0]["content"])
        stage = data["stage"]
        calls.append(stage)
        if stage in {"analyze", "research"}:
            thread_ids.add(threading.get_ident())
            barrier.wait(timeout=5)
        if stage == "analyze":
            return reply(dict(hook="切入矛盾", emotion="递进", structure=["明确问题", "用故事展开"],
                              driver="实际收益", topic="写作"))
        if stage == "research":
            assert {item["name"] for item in tools} == {"search_trends", "fetch_post", "retrieve_sources", "read_artifact"}
            return reply("当前未取得可核实证据")
        if stage == "respond":
            writer_context.append(data)
            assert "search_trends" not in {item["name"] for item in tools}
            return {**reply(dict(kind="draft", content="一份可核查的稿件。")),
                    "usage": {"prompt_tokens": 44, "completion_tokens": 8}}
        assert stage == "critique"
        return reply({"critiques": [], "assessments": {"structure": "passed", "originality": "passed"}})

    workspace = workspace_factory(model)
    conversation = ready_workspace(workspace)
    preference = workspace.store.put_memory("graph-account", "写作偏好：先解释问题")
    result = run(workspace, conversation, "parallel", "请写一篇关于最新写作话题的稿件。参考正文：一段示例，先抛出问题，再展开。")
    assert result["message"]["kind"] == "draft"
    assert len(thread_ids) == 2
    assert calls[-2:] == ["respond", "critique"]
    context = writer_context[0]
    assert context["workflow"]["outline"]["sections"][1] == "用故事展开"
    assert "未取得" in context["workflow"]["researchBrief"]
    assert context["referenceSkeleton"]["emotion"] == "递进"
    assert preference["id"] in {item["id"] for item in context["relevantMemories"]}
    snapshot = workspace.data.snapshot(conversation["id"])
    assert snapshot["messages"][-1]["report"]["dimensions"]["originality"] == "passed"
    assert any(event.get("tokens", {}).get("totalTokens") == 52 for event in snapshot["events"])
    traces = {event["node"] for event in snapshot["events"] if event["kind"] == "graph_node" and event["durationMs"] >= 0}
    assert {"research", "structure", "persona", "outline", "context_builder", "writer", "evaluator"} <= traces


def test_human_revision_resumes_same_thread_then_confirmation_is_idempotent(workspace_factory):
    stages = []

    def model(config, system, messages, tools=None):
        data = json.loads(messages[0]["content"])
        stages.append(data["stage"])
        if data["stage"] == "critique":
            return reply({"critiques": []})
        if "修改" in data["currentRequest"]:
            assert data["currentDraft"] == "初版文章"
            return reply(dict(kind="draft", content="改好的文章"))
        return reply(dict(kind="draft", content="初版文章"))

    first = workspace_factory(model)
    conversation = ready_workspace(first)
    original = run(first, conversation, "initial", "请写一篇稿件")["message"]
    thread_id = first.store.graph_review(conversation["taskId"], original["artifactId"])
    assert thread_id
    assert first.store.memory_index("graph-account") == []
    second = workspace_factory(model)
    revised = run(second, conversation, "human-edit", "修改开头，先说结论")["message"]
    assert revised["artifactId"] != original["artifactId"]
    assert second.store.graph_review(conversation["taskId"], revised["artifactId"]) == thread_id
    assert stages == ["respond", "critique", "respond", "critique"]
    payload = {"taskId": conversation["taskId"], "artifactId": revised["artifactId"],
               "feedback": "设置长期偏好[开头]：先说结论"}
    saved = second.runtime.feedback(payload)
    assert saved["id"] == second.runtime.feedback(payload)["id"]
    assert {item["memoryLayer"] for item in second.store.memory_index("graph-account")} == {"episodic", "long_term"}
    assert len(second.store.get_task(conversation["taskId"])["versions"]) == 2
    with second.store.connect() as db:
        serialized = b"".join(row[0] for row in db.execute("SELECT checkpoint FROM checkpoints"))
        assert CONFIG["apiKey"].encode() not in serialized
    assert any(e.get("node") == "memory_update" for e in second.store.events(conversation["taskId"]))


def test_factual_revision_budget_uses_existing_evidence_only(workspace_factory):
    stages = []
    seen_targets = []

    def model(config, system, messages, tools=None):
        data = json.loads(messages[0]["content"])
        stage = data["stage"]
        stages.append(stage)
        if stage == "respond":
            return reply(dict(kind="draft", content="未经证实的比例是 80%。"))
        assert not {"search_trends", "fetch_post"} & {tool["name"] for tool in tools}
        if stage == "polish":
            seen_targets.append(data["workflow"]["repairTargets"])
            return reply("未经证实的比例是 80%。")
        if stage == "verify":
            return reply({"checks": [], "new_issues": []})
        return reply({"critiques": [dict(dimension="fact", severity="major", quote="未经证实的比例是 80%。",
                                         criterion_ref="rule:fact_grounding", explanation="缺少依据", action="查找证据或删去数字")]})

    workspace = workspace_factory(model)
    conversation = ready_workspace(workspace)
    result = run(workspace, conversation, "fact", "请写一篇有依据的稿件")
    assert stages == ["respond", "critique", "polish", "verify", "polish", "verify"]
    assert seen_targets == [["fact"], ["fact"]]
    report = workspace.store.read_artifact(result["message"]["reportId"], "graph-account")["content"]
    assert report["verdict"] == "needs_review"


def test_memory_operations_and_user_account_platform_boundaries(workspace_factory):
    workspace = workspace_factory(lambda *a, **k: pytest.fail("无需请求模型"))
    store = workspace.store
    store.account({"id": "pref", "platform": "zhihu"})
    manager = store.memory
    assert manager.from_feedback("pref", "本篇把标题改短", None, remember=True)["operation"] == "NOOP"
    first = manager.from_feedback("pref", "设置长期偏好[标题]：标题短一些", None)
    same = manager.from_feedback("pref", "设置长期偏好[标题]：标题短一些", None)
    next_version = manager.from_feedback("pref", "更新长期偏好[标题]：标题写成问句", None)
    assert [item["operation"] for item in [first, same, next_version]] == ["ADD", "NOOP", "UPDATE"]
    assert first["id"] == same["id"]
    assert store.read_memory(first["id"], "pref")["status"] == "superseded"
    with pytest.raises(ValueError, match="平台"):
        store.memory_index("pref", platform="wechat")
    with pytest.raises(ValueError, match="用户"):
        Store(store.path, user_id="another-owner").memory_index("pref")
    assert manager.from_feedback("pref", "忘记长期偏好[标题]", None)["operation"] == "DELETE"
    assert manager.from_feedback("pref", "忘记长期偏好[标题]", None)["operation"] == "NOOP"
    assert not store.memory_index("pref")


def test_dense_only_episode_and_context_compression(workspace_factory):
    workspace = workspace_factory(lambda *a, **k: pytest.fail("无需请求模型"))
    store = workspace.store
    store.account({"id": "graph-account"})
    episode = store.put_memory("graph-account", '{"topic":"咖啡风味","excerpt":"品尝方法"}',
                               kind="episode")

    class EmbeddingsFixture:
        namespace = "test-semantic-v1"

        def embed_query(self, text):
            return [1.0, 0.0]

        def embed_documents(self, texts):
            return [[1.0, 0.0] if "咖啡" in text else [0.0, 1.0] for text in texts]

    store.memory.embeddings = EmbeddingsFixture()
    assert store.memory_index("graph-account", "手冲入门")[0]["id"] == episode["id"]
    task = store.create_task({"id": "graph-account"}, "手冲入门")
    task["conversationHistory"] = [dict(id=f"message-{i}", role="user", content="一段无关历史。" * 300) for i in range(12)]
    built = ContextBuilder(store).build(task, "respond", draft="当前完整稿件", token_budget=2100)
    payload = json.loads(built["messages"][0]["content"])
    assert payload["currentDraft"] == "当前完整稿件"
    assert len(payload.get("conversationHistory", [])) < 4
    assert built["meta"]["estimatedInputTokens"] <= 2100


def test_research_tool_pause_resumes_once_and_passes_grounded_source_to_writer(workspace_factory):
    seen_tools = []

    def model(config, system, messages, tools=None):
        data = json.loads(messages[0]["content"])
        stage = data["stage"]
        if stage == "research" and len(messages) == 1:
            return {"role": "assistant", "content": "", "tool_calls": [{"id": "fetch", "type": "function",
                    "function": {"name": "fetch_post", "arguments": '{"url":"https://test.invalid/guide"}'}}]}
        if stage == "research":
            return reply("已读来源，保存原文。")
        if stage == "respond":
            source = next(item for item in data["sources"] if item.get("citationKey"))
            return reply({"kind": "draft", "content": "优先校对来源。[" + source["citationKey"] + "]"})
        assert stage == "critique"
        return reply({"critiques": []})

    first = workspace_factory(model)
    conversation = ready_workspace(first)
    first.runtime.tools.call = lambda name, args, *rest: (
        seen_tools.append(args) or {"status": "needs_human", "sessionId": "fixture-session", "message": "请继续"}
    )
    paused = run(first, conversation, "research-pause", "请写稿并搜索最新内容")
    assert paused["status"] == "needs_human"
    second = workspace_factory(model)

    def collect(name, args, account, config, task):
        seen_tools.append(args)
        assert args["session_id"] == "fixture-session"
        body = "指南说明需要逐一校对稿件中的来源。"
        artifact = second.store.add_source(account, body, "来源指南", args["url"], "post", task)
        return {"status": "completed", "items": [{"title": "来源指南", "content": body,
                 "artifactId": artifact["id"], "url": args["url"], "complete": True, "fullTextRetrieved": True}]}

    second.runtime.tools.call = collect
    result = second.run_turn({"conversationId": conversation["id"], "turnId": "research-pause", "config": CONFIG})
    snapshot = second.data.snapshot(conversation["id"])
    assert len(seen_tools) == 2
    assert len(snapshot["messages"][-1]["citations"]) == 1
    assert result["message"]["content"].endswith("[资料1]")


def test_style_and_structure_follow_distinct_repair_routes(workspace_factory):
    model_calls = []

    def model(config, system, messages, tools=None):
        data = json.loads(messages[0]["content"])
        stage = data["stage"]
        model_calls.append(stage)
        if stage == "analyze":
            return reply(dict(hook="明确矛盾", emotion="递进", structure=["先讲问题", "再给办法"],
                              driver="回报", topic="写作"))
        if stage == "respond":
            return reply(dict(kind="draft", content="稿件开头。第二段建议。"))
        if stage == "critique":
            return reply({"critiques": [
                dict(dimension="style", quote="稿件开头", criterion_ref="profile:language",
                     action="改成简洁语言"),
                dict(dimension="structure", quote="第二段建议", criterion_ref="structure:0",
                     action="将问题移到开头"),
            ]})
        if stage == "polish":
            assert data["workflow"]["outline"]["adjustments"] == ["将问题移到开头"]
            assert {item["summary"] for item in data["relevantMemories"]} == {"保持简洁"}
            return reply("第一段先讲问题。给一个办法。")
        report = data["reportToVerify"]
        return reply({"checks": [dict(issue_id=item["id"], status="resolved", evidence="已调整")
                                 for item in report["issues"]], "new_issues": []})

    workspace = workspace_factory(model)
    conversation = ready_workspace(workspace)
    workspace.store.put_memory("graph-account", "保持简洁")
    result = run(workspace, conversation, "targeted", "请写稿。参考正文：一段有结构的示例文本。")
    assert result["message"]["content"].startswith("第一段")
    assert model_calls == ["analyze", "respond", "critique", "polish", "verify"]
    events = workspace.store.events(conversation["taskId"])
    assert len([e for e in events if e.get("node") == "persona"]) == 2
    assert len([e for e in events if e.get("node") == "outline"]) == 2
