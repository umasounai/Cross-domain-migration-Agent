"""Local-only end-to-end fixtures. No real platform login or vendor API calls."""
import json
import threading

from playwright.sync_api import sync_playwright, expect

from backend.agent.browser import BrowserAgent, BrowserConnectionUnavailable
from backend.agent.runtime import AgentRuntime
from backend.agent.store import Store


def reply(text):
    return {"role": "assistant", "content": text, "tool_calls": [], "usage": {}}


def test_gui_connects_to_default_browser_instead_of_launching_chromium(tmp_path, monkeypatch):
    import backend.agent.browser as module
    context = object()
    calls = []

    class Chromium:
        def connect_over_cdp(self, *args, **kwargs):
            calls.append((args, kwargs))
            return type('Connected', (), {'contexts': [context]})()

        def launch_persistent_context(self, *args, **kwargs):
            raise AssertionError('不应启动独立 Chromium')

    browser = BrowserAgent(Store(tmp_path/'agent.sqlite3'))
    browser.playwright = type('Playwright', (), {'chromium': Chromium()})()
    monkeypatch.setattr(module, 'default_browser_channel', lambda: 'msedge')
    try:
        assert browser._launch_context(tmp_path) is context
        assert calls == [(('msedge',), {'no_defaults': True, 'timeout': 15000})]
    finally:
        browser.playwright = None
        browser.connected_browser = None
        browser.close()


def test_gui_reports_how_to_enable_existing_browser(tmp_path):
    class FixtureBrowser(BrowserAgent):
        def _launch_context(self, directory):
            raise BrowserConnectionUnavailable('请在默认浏览器启用远程调试')

    browser = FixtureBrowser(Store(tmp_path/'agent.sqlite3'))
    try:
        result = browser.collect('https://www.zhihu.com/people/alice/posts', 'alice', {}, mode='list')
        assert result['status'] == 'needs_human'
        assert '默认浏览器' in result['message']
    finally:
        browser.close()


def test_gui_collects_complete_post_with_raw_html_and_vision(tmp_path):
    import backend.agent.browser as module
    original_root = module.ROOT_DIR
    module.ROOT_DIR = tmp_path
    observed_images = []
    visited_urls = []
    class FixtureBrowser(BrowserAgent):
        def _launch_context(self, directory):
            context = self.playwright.chromium.launch_persistent_context(str(directory), headless=True)
            def route(request):
                visited_urls.append(request.request.url)
                if '/p/' in request.request.url:
                    body = '''<h1>测试标题</h1><div class="Post-Main"><span class="AuthorInfo-name">测试作者</span>
                      <div class="RichContent-inner"><div class="RichText">折叠正文</div></div>
                      <button onclick="document.querySelector('.RichText').innerText='🙂开头\\n\\n完整正文';this.remove()">展开阅读全文</button></div>'''
                else:
                    body = '<span class="ProfileHeader-name">测试作者</span><div class="Profile-main"><a href="https://zhuanlan.zhihu.com/p/123">文章一</a></div>'
                request.fulfill(status=200, content_type='text/html', body='<meta charset="utf-8">'+body)
            context.route('**/*', route)
            return context
    def model(config, system, messages, **kwargs):
        observed_images.append(messages[0]['content'][1]['type'])
        return reply('{"action":"expand","index":0,"reason":"正文尚未展开"}')
    store = Store(tmp_path/'agent.sqlite3')
    browser = FixtureBrowser(store, model=model)
    try:
        source = 'https://www.zhihu.com/people/alice/posts'
        listing = browser.collect(source, 'alice', {}, mode='list', limit=1)
        assert listing['status'] == 'completed'
        assert visited_urls[0] == source
        article = browser.collect(listing['items'][0]['url'], 'alice', {}, mode='fetch', limit=1, vision=True)
        assert article['status'] == 'completed', article
        assert article['items'][0]['content'] == '🙂开头\n\n完整正文'
        assert '完整正文' in article['items'][0]['rawHtml']
        assert observed_images == ['image']
    finally:
        browser.close(); module.ROOT_DIR = original_root


