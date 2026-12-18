"""Automatic envelope correction stays inside the current chat operation."""
import pytest

import json
import threading

from playwright.sync_api import expect, sync_playwright

from backend.agent.runtime import AgentRuntime
from backend.agent.model_errors import ModelRateLimitError
from backend.agent.store import Store
from backend.agent.workspace import Workspace
from tests.test_workspace import PROFILE, CONFIG, reply


pytestmark = pytest.mark.usefixtures("stub_workspace_route")


def test_format_recovery_progress_and_readable_failure_without_duplicate_notice(tmp_path, monkeypatch):
    import backend.app as app
    import backend.services.profile_store as profiles

    release = threading.Event()
    calls = []
    def model(config, system, messages, tools=None):
        payload = json.loads(messages[0]['content'])
        if payload['stage'] == 'style': return reply(PROFILE)
        calls.append(payload['currentRequest'])
        if payload['currentRequest'] == '持续失败测试':
            return reply('持续返回普通文本')
        if len(messages) == 1:
            return reply('无法直接读取新闻原文，可以继续分析摘要。')
        assert tools is None
        assert release.wait(timeout=12), '测试没有及时释放格式修复请求'
        return reply({'kind': 'answer', 'content': '**已恢复回复**，可以继续分析新闻摘要。'})

    runtime = AgentRuntime(Store(tmp_path/'agent.sqlite3'), model=model)
    monkeypatch.setattr(app, '_agent_runtime', runtime)
    monkeypatch.setattr(profiles, 'STORAGE_DIR', tmp_path/'reports')
    workspace = Workspace(runtime)
    project = workspace.create_project({'name': '测试账号', 'posts': '真实代表文章。'})
    project = workspace.analyze_project({'projectId': project['id'], 'config': CONFIG})['project']
    workspace.data.create_conversation(project['id'])
    server = app.ReuseAddrHTTPServer(('::1', 0), app.ApiHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://localhost:{server.server_port}'
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width': 1100, 'height': 850})
            page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base) else route.abort())
            page.goto(base)
            page.evaluate('''config => {
                localStorage.setItem('xtrans_api_configs_list', JSON.stringify([{id:'fixture',name:'测试模型',...config}]));
                localStorage.setItem('xtrans_active_config_id','fixture');
            }''', CONFIG)
            page.reload()
            page.locator('.project-heading').click()
            page.locator('#message-input').fill('请分析近期新闻')
            page.locator('#send-button').click()
            expect(page.locator('.execution > summary')).to_contain_text('正在整理回复', timeout=10000)
            expect(page.locator('#recovery')).to_be_empty()
            release.set()
            expect(page.locator('.assistant .message-body')).to_contain_text('已恢复回复', timeout=10000)
            expect(page.locator('#message-input')).to_be_enabled(timeout=10000)
            expect(page.locator('#recovery')).to_be_empty()
            expect(page.locator('#notice')).to_be_empty()
            assert len(calls) == 2
            page.locator('#message-input').fill('持续失败测试')
            page.locator('#send-button').click()
            expect(page.locator('#recovery')).to_contain_text('自动修复未成功', timeout=10000)
            expect(page.locator('#notice')).to_be_empty()
            expect(page.locator('.execution > summary').last).to_contain_text('已暂停')
            assert 'kind=' not in page.locator('body').inner_text()
            assert len(calls) == 5
            expect(page.get_by_role('button', name='继续本轮回复', exact=True)).to_be_visible()
            expect(page.get_by_role('button', name='重新执行当前步骤', exact=True)).to_be_visible()
            # Existing failed jobs use the previous raw error text. A reload
            # should translate that message without touching historical data.
            task = workspace.data.snapshot(workspace.data.conversations(project['id'])[0]['id'])['task']
            job = runtime.store.get_job(task['conversationJobId'])
            job['error'] = '对话回复需要 kind=answer 或 draft，以及 content 字段'
            job.pop('errorCode', None)
            runtime.store.save_job(job)
            page.reload()
            expect(page.locator('#recovery')).to_contain_text('本轮进度已保存')
            assert 'kind=' not in page.locator('body').inner_text()
            page.screenshot(path='/tmp/xtransfer-format-recovery.png', full_page=True)
            browser.close()
    finally:
        release.set()
        server.shutdown(); server.server_close()
        runtime.executor.shutdown(); runtime.tools.browser.close()


