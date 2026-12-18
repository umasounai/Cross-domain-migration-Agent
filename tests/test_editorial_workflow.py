"""Regression coverage for account-specific discovery and post-draft browser use."""
import pytest

import json

from backend.agent.context import ContextBuilder
from backend.agent.browser import history_sample
from backend.agent.editorial import editorial_profile, sample_excerpt, topic_queries, verified_history
from backend.agent.reflection import rule_findings
from backend.services import topic_news
from tests.test_langgraph_workflow import ready_workspace, run, workspace_factory
from tests.test_workspace import reply


pytestmark = pytest.mark.usefixtures("stub_workspace_route")


def mixed_corpus():
    author = "Editor\u200b\n"
    titles = ["从一部小说谈现代孤独", "读王小波的杂文", "为什么游戏玩家在意社区评价", "一次AI模型排行榜争议"]
    return [
        dict(author="平台小管家", title="社区认证常见问题", content="填写资料并申请个人认证。"),
        *[dict(author=author, title=title, url=f"https://example.test/{i}",
                content="我想从一个具体细节说起。\n\n首先看看这个问题为何出现。\n\n再回到最初的分歧。")
          for i, title in enumerate(titles)],
    ]


def test_history_sampling_keeps_recent_and_older_observed_entries():
    candidates = [{"url": str(i)} for i in range(30)]
    sample = history_sample(candidates, 10)
    assert sample[:3] == candidates[:3]
    assert sample[-1] == candidates[-1]
    assert len({item["url"] for item in sample}) == 10
    excerpt = sample_excerpt("开段。" + "这是前半段。" * 800 + "中间。" + "这是后半段。" * 800 + "尾段。", 1500)
    assert excerpt.startswith("开段。") and excerpt.endswith("尾段。")
    assert len(excerpt.encode("utf-8")) <= 1500


def test_verified_sources_ground_domains_and_style_across_stages(workspace_factory):
    workspace = workspace_factory(lambda *a, **k: reply(""))
    corpus = mixed_corpus()
    profile = {"id": "account", "positioning": "平台认证与规则", "articles": corpus}
    assert len(verified_history(corpus)) == 4
    editorial = editorial_profile(profile)
    assert editorial["excludedTitles"] == ["社区认证常见问题"]
    assert {item["name"] for item in editorial["domains"]} == {
        "文学阅读与思想评论", "游戏与社群文化", "AI 产品与技术评测",
    }
    assert "游戏 玩家 社区争议" in topic_queries(profile, "结合我的账号画像，推荐适合账号的热点选题")
    assert not topic_queries(profile, "结合我的账号画像，推荐关于科幻小说的选题")

    task = workspace.store.create_task(profile, "分析AI模型评测")
    for stage in ("respond", "critique", "polish", "verify"):
        context = ContextBuilder(workspace.store).build(task, stage, draft="文章首段。", role="writer")
        data = json.loads(context["messages"][0]["content"])
        assert not data["accountProfile"].get("positioning")
        assert data["styleExamples"][0]["title"] == "一次AI模型排行榜争议"
        assert data["styleExamples"][0]["development"]
        assert "社区认证常见问题" not in json.dumps(data, ensure_ascii=False)
    findings = rule_findings(task, "# 总标题\n\n## 功能介绍\n\n## 优势\n\n## 对用户的启示\n\n正文")
    assert findings[0]["dimension"] == "style"
    assert not rule_findings({**task, "currentRequest": "请使用小标题"}, "## 一\n## 二\n## 三")
    assert rule_findings(task, "文章已有问题与分析重点如下：\n\n# 真正的文章")[0]["ruleKey"] == "editorial_preamble"


