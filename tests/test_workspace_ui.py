"""Real local HTTP + Chromium; vendor APIs and platforms are fixture-only."""
import pytest

import json
import threading

from playwright.sync_api import sync_playwright, expect

from backend.agent.runtime import AgentRuntime
from backend.agent.store import Store
from tests.test_workspace import PROFILE, CONFIG, reply


pytestmark = pytest.mark.usefixtures("stub_workspace_route")


def test_chat_projects_tools_reflection_memory_reload_and_mobile(tmp_path, monkeypatch):
    import backend.app as app
    import backend.services.profile_store as profiles
    from backend.services import topic_news

    monkeypatch.setenv("BOCHA_API_KEY", "fixture-key")
    searched = []
    def web_search(query, limit, start, today, api_key):
        searched.append(query)
        return [{"title": "键盘办公案例", "url": "https://industry.example/office", "source": "行业观察",
                 "publishedAt": today.isoformat(), "snippet": "远程办公场景下的键盘使用案例。"}]
    monkeypatch.setattr(topic_news, "_search_bocha", web_search)
    prior = profiles.STORAGE_DIR; profiles.STORAGE_DIR = tmp_path/'reports'
    seen, errors = [], []
    def model(config, system, messages, tools=None):
        data = json.loads(messages[0]['content']); seen.append(data)
        if data['stage'] == 'style': return reply(PROFILE)
        if data['stage'] == 'analyze': return reply(dict(hook='提问', emotion='平实', structure=['问题', '结论'], driver='实用', topic='键盘'))
        if data['stage'] == 'respond':
            if '近期案例' in data['currentRequest']:
                if len(messages) == 1:
                    assert 'search_trends' in system
                    return dict(role='assistant', content='', tool_calls=[{
                        'id': 'web-call', 'type': 'function', 'function': {
                            'name': 'search_trends', 'arguments': json.dumps({'query': '远程办公新人 键盘使用案例', 'limit': 1}),
                        },
                    }])
                assert json.loads(messages[-1]['content'])['items'][0]['title'] == '键盘办公案例'
                return reply({'kind': 'answer', 'content': '找到一条和远程办公场景相关的案例。'})
            if '参考文章' in data['currentRequest'] and len(messages) == 1:
                return dict(role='assistant', content='', reasoning_content='PRIVATE_REASONING_MUST_NOT_RENDER', tool_calls=[{'id': 'reference-call', 'type': 'function', 'function': {'name': 'decompose_reference', 'arguments': json.dumps({'text': data['currentRequest']})}}])
            return reply({'kind': 'draft' if '写稿' in data['currentRequest'] else 'answer', 'content': '初稿🙂\n\n这是完整的正文。' if '写稿' in data['currentRequest'] else '已分析参考：先提问，再给结论。'})
        if data['stage'] == 'critique': return reply({'critiques': []})
        if data['stage'] == 'polish': return reply('初稿\n\n这是完整的正文。')
        if data['stage'] == 'verify': return reply({'checks': [], 'new_issues': []})
        raise AssertionError(data['stage'])
    runtime = AgentRuntime(Store(tmp_path/'agent.sqlite3'), model=model); app._agent_runtime = runtime
    server = app.ReuseAddrHTTPServer(('::1', 0), app.ApiHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://localhost:{server.server_port}'
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width':1440,'height':1000})
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base) else route.abort())
            page.goto(base)
            expect(page.get_by_role('heading', name='让内容，更像你。')).to_be_visible()
            page.screenshot(path='/tmp/xtransfer-chat-welcome.png', full_page=True)
            page.evaluate("""config => { localStorage.setItem('xtrans_api_configs_list', JSON.stringify([{id:'fixture',name:'离线验证模型',...config}])); localStorage.setItem('xtrans_active_config_id','fixture'); }""", CONFIG)
            page.reload()
            page.get_by_role('button', name='＋ 新建账号项目').click()
            page.locator('#project-form [name=name]').fill('数码账号')
            page.locator('#project-form [name=posts]').fill('真实账号样本：先说结论，解释键盘的选择。')
            page.get_by_role('button', name='分析账号并创建项目').click()
            expect(page.locator('#message-input')).to_be_enabled(timeout=15000)
            expect(page.locator('.project-heading.active')).to_contain_text('数码账号')
            page.locator('#message-input').fill('请拆解这篇参考文章：为什么键盘会影响办公？先确定需求，再选键盘。')
            page.locator('#send-button').click()
            expect(page.locator('.message.assistant .message-body')).to_contain_text('先提问', timeout=15000)
            expect(page.locator('.execution')).not_to_have_attribute('open', '')
            page.locator('.execution summary').click()
            expect(page.locator('.execution-body')).to_contain_text('解构参考内容 · 完成')
            assert 'PRIVATE_REASONING_MUST_NOT_RENDER' not in page.locator('body').inner_text()
            assert not any(s['stage'] == 'critique' for s in seen)
            first_conversation = page.locator('.conversation-item.active').get_attribute('data-conversation-id')
            expect(page.locator('#send-button')).to_be_enabled()
            page.locator('#message-input').fill('请写稿，不要 Emoji')
            page.locator('#remember').check(); page.locator('#send-button').click()
            expect(page.locator('.message.assistant .message-body').last).to_contain_text('完整的正文', timeout=15000)
            expect(page.locator('#send-button')).to_be_enabled(timeout=15000)
            latest = page.locator('.execution').last
            expect(latest).not_to_have_attribute('open', '')
            latest.locator('summary').click()
            expect(latest).to_contain_text('发现问题 → 修改内容 → 复核结果')
            expect(latest).to_contain_text('依据：对话中的用户要求 · 已关联')
            expect(latest).to_contain_text('程序复核')
            expect(latest).to_contain_text('已解决')
            expect(latest).to_contain_text('修改前：初稿🙂')
            expect(latest).to_contain_text('修改后：初稿')
            page.screenshot(path='/tmp/xtransfer-chat-reflection.png', full_page=True)
            page.get_by_role('button', name='记忆', exact=True).click()
            expect(page.locator('#info-content')).to_contain_text('上下文内记忆')
            expect(page.locator('#info-content')).to_contain_text('memory://')
            expect(page.locator('#info-content')).to_contain_text('三层记忆约定')
            page.get_by_role('textbox', name='保存对话笔记').fill('本对话优先讨论键盘使用场景')
            page.get_by_role('button', name='保存对话笔记').click()
            expect(page.locator('#info-content')).to_contain_text('本对话优先讨论键盘使用场景')
            page.locator('#info-dialog .close-dialog').click()
            page.get_by_role('button', name='账号画像').click()
            expect(page.locator('#info-content')).to_contain_text('认真')
            page.locator('#info-dialog .close-dialog').click()
            page.get_by_role('button', name='＋ 新对话', exact=True).click()
            expect(page.locator('.message')).to_have_count(0)
            expect(page.locator('#message-input')).to_be_enabled()
            second_conversation = page.locator('.conversation-item.active').get_attribute('data-conversation-id')
            assert first_conversation != second_conversation
            page.get_by_role('button', name='查找近期选题').click()
            page.locator('#send-button').click()
            expect(page.locator('.message.assistant .message-body')).to_contain_text('找到一条', timeout=15000)
            expect(page.locator('#send-button')).to_be_enabled()
            page.locator('.execution summary').click()
            web_link = page.locator('.execution-body').get_by_role('link', name='键盘办公案例')
            expect(web_link).to_have_attribute('href', 'https://industry.example/office')
            assert searched == ['远程办公新人 键盘使用案例']
            second_context = [s for s in seen if s['stage'] == 'respond'][-1]
            assert 'conversationHistory' not in second_context
            assert second_context['relevantMemories'] and 'text' not in second_context['relevantMemories'][0]
            page.locator(f'[data-conversation-id="{first_conversation}"]').click()
            expect(page.locator('.message.assistant')).to_have_count(2)
            page.reload()
            expect(page.locator('.message.assistant')).to_have_count(2)
            expect(page.locator('.execution').last).not_to_have_attribute('open', '')
            page.get_by_role('button', name='接受此稿').click()
            expect(page.locator('#notice')).to_contain_text('已记录接受的稿件')
            page.get_by_role('button', name='＋ 新建账号项目').click()
            page.locator('#project-form [name=name]').fill('另一个账号')
            page.locator('#project-form [name=posts]').fill('另一账号的真实代表文章。')
            page.get_by_role('button', name='分析账号并创建项目').click()
            expect(page.locator('#project-title')).to_have_text('另一个账号-手动导入')
            expect(page.locator('#message-input')).to_be_enabled(timeout=15000)
            assert len([s for s in seen if s['stage'] == 'style']) == 2
            assert len({p['accountId'] for p in __import__('backend.agent.workspace_store', fromlist=['WorkspaceStore']).WorkspaceStore(runtime.store).projects()}) == 2
            page.get_by_role('button', name='记忆', exact=True).click()
            assert '请写稿' not in page.locator('#info-content').inner_text()
            page.locator('#info-dialog .close-dialog').click()
            page.set_viewport_size({'width':390,'height':844})
            page.get_by_role('button', name='切换项目列表').click()
            page.locator('.project-heading', has_text='数码账号').click()
            expect(page.locator('.message.assistant')).to_have_count(2)
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.locator('.execution').last.locator('summary').click()
            page.screenshot(path='/tmp/xtransfer-chat-mobile.png', full_page=True)
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown(); server.server_close(); runtime.executor.shutdown(); runtime.tools.browser.close()
        app._agent_runtime = None; profiles.STORAGE_DIR = prior


