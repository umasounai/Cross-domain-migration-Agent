"""Real local retrieval and provenance, with deterministic model fixtures."""
import json

import pytest

from backend.agent.context import ContextBuilder
from backend.agent.retrieval import chunks, citations_for
from backend.agent.runtime import AgentRuntime, StageOutputError
from backend.agent.store import Store, dumps
from backend.agent.tools import ToolRegistry
from backend.agent.workspace import Workspace
from tests.test_workspace import PROFILE, CONFIG, reply


pytestmark = pytest.mark.usefixtures("stub_workspace_route")


def test_chunks_preserve_original_offsets_and_cover_long_unicode_text():
    text = "  开头🙂\r\n" + "机械键盘适合长时间输入，注意手腕姿势。\n\n" * 180 + "末尾独有原文"
    covered = set()
    parts = list(chunks(text))
    for start, end, part in parts:
        assert part == text[start:end]
        assert len(part) <= 800
        covered.update(range(start, end))
    assert covered == set(range(len(text)))
    assert parts[-1][2].endswith("末尾独有原文")


def test_bm25_ranking_empty_results_account_isolation_and_corpus_boundary(tmp_path):
    store = Store(tmp_path/'agent.sqlite3')
    store.account({"articles": [{"title": "机械键盘选择", "url": "https://example.com/keyboard", "content": "机械键盘需要根据办公环境选择轴体。"}]}, "alice")
    reference = store.add_source("alice", "选择键盘时先确认办公噪声限制。", "办公设备参考")
    store.add_source("alice", "跑步需要循序渐进。", "跑步训练")
    store.add_source("bob", "机械键盘是另一个账号的私有资料。", "私有样本")
    store.artifact("alice", None, "draft", "机械键盘虚构结论")
    store.artifact("alice", None, "news_summary", {"content": "机械键盘未核实的摘要"})
    store.put_memory("alice", "机械键盘偏好不应作为事实资料")
    hits = store.retrieve_sources("alice", "机械键盘", 10)
    assert hits[0]["title"] == "机械键盘选择"
    assert {hit["sourceType"] for hit in hits} <= {"account_article", "reference_source"}
    assert all("私有" not in hit["text"] and "虚构" not in hit["text"] and "摘要" not in hit["text"] for hit in hits)
    assert store.retrieve_sources("alice", "火星探测器") == []
    assert store.retrieve_sources("alice", "   ") == []
    assert store.retrieve_sources("nobody", "机械键盘") == []
    source = store.retrieve_sources("alice", "噪声")[0]
    assert source["artifactId"] == reference["id"]
    with pytest.raises(ValueError, match="当前账号"):
        store.source_chunk("bob", source["chunkId"])
    saved = store.read_artifact(source["artifactId"], "alice")["content"]["content"]
    assert source["text"] == saved[source["start"]:source["end"]]


def test_existing_posts_and_profiles_backfill_idempotently(tmp_path):
    store = Store(tmp_path/'agent.sqlite3')
    with store.connect() as db:
        raw = {"id": "old-post", "accountId": "alice", "taskId": None, "kind": "post", "content": {"title": "旧资料", "content": "旧文章中的轴体对比。", "url": "https://example.com/old"}}
        db.execute("INSERT INTO artifacts VALUES(?,?,?,?)", (raw["id"], "alice", None, dumps(raw)))
        db.execute("INSERT INTO accounts VALUES(?,?)", ("alice", dumps({"articles": [{"title": "历史样本", "content": "旧账号的降噪经验。"}]})))
    for _ in range(2):
        migrated = Store(store.path)
        assert migrated.retrieve_sources("alice", "轴体")[0]["artifactId"] == "old-post"
        assert migrated.retrieve_sources("alice", "降噪")[0]["sourceType"] == "account_article"
        with migrated.connect() as db:
            assert db.execute("SELECT count(*) FROM source_documents").fetchone()[0] == 2


def test_reference_analysis_saves_full_original_as_retrievable_material(tmp_path):
    store = Store(tmp_path/'agent.sqlite3')
    registry = ToolRegistry(store, model=lambda *a: reply(dict(hook="问题", emotion="平实", structure=["问题", "建议"], driver="实用", topic="办公")))
    try:
        text = "参考文章原文：远程办公需要先检查光线。"
        result = registry.call("decompose_reference", {"text": text, "title": "远程办公"}, "alice")
        hit = registry.call("retrieve_sources", {"query": "光线"}, "alice")["items"][0]
        assert hit["artifactId"] == result["sourceArtifactId"]
        assert hit["text"] == text
        assert hit["provesFact"] is False
    finally:
        registry.browser.close()