def test_gui_recovers_from_invalid_articles_route_using_observed_tab(tmp_path):
    import backend.agent.browser as module
    original_root = module.ROOT_DIR
    module.ROOT_DIR = tmp_path
    visited_urls = []
    source = 'https://www.zhihu.com/people/alice/articles'
    home = 'https://www.zhihu.com/people/alice'
    posts = home + '/posts'

    class FixtureBrowser(BrowserAgent):
        def _launch_context(self, directory):
            context = self.playwright.chromium.launch_persistent_context(str(directory), headless=True)
            def route(request):
                url = request.request.url
                visited_urls.append(url)
                if url == source:
                    request.fulfill(status=404, content_type='text/html; charset=utf-8', body='<title>404 - 知乎</title>你似乎来到了没有知识存在的荒原')
                elif url == home:
                    request.fulfill(status=200, content_type='text/html; charset=utf-8', body=f'<span class="ProfileHeader-name">测试作者</span><a href="{posts}">文章 2</a>')
                elif url == posts:
                    request.fulfill(status=200, content_type='text/html; charset=utf-8', body='<span class="ProfileHeader-name">测试作者</span><div class="Profile-main"><a href="https://zhuanlan.zhihu.com/p/123">热门文章</a></div>')
                else:
                    request.abort()
            context.route('**/*', route)
            return context

    store = Store(tmp_path/'agent.sqlite3')
    browser = FixtureBrowser(store, model=lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError('不应调用模型')))
    try:
        result = browser.collect(source, 'alice', {}, mode='list', limit=1)
        assert result['status'] == 'completed', (visited_urls, store.get_job(result['sessionId'])['trace'])
        assert visited_urls[:3] == [source, home, posts]
        assert result['items'][0]['url'] == 'https://zhuanlan.zhihu.com/p/123'
    finally:
        browser.close(); module.ROOT_DIR = original_root


def test_gui_waits_for_delayed_article_links(tmp_path):
    import backend.agent.browser as module
    original_root = module.ROOT_DIR
    module.ROOT_DIR = tmp_path
    source = 'https://www.zhihu.com/people/alice/posts'

    class FixtureBrowser(BrowserAgent):
        def _launch_context(self, directory):
            context = self.playwright.chromium.launch_persistent_context(str(directory), headless=True)
            def route(request):
                body = f'''<meta charset="utf-8"><span class="ProfileHeader-name">测试作者</span>
                    <a href="{source}">文章 1</a><div class="Profile-main" id="posts"></div>
                    <script>setTimeout(() => {{ document.querySelector('#posts').innerHTML =
                    '<a href="https://zhuanlan.zhihu.com/p/123">稍后加载的文章</a>'; }}, 800)</script>'''
                request.fulfill(status=200, content_type='text/html', body=body)
            context.route('**/*', route)
            return context

    browser = FixtureBrowser(Store(tmp_path/'agent.sqlite3'), model=lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError('不应过早结束采集')))
    try:
        result = browser.collect(source, 'alice', {}, mode='list', limit=1)
        assert result['status'] == 'completed', result
        assert result['items'][0]['url'] == 'https://zhuanlan.zhihu.com/p/123'
    finally:
        browser.close(); module.ROOT_DIR = original_root


def test_gui_resumes_old_signin_checkpoint_at_account_page(tmp_path):
    import backend.agent.browser as module
    original_root = module.ROOT_DIR
    module.ROOT_DIR = tmp_path
    source = 'https://www.zhihu.com/people/alice/posts'
    visited = []

    class FixtureBrowser(BrowserAgent):
        def _launch_context(self, directory):
            context = self.playwright.chromium.launch_persistent_context(str(directory), headless=True)
            def route(request):
                visited.append(request.request.url)
                body = '<meta charset="utf-8"><span class="ProfileHeader-name">测试作者</span><div class="Profile-main"><a href="https://zhuanlan.zhihu.com/p/123">文章</a></div>'
                request.fulfill(status=200, content_type='text/html', body=body)
            context.route('**/*', route)
            return context

    store = Store(tmp_path/'agent.sqlite3')
    store.save_job({'id':'browser_old', 'query':source, 'url':'https://www.zhihu.com/signin?next=%2F', 'accountId':'alice', 'visited':[], 'articles':[], 'candidates':[], 'trace':[]})
    browser = FixtureBrowser(store, model=lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError('不应读取登录页')))
    try:
        result = browser.collect(source, 'alice', {}, mode='list', limit=1, session_id='browser_old')
        assert result['status'] == 'completed', result
        assert visited[0] == source
    finally:
        browser.close(); module.ROOT_DIR = original_root