def test_chat_recovery_skips_uncertain_external_tool_without_duplicate_access(tmp_path):
    import backend.app as app
    import backend.services.profile_store as profiles
    from backend.agent.workspace import Workspace
    class Crash(BaseException): pass
    prior = profiles.STORAGE_DIR; profiles.STORAGE_DIR = tmp_path/'reports'
    store = Store(tmp_path/'agent.sqlite3')
    first = AgentRuntime(store, model=lambda *a, **k: reply(PROFILE))
    workspace = Workspace(first)
    project = workspace.create_project({'name': '恢复测试', 'posts': '真实账号文章', 'platform': 'manual'})
    workspace.analyze_project({'projectId': project['id'], 'config': CONFIG})
    conversation = workspace.data.create_conversation(project['id'])
    workspace.submit_turn({'conversationId': conversation['id'], 'text': '读取参考资料', 'requestId': 'uncertain'})
    call = {'id': 'external-read', 'type': 'function', 'function': {'name': 'fetch_post', 'arguments': json.dumps({'url': 'https://www.zhihu.com/question/1/answer/2'})}}
    first.model = lambda *a, **k: dict(role='assistant', content='', tool_calls=[call])
    accesses = []
    def interrupted(*a, **k): accesses.append('external-read'); raise Crash()
    first.tools.call = interrupted
    try:
        workspace.run_turn({'conversationId': conversation['id'], 'config': CONFIG})
    except Crash:
        pass
    finally:
        first.executor.shutdown(); first.tools.browser.close()
    resumed = []
    def restored(config, system, messages, tools=None):
        assert json.loads(messages[-1]['content'])['status'] == 'skipped'
        resumed.append(messages)
        return reply({'kind': 'answer', 'content': '已从检查点继续，没有重复访问。'})
    runtime = AgentRuntime(Store(store.path), model=restored)
    runtime.tools.call = lambda *a, **k: (_ for _ in ()).throw(AssertionError('跳过时不得再次访问'))
    app._agent_runtime = runtime
    server = app.ReuseAddrHTTPServer(('::1', 0), app.ApiHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://localhost:{server.server_port}'
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base) else route.abort())
            page.goto(base)
            page.evaluate("""config => { localStorage.setItem('xtrans_api_configs_list', JSON.stringify([{id:'fixture',name:'恢复模型',...config}]));localStorage.setItem('xtrans_active_config_id','fixture'); }""", CONFIG)
            page.reload()
            expect(page.locator('#recovery')).to_contain_text('重试可能再次访问外部服务')
            page.get_by_role('button', name='跳过未确认的工具').click()
            expect(page.locator('.message.assistant .message-body')).to_contain_text('没有重复访问', timeout=15000)
            expect(page.locator('#send-button')).to_be_enabled()
            assert accesses == ['external-read'] and len(resumed) == 1
            assert len(Workspace(runtime).data.messages(conversation['id'])) == 2
            browser.close()
    finally:
        server.shutdown(); server.server_close(); runtime.executor.shutdown(); runtime.tools.browser.close()
        app._agent_runtime = None; profiles.STORAGE_DIR = prior