def test_generated_draft_visible_during_failed_review_and_cached_recovery(tmp_path, monkeypatch):
    import backend.app as app
    import backend.services.profile_store as profiles

    release = threading.Event()
    calls = []
    def model(config, system, messages, tools=None):
        stage = json.loads(messages[0]['content'])['stage']
        if stage == 'style': return reply(PROFILE)
        calls.append(stage)
        if stage == 'respond': return reply({'kind': 'draft', 'content': '## 已保存稿件\n\n这是一篇已生成的完整初稿。'})
        assert stage == 'critique'
        assert release.wait(timeout=12)
        raise ModelRateLimitError(120)

    runtime = AgentRuntime(Store(tmp_path/'agent.sqlite3'), model=model)
    monkeypatch.setattr(app, '_agent_runtime', runtime)
    monkeypatch.setattr(profiles, 'STORAGE_DIR', tmp_path/'reports')
    workspace = Workspace(runtime)
    project = workspace.create_project({'name': '测试账号', 'posts': '真实代表文章。'})
    project = workspace.analyze_project({'projectId': project['id'], 'config': CONFIG})['project']
    conversation = workspace.data.create_conversation(project['id'])
    server = app.ReuseAddrHTTPServer(('::1', 0), app.ApiHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://localhost:{server.server_port}'
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width': 1100, 'height': 850})
            page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base) else route.abort())
            page.goto(base)
            page.evaluate('''config => {
                localStorage.setItem('xtrans_api_configs_list', JSON.stringify([{id:'fixture',name:'测试模型',...config}]));
                localStorage.setItem('xtrans_active_config_id','fixture');
            }''', CONFIG)
            page.reload(); page.locator('.project-heading').click()
            page.locator('#message-input').fill('请写一篇完整稿件')
            page.locator('#send-button').click()
            expect(page.locator('.draft-status')).to_have_text('稿件已生成 · 正在检查', timeout=10000)
            expect(page.locator('.assistant .message-body')).to_contain_text('这是一篇已生成的完整初稿')
            expect(page.get_by_role('button', name='复制当前稿件', exact=True)).to_be_visible()
            expect(page.get_by_role('button', name='接受此稿', exact=True)).to_have_count(0)
            release.set()
            expect(page.locator('#recovery')).to_contain_text('限流', timeout=10000)
            expect(page.locator('.draft-status')).to_have_text('稿件已保存 · 检查尚未完成')
            # Reproduce the exact persisted output from the previous release,
            # whose format-only retry consumed the final request and got 429.
            task = workspace.data.snapshot(conversation['id'])['task']
            execution = runtime.store.get_execution(task['executionId'], task['id'])
            execution.update(modelAttempts=5, repairingOutput=True, lastResponse=reply('{"critiques":[]}}'))
            runtime.store.save_execution(task, execution)
            page.reload()
            expect(page.locator('.draft-status')).to_contain_text('稿件已保存')
            expect(page.get_by_role('button', name='继续本轮回复', exact=True)).to_be_visible()
            page.get_by_role('button', name='继续本轮回复', exact=True).click()
            expect(page.get_by_role('button', name='接受此稿', exact=True)).to_be_visible(timeout=10000)
            expect(page.locator('.draft-status')).to_have_count(0)
            expect(page.locator('#recovery')).to_be_empty()
            expect(page.locator('.assistant .message-body')).to_have_count(1)
            assert calls == ['respond', 'critique'], '恢复已保存审核不得增加模型调用'
            page.screenshot(path='/tmp/xtransfer-saved-draft-recovery.png', full_page=True)
            browser.close()
    finally:
        release.set()
        server.shutdown(); server.server_close()
        runtime.executor.shutdown(); runtime.tools.browser.close()