def test_ui_creation_refinement_preferences_versions_and_reload(tmp_path):
    import backend.app as app
    import backend.services.profile_store as profiles
    prior_store = profiles.STORAGE_DIR
    profiles.STORAGE_DIR = tmp_path/'reports'
    errors, requests_seen = [], []
    def model(config, system, messages, tools=None, **kwargs):
        data = json.loads(messages[0]['content'])
        requests_seen.append(data)
        stage = data['stage']
        if stage == 'style':
            return reply(json.dumps(dict(positioning='数码科普', persona='认真', audience='新手', content='经验', language='简洁', visual='短段落', emotion='平实', structure=['结论','解释'], interaction='提问', conversion='未知'), ensure_ascii=False))
        if stage == 'critique': return reply('{"critiques":[]}')
        if stage == 'refine': return reply(f"微调稿 {len(data['activeInstructions'])}\n\n保留之前的要求。")
        return reply('已完成的文章\n\n简洁、清楚的正文。')
    app._agent_runtime = AgentRuntime(Store(tmp_path/'agent.sqlite3'), model=model)
    server = app.ReuseAddrHTTPServer(('::1', 0), app.ApiHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    base = f'http://localhost:{server.server_port}'
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width':1440,'height':1100})
            page.on('pageerror', lambda e: errors.append(str(e)))
            page.on('dialog', lambda d: d.accept())
            page.route('**/*', lambda r: r.continue_() if r.request.url.startswith(base) else r.abort())
            page.goto(base+'/legacy.html')
            page.evaluate("""() => { localStorage.setItem('xtrans_api_configs_list', JSON.stringify([{id:'fixture',provider:'custom',apiKey:'ui-test-key',modelName:'fixture',baseUrl:'https://unused.invalid/v1'}]));localStorage.setItem('xtrans_active_config_id','fixture'); }""")
            page.reload()
            page.locator('#acc-niche').fill('数码科普')
            page.locator('#acc-posts').fill('🙂先说结论。\n\n再解释原因。')
            page.locator('#btn-analyze-style').click()
            expect(page.locator('#profile-persona')).to_have_text('认真', timeout=10000)
            page.evaluate('window.goToStep(3)')
            page.locator('#custom-topic').fill('如何选择键盘')
            page.locator('#btn-run-generation').click()
            expect(page.locator('#final-post-box')).to_contain_text('已完成的文章', timeout=15000)
            expect(page.locator('#btn-send-refinement')).to_be_enabled(timeout=15000)
            page.get_by_role('button', name='查看版本与偏好').click()
            page.locator('summary', has_text='上下文内记忆').click()
            page.locator('#agent-context-memory-input').fill('本任务保留键盘使用案例')
            page.get_by_role('button', name='保存任务笔记').click()
            expect(page.locator('#agent-context-memories')).to_contain_text('本任务保留键盘使用案例')
            page.locator('summary', has_text='项目级静态记忆').click()
            expect(page.locator('#agent-project-memory')).to_contain_text('三层记忆约定')
            page.locator('#remember-refinement').check()
            page.locator('#refinement-input').fill('不要 Emoji')
            page.locator('#btn-send-refinement').click()
            expect(page.locator('#final-post-box')).to_contain_text('微调稿 1', timeout=10000)
            expect(page.locator('#btn-send-refinement')).to_be_enabled()
            page.locator('#remember-refinement').uncheck()
            page.locator('#refinement-input').fill('标题短一点')
            page.locator('#btn-send-refinement').click()
            expect(page.locator('#final-post-box')).to_contain_text('微调稿 2', timeout=10000)
            page.get_by_role('button', name='查看版本与偏好').click()
            expect(page.locator('#agent-memories')).to_contain_text('不要 Emoji')
            expect(page.locator('#agent-memories .agent-memory-pointer')).to_contain_text('memory://')
            page.locator('summary', has_text='长期写作偏好').click()
            page.locator('#agent-memories').get_by_role('button', name='编辑').click()
            page.locator('#agent-memory-input').fill('允许少量 Emoji')
            page.get_by_role('button', name='保存长期偏好').click()
            expect(page.locator('#agent-memories')).to_contain_text('允许少量 Emoji')
            assert '不要 Emoji' not in page.locator('#agent-memories').inner_text()
            page.locator('summary', has_text='稿件版本').click()
            expect(page.locator('#agent-versions button')).to_have_count(4)
            page.locator('#agent-panel').screenshot(path='/tmp/xtransfer-agent-desktop.png')
            page.reload()
            page.locator('#tab-mode-saved').click()
            page.locator('.saved-profile-item').first.click()
            page.evaluate('window.goToStep(3)')
            page.get_by_role('button', name='恢复上次创作').click()
            expect(page.locator('#final-post-box')).to_contain_text('微调稿 2', timeout=10000)
            expect(page.locator('#agent-context-memories')).to_contain_text('本任务保留键盘使用案例')
            page.get_by_role('button', name='接受当前版本').click()
            expect(page.locator('#agent-status')).to_contain_text('已记录你接受的版本')
            page.set_viewport_size({'width':390,'height':844})
            page.locator('summary', has_text='长期写作偏好').click()
            page.locator('#agent-panel').screenshot(path='/tmp/xtransfer-agent-mobile.png')
            overflow = page.evaluate("""() => [...document.querySelectorAll('body *')].filter(e => {const r=e.getBoundingClientRect(); return r.width && r.right>innerWidth+1 && getComputedStyle(e).position!=='absolute';}).map(e=>({tag:e.tagName,class:e.className,right:e.getBoundingClientRect().right,width:e.getBoundingClientRect().width})).slice(0,12)""")
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), overflow
            assert not errors, errors
            last_refine = [r for r in requests_seen if r['stage'] == 'refine'][-1]
            assert [r['instruction'] for r in last_refine['activeInstructions']] == ['不要 Emoji','标题短一点']
            assert last_refine['workingMemory']['notes'][0]['text'] == '本任务保留键盘使用案例'
            assert all('text' not in item for item in last_refine['relevantMemories'])
            browser.close()
    finally:
        server.shutdown(); server.server_close()
        app._agent_runtime.executor.shutdown(); app._agent_runtime.tools.browser.close()
        app._agent_runtime = None; profiles.STORAGE_DIR = prior_store


