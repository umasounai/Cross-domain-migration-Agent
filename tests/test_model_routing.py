"""Model routing through the workspace, including retries and persisted plans."""

import json

import pytest

from backend.agent.routing import decide_turn
from tests.test_langgraph_workflow import ready_workspace, run, workspace_factory
from tests.test_workspace import CONFIG, reply


def decision(intent, *, research=False, query="", reference_url=""):
    return reply(dict(intent=intent, research=research, query=query, reference_url=reference_url))


def test_implicit_revision_uses_history_and_resumes_the_previous_review(workspace_factory):
    calls = []

    def model(config, system, messages, tools=None):
        data = json.loads(messages[0]["content"])
        stage = data["stage"]
        calls.append(stage)
        if stage == "route":
            assert not tools
            if data["hasCurrentDraft"]:
                assert data["currentDraftExcerpt"] == "初版\n\n第二段像报告。"
                assert data["recentMessages"][-1]["content"] == data["currentDraftExcerpt"]
                return decision("revise", query="第二段改为口语表达")
            return decision("draft")
        if stage == "respond":
            if data["currentRequest"] == "第二段太像报告了，口语一点":
                assert data["resolvedQuery"] == "第二段改为口语表达"
                assert data["currentDraft"].startswith("初版")
                return reply(dict(kind="draft", content="初版\n\n这句话可以说得更直接。"))
            return reply(dict(kind="draft", content="初版\n\n第二段像报告。"))
        assert stage == "critique"
        return reply({"critiques": []})

    workspace = workspace_factory(model)
    conversation = ready_workspace(workspace)
    first = run(workspace, conversation, "draft", "请写一篇稿。")["message"]
    edited = run(workspace, conversation, "revise", "第二段太像报告了，口语一点")["message"]
    task_id = conversation["taskId"]
    thread = workspace.store.graph_review(task_id, first["artifactId"])
    assert workspace.store.graph_review(task_id, edited["artifactId"]) == thread
    assert "更直接" in edited["content"]
    resumed = workspace.run_turn({"conversationId": conversation["id"], "turnId": "revise", "config": CONFIG})
    assert resumed["message"]["id"] == edited["id"]
    assert calls == ["route", "respond", "critique", "route", "respond", "critique"]
    assert [event["intent"] for event in workspace.store.events(task_id) if event["kind"] == "route"] == ["draft", "revise"]


def test_model_selected_research_runs_before_writing_without_keyword_trigger(workspace_factory):
    calls = []

    def model(config, system, messages, tools=None):
        data = json.loads(messages[0]["content"])
        stage = data["stage"]
        calls.append(stage)
        if stage == "route":
            return decision("draft", research=True, query="设计展发布方公告 开放日期")
        if stage == "research":
            assert data["resolvedQuery"] == "设计展发布方公告 开放日期"
            return reply("暂未核实开放日期。")
        if stage == "respond":
            assert data["workflow"]["researchBrief"] == "暂未核实开放日期。"
            return reply(dict(kind="draft", content="开放安排请以发布方公告为准。"))
        assert stage == "critique"
        return reply({"critiques": []})

    workspace = workspace_factory(model)
    conversation = ready_workspace(workspace)
    result = run(workspace, conversation, "fresh", "开放那天说准了再给我成稿。")
    assert result["message"]["kind"] == "draft"
    assert calls == ["route", "research", "respond", "critique"]


def test_route_failure_can_resume_without_running_an_incorrect_stage(workspace_factory):
    calls = []
    permit = False

    def model(config, system, messages, tools=None):
        data = json.JSONDecoder().raw_decode(messages[0]["content"])[0]
        calls.append(data["stage"])
        if data["stage"] == "route":
            return decision("conversation") if permit else reply({"intent": "anything"})
        assert permit
        return reply(dict(kind="answer", content="普通回答"))

    workspace = workspace_factory(model)
    conversation = ready_workspace(workspace)
    with pytest.raises(ValueError, match="未返回有效"):
        run(workspace, conversation, "recover", "你好")
    assert calls == ["route", "route"]
    permit = True
    result = workspace.run_turn({"conversationId": conversation["id"], "turnId": "recover", "config": CONFIG})
    assert result["message"]["kind"] == "answer"
    assert calls == ["route", "route", "route", "respond"]


@pytest.mark.parametrize("actual, expected", [
    ("https://example.test/public", "https://example.test/public"),
    ("https://example.test/invented", ""),
])
def test_reference_url_must_be_supplied_by_current_user(actual, expected):
    plan, _ = decide_turn(
        lambda *_: decision("draft", reference_url=actual),
        {}, "参考 https://example.test/public 的结构，写一篇。参考正文：一段材料",
    )
    assert plan["reference_url"] == expected
    assert plan["inline_reference"]