def retrieving_model(config, system, messages, tools=None):
    payload = json.loads(messages[0]["content"])
    stage = payload["stage"]
    if stage == "style":
        return reply(PROFILE)
    if stage == "critique":
        assert payload["sources"][0]["text"]
        return reply({"critiques": []})
    if stage == "refine":
        return reply("修改后的建议：办公时注意键盘噪声。[资料1]")
    if len(messages) == 1:
        assert "retrieve_sources" in {tool["name"] for tool in tools}
        return {"role": "assistant", "content": "", "tool_calls": [{"id": "retrieve-call", "type": "function", "function": {"name": "retrieve_sources", "arguments": dumps({"query": "键盘噪声", "limit": 1})}}]}
    item = json.loads(messages[-1]["content"])["items"][0]
    return reply({"kind": "draft", "content": f"办公时注意键盘噪声。{item['citationMarker']}"})


def test_native_retrieval_citations_revision_and_restart_preserve_provenance(tmp_path):
    runtime = AgentRuntime(Store(tmp_path/'agent.sqlite3'), model=retrieving_model)
    try:
        workspace = Workspace(runtime)
        project = workspace.create_project({"name": "办公账号", "posts": "真实历史文章：共享办公室应注意键盘噪声。"})
        project = workspace.analyze_project({"projectId": project["id"], "config": CONFIG})["project"]
        conversation = workspace.data.create_conversation(project["id"])
        workspace.submit_turn({"conversationId": conversation["id"], "text": "从历史文章中找依据写一篇办公建议", "requestId": "turn1"})
        result = workspace.run_turn({"conversationId": conversation["id"], "config": CONFIG})
        snapshot = workspace.data.snapshot(conversation["id"])
        citation = snapshot["messages"][-1]["citations"][0]
        assert citation["marker"] == "[资料1]" and citation["provesFact"] is False
        assert snapshot["messages"][-1]["content"][citation["draftStart"]:citation["draftEnd"]] == "[资料1]"
        revised = runtime.stage({"taskId": snapshot["task"]["id"], "stage": "refine", "instruction": "改短一点", "config": CONFIG})
        assert revised["citations"][0]["chunkId"] == citation["chunkId"]
        assert len(workspace.data.snapshot(conversation["id"])["messages"]) == 2
        restarted = Store(runtime.store.path)
        assert restarted.read_artifact(revised["artifactId"], project["accountId"])["citations"] == revised["citations"]
        assert result["message"]["artifactId"] == snapshot["messages"][-1]["artifactId"]
        runtime.model = lambda *a: reply("已删除相关表述的新版稿件。")
        removed = runtime.stage({"taskId": snapshot["task"]["id"], "stage": "refine", "instruction": "去掉引用对应的内容", "config": CONFIG})
        assert removed["citations"] == []
    finally:
        runtime.executor.shutdown(); runtime.tools.browser.close()


def test_fabricated_or_unseen_citations_cannot_overwrite_valid_draft(tmp_path):
    runtime = AgentRuntime(Store(tmp_path/'agent.sqlite3'), model=lambda *a: reply("不存在的依据。[资料999]"))
    try:
        task = runtime.store.create_task({"id": "alice"}, "改稿")
        original = runtime._version(task, "有效旧稿", "user_edit")
        runtime.store.save_task(task)
        with pytest.raises(StageOutputError, match="未提供"):
            runtime.stage({"taskId": task["id"], "stage": "refine", "instruction": "润色", "config": CONFIG})
        assert runtime.store.get_task(task["id"])["currentArtifactId"] == original["id"]
        assert len(runtime.store.get_task(task["id"])["versions"]) == 1
    finally:
        runtime.executor.shutdown(); runtime.tools.browser.close()


def test_citations_reject_cross_account_and_modified_evidence(tmp_path):
    store = Store(tmp_path/'agent.sqlite3')
    store.add_source("alice", "键盘轴体参考正文")
    item = {**store.retrieve_sources("alice", "轴体")[0], "citationKey": "资料1"}
    execution = {"messages": [{"role": "user", "content": dumps({"sources": [item]})}]}
    with pytest.raises(ValueError, match="当前账号"):
        citations_for("说明。[资料1]", execution, store, "bob")
    item["text"] = "伪造正文"
    execution["messages"][0]["content"] = dumps({"sources": [item]})
    with pytest.raises(ValueError, match="不一致"):
        citations_for("说明。[资料1]", execution, store, "alice")
    with store.connect() as db:
        artifact = json.loads(db.execute("SELECT data FROM artifacts WHERE id=?", (item["artifactId"],)).fetchone()[0])
        artifact["content"]["content"] = "被外部更改的原文"
        db.execute("UPDATE artifacts SET data=? WHERE id=?", (dumps(artifact), item["artifactId"]))
    with pytest.raises(ValueError, match="保存的原文不一致"):
        store.source_chunk("alice", item["chunkId"])