def test_ui_restores_uncertain_tool_and_skips_without_repeating_access(tmp_path):
    import backend.app as app
    import backend.services.profile_store as profiles
    from backend.agent.tools import ToolRegistry
    class Crash(BaseException): pass
    prior_reports = profiles.STORAGE_DIR
    profiles.STORAGE_DIR = tmp_path/'reports'
    store = Store(tmp_path/'agent.sqlite3')
    profile = {"id": "fixture-account", "accountId": "fixture-account", "positioning": "数码科普", "persona": "认真", "structure": ["结论", "解释"]}
    task = store.create_task(profile, '恢复写作')
    profiles.save_profile({"id": profile['id'], "accountId": profile['accountId'], "name": "恢复测试账号", "profile": profile, "posts": "真实测试样本", "niche": "数码科普"})
    config = {"provider": "custom", "modelName": "fixture", "baseUrl": "https://unused.invalid/v1", "apiKey": "test-key"}
    tools = ToolRegistry(store)
    accesses = []
    def crashed_tool(name, *unused):
        accesses.append(name)
        raise Crash()
    tools.call = crashed_tool
    pending_call = {"id": "uncertain-post", "type": "function", "function": {"name": "fetch_post", "arguments": json.dumps({"url": "https://www.zhihu.com/question/1/answer/2"})}}
    first = AgentRuntime(store, tools=tools, model=lambda *a, **k: {"role": "assistant", "content": "", "tool_calls": [pending_call]})
    try:
        first.stage({"taskId": task['id'], "stage": "draft", "config": config})
    except Crash:
        pass
    finally:
        first.executor.shutdown(); tools.browser.close()
    resumed_messages = []
    def restored_model(config, system, messages, tools=None, **kwargs):
        stage = json.loads(messages[0]['content'])['stage']
        if stage == 'draft':
            resumed_messages.append(messages)
            assert json.loads(messages[-1]['content'])['status'] == 'skipped'
        return reply('{"critiques":[]}' if stage == 'critique' else '从检查点恢复的文章')
    runtime = AgentRuntime(Store(store.path), model=restored_model)
    runtime.tools.call = lambda *a, **k: (_ for _ in ()).throw(AssertionError('跳过时不能重复外部访问'))
    app._agent_runtime = runtime
    server = app.ReuseAddrHTTPServer(('::1', 0), app.ApiHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://localhost:{server.server_port}'
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width': 1200, 'height': 1000})
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.on('dialog', lambda dialog: dialog.accept())
            page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base) else route.abort())
            page.goto(base+'/legacy.html')
            page.evaluate("""config => { localStorage.setItem('xtrans_api_configs_list', JSON.stringify([{id:'fixture', ...config}]));localStorage.setItem('xtrans_active_config_id','fixture'); }""", config)
            page.reload()
            page.locator('#tab-mode-saved').click()
            page.locator('.saved-profile-item').first.click()
            page.evaluate('window.goToStep(3)')
            page.get_by_role('button', name='恢复上次创作').click()
            expect(page.locator('#agent-recovery')).to_be_visible()
            expect(page.locator('#agent-recovery-description')).to_contain_text('fetch_post')
            page.get_by_role('button', name='跳过未确认的工具').click()
            expect(page.locator('#final-post-box')).to_contain_text('从检查点恢复的文章', timeout=15000)
            expect(page.locator('#agent-recovery')).to_be_hidden()
            assert accesses == ['fetch_post']
            assert len(resumed_messages) == 1
            assert len(store.get_task(task['id'])['versions']) == 2
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown(); server.server_close()
        runtime.executor.shutdown(); runtime.tools.browser.close()
        app._agent_runtime = None; profiles.STORAGE_DIR = prior_reports