def test_editorial_search_uses_distinct_queries_and_filters_off_domain(monkeypatch):
    called = []
    source = {
        "AI模型 评测 排行榜": ["AI模型排行榜发布新评测", "花园球赛周末开场"],
        "游戏 玩家 社区争议": ["游戏玩家讨论社区新规", "花园球赛周末开场"],
    }

    def fake_search(query, limit):
        called.append(query)
        return {"source": "本地测试", "query": query, "windowDays": 7, "items": [
            {"title": title, "url": f"https://example.test/{i}/{title}", "publishedAt": "2026-12-15"}
            for i, title in enumerate(source[query])
        ]}

    monkeypatch.setattr(topic_news, "search_topic_news", fake_search)
    result = topic_news.search_editorial_news(list(source))
    assert set(called) == set(source)
    assert {item["title"] for item in result["items"]} == {"AI模型排行榜发布新评测", "游戏玩家讨论社区新规"}
    assert all(item["matchedQuery"] in source for item in result["items"])


def tool_reply(name, argument, identifier):
    return {"role": "assistant", "content": "", "tool_calls": [{"id": identifier, "type": "function",
            "function": {"name": name, "arguments": json.dumps(argument)}}]}


def test_topic_turn_requires_fresh_search_and_does_not_open_webpages(workspace_factory, monkeypatch):
    queries = []

    def search(planned, limit):
        queries.extend(planned)
        return {"query": " | ".join(planned), "items": [{"title": "游戏社区新规", "url": "https://example.test/game"}]}

    monkeypatch.setattr(topic_news, "search_editorial_news", search)

    def model(config, system, messages, tools=None):
        assert {item["name"] for item in tools} == {"search_trends"}
        if len(messages) == 1:
            # A recap of old discoveries cannot pass as fresh research.
            return reply({"kind": "answer", "content": "旧结果"})
        if len(messages) == 2:
            return tool_reply("search_trends", {"query": "高质量内容创作"}, "fresh")
        return reply({"kind": "answer", "content": "找到了一条游戏社区的近期线索。"})

    workspace = workspace_factory(model)
    conversation = ready_workspace(workspace)
    project = workspace.data.project(conversation["projectId"])
    project["profile"]["articles"] = mixed_corpus()
    workspace.data.save_project(project)
    result = run(workspace, conversation, "topic", "继续帮我寻找适合账号的热门选题")
    assert result["message"]["kind"] == "answer"
    assert "旧结果" not in result["message"]["content"]
    assert len(queries) == 3
    assert "高质量内容创作" not in queries


def test_news_plus_write_researches_before_draft_and_reuses_failed_url(workspace_factory):
    opened = []
    model_stages = []
    url = "https://example.test/rss/article"
    request = "公众号上线新的能力。分析一下这个新闻，然后帮我写一篇文章"

    def model(config, system, messages, tools=None):
        data = json.loads(messages[0]["content"])
        stage = data["stage"]
        model_stages.append(stage)
        if stage == "research":
            if len(messages) == 1:
                first = tool_reply("fetch_post", {"url": url}, "first")
                first["tool_calls"] += tool_reply("fetch_post", {"url": url+"?utm_source=test"}, "duplicate")["tool_calls"]
                return first
            assert json.loads(messages[-1]["content"])["reuseReason"] == "previous_read_failed"
            return reply("未取得新闻原文，仅有待核实线索。")
        assert {"fetch_post", "search_trends"}.isdisjoint(tool["name"] for tool in tools)
        if stage == "respond":
            assert "待核实" in data["workflow"]["researchBrief"]
            return reply({"kind": "draft", "content": "先看创作者会面对什么选择。"})
        return reply({"critiques": []})

    workspace = workspace_factory(model)
    conversation = ready_workspace(workspace)

    def fetch(name, args, *rest):
        opened.append(args["url"])
        return {"status": "failed", "items": []}

    workspace.runtime.tools.call = fetch
    result = run(workspace, conversation, "write", request)
    assert result["message"]["kind"] == "draft"
    assert opened == [url]
    assert model_stages == ["research", "research", "respond", "critique"]
    assert any(event["kind"] == "tool_reused" for event in workspace.store.events(conversation["taskId"]))