def test_source_retrieval_resume_reuses_saved_results_and_citation_labels(tmp_path, monkeypatch):
    from backend.agent.loop import PersistentLoop
    class Crash(BaseException):
        pass
    runtime = AgentRuntime(Store(tmp_path/'agent.sqlite3'), model=retrieving_model)
    original = PersistentLoop.apply_result
    try:
        task = runtime.store.create_task({"id": "alice", "articles": [{"content": "办公室应注意键盘噪声。"}]}, "写稿")
        def crash_before_apply(*args):
            raise Crash()
        monkeypatch.setattr(PersistentLoop, "apply_result", crash_before_apply)
        with pytest.raises(Crash):
            runtime.stage({"taskId": task["id"], "stage": "respond", "instruction": "写稿", "config": CONFIG})
        monkeypatch.setattr(PersistentLoop, "apply_result", original)
        monkeypatch.setattr(runtime.store, "retrieve_sources", lambda *a: pytest.fail("已保存的检索结果不应重跑"))
        result = runtime.stage({"taskId": task["id"], "stage": "respond", "resume": True, "config": CONFIG})
        assert result["citations"][0]["citationKey"] == "资料1"
        assert len(runtime.store.get_task(task["id"])["sources"]) == 1
    finally:
        runtime.executor.shutdown(); runtime.tools.browser.close()


def test_project_deletion_removes_retrieval_index(tmp_path):
    runtime = AgentRuntime(Store(tmp_path/'agent.sqlite3'), model=retrieving_model)
    try:
        workspace = Workspace(runtime)
        project = workspace.create_project({"name": "办公账号", "posts": "键盘噪声参考。"})
        project = workspace.analyze_project({"projectId": project["id"], "config": CONFIG})["project"]
        assert runtime.store.retrieve_sources(project["accountId"], "噪声")
        workspace.delete_project(project["id"])
        assert runtime.store.retrieve_sources(project["accountId"], "噪声") == []
        with runtime.store.connect() as db:
            for table in ("source_documents", "source_chunks", "source_terms"):
                assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
    finally:
        runtime.executor.shutdown(); runtime.tools.browser.close()


def test_chat_source_cards_original_material_reload_and_mobile(tmp_path, monkeypatch):
    import threading
    import backend.app as app
    import backend.services.profile_store as profiles
    from playwright.sync_api import sync_playwright, expect

    monkeypatch.setattr(profiles, "STORAGE_DIR", tmp_path/'reports')
    runtime = AgentRuntime(Store(tmp_path/'agent.sqlite3'), model=retrieving_model)
    monkeypatch.setattr(app, "_agent_runtime", runtime)
    server = app.ReuseAddrHTTPServer(('::1', 0), app.ApiHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        workspace = Workspace(runtime)
        project = workspace.create_project({"name": "办公账号", "posts": "真实历史文章：共享办公室应注意键盘噪声。"})
        project = workspace.analyze_project({"projectId": project["id"], "config": CONFIG})["project"]
        # Include an untrusted URL and HTML-like source text: display must stay safe.
        runtime.store.add_source(project["accountId"], "键盘噪声需要注意。<script>window.sourceExecuted=true</script>", "键盘噪声参考", "javascript:alert(1)")
        conversation = workspace.data.create_conversation(project["id"])
        workspace.submit_turn({"conversationId": conversation["id"], "text": "找依据写办公建议", "requestId": "ui-turn"})
        workspace.run_turn({"conversationId": conversation["id"], "config": CONFIG})
        base = f'http://localhost:{server.server_port}'
        errors = []
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 1100, "height": 850})
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base) else route.abort())
            page.goto(base)
            page.locator('.project-heading').click()
            expect(page.locator('.message-body').last).to_contain_text('[资料1]')
            page.locator('.source-citations summary').click()
            expect(page.locator('.source-citation blockquote')).to_contain_text('键盘噪声')
            expect(page.locator('.source-citation')).to_contain_text('原文第')
            assert not page.locator('.source-citation a[href^="javascript:"]').count()
            assert page.evaluate('window.sourceExecuted') is None
            page.get_by_role('button', name='查看保存的原文').click()
            expect(page.locator('#info-content')).to_contain_text('键盘噪声')
            assert '[object Object]' not in page.locator('#info-content').inner_text()
            assert '版本 0' not in page.locator('#info-title').inner_text()
            page.locator('#info-dialog .close-dialog').click()
            page.reload()
            expect(page.locator('.source-citations')).to_have_count(1)
            page.set_viewport_size({"width": 390, "height": 844})
            page.locator('.source-citations summary').click()
            expect(page.locator('.source-citation blockquote')).to_be_visible()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.screenshot(path='/tmp/xtransfer-source-citations-mobile.png', full_page=True)
            assert not errors
            browser.close()
    finally:
        server.shutdown(); server.server_close()
        runtime.executor.shutdown(); runtime.tools.browser.close()
