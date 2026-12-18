"""Public web reading, HTTP-to-GUI fallback and search/read iteration."""
import json
import socket

import httpx
import pytest

from backend.agent import web
from backend.agent.browser import BrowserAgent, BrowserConnectionUnavailable
from backend.agent.runtime import AgentRuntime
from backend.agent.store import Store, dumps
from backend.agent.tools import ToolRegistry
from tests.test_workspace import CONFIG, reply


pytestmark = pytest.mark.usefixtures("stub_workspace_route")


BODY = '这是一篇无需登录的公开新闻，包含具体事件、背景信息和可供核对的原始材料。\n' * 12
ARTICLE = '<meta charset="utf-8"><title>公开新闻</title><h1>公开新闻标题</h1><article>' + ''.join(f'<p>{line}</p>' for line in BODY.splitlines()) + '</article>'


@pytest.fixture
def public_dns(monkeypatch):
    monkeypatch.setattr(web.socket, 'getaddrinfo', lambda host, port, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', port))])


@pytest.fixture(autouse=True)
def clear_proxy_dns_cache():
    web._public_proxy_addresses.cache_clear()
    yield
    web._public_proxy_addresses.cache_clear()


@pytest.mark.parametrize('url', ['file:///etc/passwd', 'javascript:alert(1)', 'http://127.0.0.1/', 'http://[::1]/',
    'https://192.168.1.1/', 'http://169.254.169.254/', 'https://localhost/', 'https://device.local/',
    'https://user:pass@news.example/story', 'https://news.example:8080/story', 'https://198.18.35.250/story'])
def test_public_web_reader_rejects_local_or_non_web_targets(url):
    with pytest.raises(ValueError):
        web.public_url(url)


def test_public_web_reader_checks_dns_addresses(monkeypatch):
    monkeypatch.setattr(web.socket, 'getaddrinfo', lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('10.0.0.1', 443))])
    with pytest.raises(ValueError, match='内网'):
        web.public_url('https://news.example/story', resolve=True)


def test_fake_ip_domain_requires_public_dns_confirmation_and_uses_fallback(monkeypatch):
    monkeypatch.setattr(web.socket, 'getaddrinfo', lambda host, port, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('198.18.35.250', port))])
    lookups = []
    def resolve(endpoint, **kwargs):
        lookups.append((endpoint, kwargs['params']))
        if 'cloudflare' in endpoint:
            raise httpx.ConnectTimeout('resolver unavailable')
        return httpx.Response(200, request=httpx.Request('GET', endpoint), json={
            'Status': 0, 'Answer': [{'name': 'www.cls.cn', 'type': 1, 'data': '47.110.216.157'}]})
    monkeypatch.setattr(web.httpx, 'get', resolve)
    assert web.public_url('https://www.cls.cn/detail/2560360', resolve=True) == 'https://www.cls.cn/detail/2560360'
    assert [item[0] for item in lookups] == list(web.PUBLIC_DNS)
    assert all(item[1] == {'name': 'www.cls.cn', 'type': 'A'} for item in lookups)


def test_fake_ip_confirmation_is_cached_and_rejects_private_public_dns_answers(monkeypatch):
    calls = []
    def resolve(endpoint, **kwargs):
        calls.append(kwargs['params']['name'])
        return httpx.Response(200, request=httpx.Request('GET', endpoint), json={
            'Status': 0, 'Answer': [{'type': 1, 'data': '93.184.216.34'}]})
    monkeypatch.setattr(web.httpx, 'get', resolve)
    assert web._public_proxy_addresses('news.example', 10) == ('93.184.216.34',)
    assert web._public_proxy_addresses('news.example', 10) == ('93.184.216.34',)
    assert calls == ['news.example']
    web._public_proxy_addresses('news.example', 11)
    assert len(calls) == 2
    web._public_proxy_addresses.cache_clear()
    monkeypatch.setattr(web.httpx, 'get', lambda endpoint, **kw: httpx.Response(200, request=httpx.Request('GET', endpoint), json={
        'Status': 0, 'Answer': [{'type': 1, 'data': '10.1.2.3'}]}))
    with pytest.raises(ValueError, match='内网'):
        web._public_proxy_addresses('news.example', 12)


def test_fake_ip_is_not_a_blanket_exception_for_private_dns(monkeypatch):
    monkeypatch.setattr(web.socket, 'getaddrinfo', lambda host, port, **kw: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('198.18.35.250', port)),
        (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('192.168.1.1', port))])
    monkeypatch.setattr(web.httpx, 'get', lambda *a, **kw: pytest.fail('真实内网地址不能通过其他 DNS 结果放行'))
    with pytest.raises(ValueError, match='内网'):
        web.public_url('https://news.example/story', resolve=True)


def test_fake_ip_dns_verification_failure_has_accurate_error(monkeypatch):
    monkeypatch.setattr(web.socket, 'getaddrinfo', lambda host, port, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('198.18.35.250', port))])
    monkeypatch.setattr(web.httpx, 'get', lambda *a, **kw: (_ for _ in ()).throw(httpx.ConnectTimeout('unavailable')))
    with pytest.raises(ValueError, match='Fake-IP') as result:
        web.public_url('https://news.example/story', resolve=True)
    assert '域名不能指向本机' not in str(result.value)


@pytest.mark.parametrize('content_type', [None, 'text/plain', 'text/html'])
def test_http_reader_accepts_proxy_mapping_and_uses_article_headline(tmp_path, monkeypatch, content_type):
    monkeypatch.setattr(web.socket, 'getaddrinfo', lambda host, port, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('198.18.35.250', port))])
    monkeypatch.setattr(web.httpx, 'get', lambda endpoint, **kw: httpx.Response(200, request=httpx.Request('GET', endpoint), json={
        'Status': 0, 'Answer': [{'type': 1, 'data': '47.110.216.157'}]}))
    html = '<!DOCTYPE html><html><meta charset="utf-8"><title>站点默认标题</title><h1><div title="站点 logo"></div></h1><div class="article-title">真实新闻标题</div><div class="detail-content"><p>' + BODY + '</p></div></html>'
    headers = {'content-type': content_type} if content_type else {}
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, headers=headers, content=html.encode('utf-8')))) as client:
        monkeypatch.setattr(web.httpx, 'stream', client.stream)
        registry = ToolRegistry(Store(tmp_path/'agent.sqlite3'))
        try:
            monkeypatch.setattr(registry.browser, 'collect_web', lambda *a: pytest.fail('无需登录的原文应直接读取'))
            result = registry.call('fetch_post', {'url': 'https://www.cls.cn/detail/2560360'}, 'alice')
            assert result['status'] == 'completed' and result['method'] == 'web_http'
            assert result['items'][0]['title'] == '真实新闻标题'
            assert '无需登录' in result['items'][0]['content']
        finally:
            registry.browser.close()


def test_missing_content_type_does_not_turn_plain_text_into_html(monkeypatch, public_dns):
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=b'only a short summary, not an HTML document'))) as client:
        monkeypatch.setattr(web.httpx, 'stream', client.stream)
        with pytest.raises(ValueError, match='HTML'):
            web.read_http_article('https://news.example/story')


def test_public_article_http_redirect_extraction_storage_and_retrieval(tmp_path, monkeypatch, public_dns):
    requests = []
    def handle(request):
        requests.append(str(request.url))
        if request.url.path == '/redirect':
            return httpx.Response(302, headers={'location': 'https://publisher.example/story?lang=zh'})
        return httpx.Response(200, headers={'content-type': 'text/html; charset=utf-8'}, text=ARTICLE)
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        monkeypatch.setattr(web.httpx, 'stream', client.stream)
        registry = ToolRegistry(Store(tmp_path/'agent.sqlite3'))
        try:
            monkeypatch.setattr(registry.browser, 'collect_web', lambda *a: pytest.fail('公开静态原文不需要浏览器'))
            result = registry.call('fetch_post', {'url': 'https://news.example/redirect'}, 'alice')
            assert result['status'] == 'completed' and result['method'] == 'web_http'
            item = result['items'][0]
            assert item['url'] == 'https://publisher.example/story?lang=zh'
            assert item['fullTextRetrieved'] is True and item['verifiedFullText'] is False
            saved = registry.store.read_artifact(item['artifactId'], 'alice')
            assert '<p>' in saved['content']['rawHtml'] and '无需登录' in saved['content']['content']
            assert registry.store.retrieve_sources('alice', '无需登录')
            assert requests == ['https://news.example/redirect', 'https://publisher.example/story?lang=zh']
        finally:
            registry.browser.close()


def test_http_redirect_cannot_reach_private_address(monkeypatch, public_dns):
    requests = []
    def handle(request):
        requests.append(str(request.url))
        return httpx.Response(302, headers={'location': 'http://127.0.0.1/admin'})
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        monkeypatch.setattr(web.httpx, 'stream', client.stream)
        with pytest.raises(ValueError, match='内网'):
            web.read_http_article('https://news.example/redirect')
    assert requests == ['https://news.example/redirect']


def test_news_aggregator_and_short_pages_are_not_treated_as_original_articles():
    with pytest.raises(ValueError, match='实际来源'):
        web.extract_article(ARTICLE, 'https://news.google.com/rss/articles/encoded')
    with pytest.raises(ValueError, match='过短'):
        web.extract_article('<article>只有一小段搜索摘要</article>', 'https://news.example/story')
    with pytest.raises(ValueError, match='登录'):
        web.extract_article('<title>登录后阅读</title><article>登录后阅读</article>', 'https://news.example/story')
    # An optional account/login control does not block an accessible article.
    accessible = web.extract_article('<header>扫码登录</header>' + ARTICLE, 'https://news.example/story')
    assert accessible['fullTextRetrieved'] is True
    custom = ARTICLE.replace('<article>', '<div class="custom-publisher-body">').replace('</article>', '</div>')
    assert '无需登录' in web.extract_article(custom, 'https://news.example/story')['content']


def test_http_failure_automatically_routes_to_gui_and_records_fallback(tmp_path, monkeypatch):
    store = Store(tmp_path/'agent.sqlite3')
    task = store.create_task({'id': 'alice'}, '读取原文')
    registry = ToolRegistry(store)
    calls = []
    monkeypatch.setattr(web, 'read_http_article', lambda *a: (_ for _ in ()).throw(ValueError('动态页面')))
    def collect(url, account, config, session, vision):
        calls.append((url, account, session, vision))
        return {'status': 'completed', 'method': 'gui_web_dom', 'items': [{'title': '浏览器读取的原文', 'url': url, 'content': BODY, 'rawHtml': '<article>原文</article>', 'complete': True, 'fullTextRetrieved': True}]}
    monkeypatch.setattr(registry.browser, 'collect_web', collect)
    try:
        result = registry.call('fetch_post', {'url': 'https://news.example/story'}, 'alice', CONFIG, task['id'])
        assert result['method'] == 'gui_web_dom' and result['status'] == 'completed'
        assert calls == [('https://news.example/story', 'alice', None, False)]
        assert result['fallbacks'] == ['web_http:ValueError']
        assert any(event['kind'] == 'tool_fallback' for event in store.events(task['id']))
        direct = registry.call('fetch_post', {'url': 'https://news.example/story', 'strategy': 'vision'}, 'alice', CONFIG)
        assert calls[-1][-1] is True and direct['status'] == 'completed'
    finally:
        registry.browser.close()


def test_gui_reads_dynamic_body_and_follows_observed_publisher_link(tmp_path, monkeypatch, public_dns):
    import backend.agent.browser as module
    monkeypatch.setattr(module, 'ROOT_DIR', tmp_path)
    actions, urls = [], []
    class FixtureBrowser(BrowserAgent):
        def _launch_context(self, directory):
            context = self.playwright.chromium.launch_persistent_context(str(directory), headless=True)
            def serve(route):
                url = route.request.url; urls.append(url)
                if 'news.google.com' in url:
                    html = '<h1>新闻聚合页</h1><a href="https://publisher.example/story">阅读公开新闻原文</a>'
                else:
                    html = '<h1>公开新闻</h1><article id="body">折叠的正文<button onclick="expandArticle()">展开全文</button></article><script>function expandArticle(){document.querySelector("#body").innerText=' + json.dumps(BODY) + ';}</script>'
                route.fulfill(status=200, content_type='text/html; charset=utf-8', body=html)
            context.route('**/*', serve)
            return context
    def model(config, system, messages, **kw):
        observation = json.loads(messages[0]['content'][0]['text'])
        assert messages[0]['content'][1]['type'] == 'image'
        action = {'action': 'open', 'url': observation['links'][0]['url']} if 'news.google.com' in observation['url'] else {'action': 'expand', 'index': 0}
        actions.append(action['action'])
        return reply(action)
    browser = FixtureBrowser(Store(tmp_path/'agent.sqlite3'), model=model)
    try:
        result = browser.collect_web('https://news.google.com/rss/articles/encoded', 'alice', CONFIG, vision=True)
        assert result['status'] == 'completed', result
        assert actions == ['open', 'expand']
        assert result['items'][0]['url'] == 'https://publisher.example/story'
        assert '无需登录' in result['items'][0]['content']
        assert urls == ['https://news.google.com/rss/articles/encoded', 'https://publisher.example/story']
        assert result['method'] == 'gui_web_vision'
    finally:
        browser.close()


def test_browser_unavailable_is_resumable_and_account_scoped(tmp_path, monkeypatch, public_dns):
    import backend.agent.browser as module
    monkeypatch.setattr(module, 'ROOT_DIR', tmp_path)
    enabled = []
    class FixtureBrowser(BrowserAgent):
        def _launch_context(self, directory):
            if not enabled:
                raise BrowserConnectionUnavailable('请在默认浏览器启用远程调试')
            context = self.playwright.chromium.launch_persistent_context(str(directory), headless=True)
            context.route('**/*', lambda route: route.fulfill(status=200, content_type='text/html; charset=utf-8', body=ARTICLE))
            return context
    store = Store(tmp_path/'agent.sqlite3')
    browser = FixtureBrowser(store, model=lambda *a, **kw: pytest.fail('正文已存在，不需要模型操作'))
    try:
        first = browser.collect_web('https://news.example/story', 'alice', CONFIG)
        assert first['status'] == 'needs_human' and first['sessionId']
        with pytest.raises(ValueError, match='当前网页'):
            browser.collect_web('https://news.example/story', 'bob', CONFIG, first['sessionId'])
        enabled.append(True)
        resumed = browser.collect_web('https://news.example/story', 'alice', CONFIG, first['sessionId'])
        assert resumed['status'] == 'completed' and resumed['sessionId'] == first['sessionId']
        assert CONFIG['apiKey'] not in dumps(store.get_job(first['sessionId']))
    finally:
        browser.close()


def test_agent_search_read_and_switch_source_after_failed_read(tmp_path, monkeypatch):
    store = Store(tmp_path/'agent.sqlite3')
    registry = ToolRegistry(store)
    attempts, queries = [], []
    def http_read(url):
        attempts.append(url)
        if 'first' in url: raise ValueError('当前来源不可读')
        return {'title': '可读取的另一来源', 'content': BODY, 'rawHtml': '<article>原文</article>', 'url': url, 'complete': True, 'fullTextRetrieved': True}
    monkeypatch.setattr(web, 'read_http_article', http_read)
    monkeypatch.setattr(registry.browser, 'collect_web', lambda *a: {'status': 'failed', 'method': 'gui_web_dom', 'items': [], 'message': '当前来源未取得原文'})
    original = registry.call
    def tools(name, args, *rest):
        if name == 'search_trends':
            queries.append(args['query'])
            return {'status': 'completed', 'items': [{'id': 'summary1', 'url': 'https://news.example/first'}, {'id': 'summary2', 'url': 'https://news.example/second'}]}
        return original(name, args, *rest)
    registry.call = tools
    def call(id, name, args):
        return {'role': 'assistant', 'content': '', 'tool_calls': [{'id': id, 'type': 'function', 'function': {'name': name, 'arguments': dumps(args)}}]}
    def model(config, system, messages, tools=None):
        observations = [json.loads(item['content']) for item in messages if item['role'] == 'tool']
        if not observations: return call('search', 'search_trends', {'query': '近期新闻原文'})
        if len(observations) == 1: return call('first', 'fetch_post', {'url': observations[0]['items'][0]['url']})
        if len(observations) == 2:
            assert observations[-1]['status'] == 'failed'
            return call('second', 'fetch_post', {'url': observations[0]['items'][1]['url']})
        assert '无需登录' in observations[-1]['items'][0]['content']
        return reply({'kind': 'answer', 'content': '已读取另一公开来源的新闻正文。'})
    runtime = AgentRuntime(store, model=model, tools=registry)
    try:
        task = store.create_task({'id': 'alice'}, '阅读新闻原文')
        result = runtime.stage({'taskId': task['id'], 'stage': 'respond', 'config': CONFIG})
        assert result['text'] == '已读取另一公开来源的新闻正文。'
        assert len(queries) == 1 and attempts == ['https://news.example/first', 'https://news.example/second']
        events = [item for item in store.events(task['id']) if item['kind'] == 'tool' and item['name'] == 'fetch_post']
        assert [item['status'] for item in events] == ['failed', 'completed']
        assert store.get_task(task['id'])['sources'][-1]['fullTextRetrieved'] is True
    finally:
        runtime.executor.shutdown(); registry.browser.close()


def test_native_web_tool_resumes_browser_without_repeating_http(tmp_path, monkeypatch):
    store = Store(tmp_path/'agent.sqlite3')
    registry = ToolRegistry(store)
    http_calls, browser_calls = [], []
    def http_read(url):
        http_calls.append(url)
        raise ValueError('需要浏览器渲染')
    monkeypatch.setattr(web, 'read_http_article', http_read)
    def collect(url, account, config, session, vision):
        browser_calls.append(session)
        if not session:
            return {'status': 'needs_human', 'sessionId': 'web-session', 'method': 'gui_web_dom', 'items': [], 'message': '请允许连接浏览器'}
        return {'status': 'completed', 'method': 'gui_web_dom', 'items': [{'url': url, 'title': '公开新闻', 'content': BODY, 'fullTextRetrieved': True}]}
    monkeypatch.setattr(registry.browser, 'collect_web', collect)
    def model(config, system, messages, tools=None):
        if len(messages) == 1:
            return {'role': 'assistant', 'content': '', 'tool_calls': [{'id': 'web-read', 'type': 'function', 'function': {'name': 'fetch_post', 'arguments': dumps({'url': 'https://news.example/story'})}}]}
        assert json.loads(messages[-1]['content'])['items'][0]['fullTextRetrieved'] is True
        return reply({'kind': 'answer', 'content': '已从浏览器读取公开新闻。'})
    runtime = AgentRuntime(store, model=model, tools=registry)
    try:
        task = store.create_task({'id': 'alice'}, '读取原文')
        args = {'taskId': task['id'], 'stage': 'respond', 'config': CONFIG}
        assert runtime.stage(args)['status'] == 'needs_human'
        result = runtime.stage({**args, 'resume': True})
        assert result['kind'] == 'answer'
        assert len(http_calls) == 1 and browser_calls == [None, 'web-session']
        assert len([event for event in store.events(task['id']) if event['kind'] == 'tool' and event['name'] == 'fetch_post']) == 1
    finally:
        runtime.executor.shutdown(); registry.browser.close()


def test_execution_summary_distinguishes_failed_read_and_gui_success(tmp_path, monkeypatch):
    import threading
    import backend.app as app
    import backend.services.profile_store as profiles
    from backend.agent.workspace import Workspace
    from playwright.sync_api import expect, sync_playwright
    from tests.test_workspace import PROFILE

    runtime = AgentRuntime(Store(tmp_path/'agent.sqlite3'), model=lambda *a, **kw: reply(PROFILE))
    monkeypatch.setattr(app, '_agent_runtime', runtime)
    monkeypatch.setattr(profiles, 'STORAGE_DIR', tmp_path/'reports')
    workspace = Workspace(runtime)
    project = workspace.create_project({'name': '新闻账号', 'posts': '真实账号样本。'})
    project = workspace.analyze_project({'projectId': project['id'], 'config': CONFIG})['project']
    conversation = workspace.data.create_conversation(project['id'])
    task = workspace.submit_turn({'conversationId': conversation['id'], 'text': '读取公开新闻原文', 'requestId': 'summary'})
    runtime.store.event(task['id'], 'tool', name='fetch_post', status='error', message='当前来源未取得原文')
    runtime.store.event(task['id'], 'tool_fallback', name='fetch_post', method='gui_web_dom')
    runtime.store.event(task['id'], 'tool', name='fetch_post', status='completed', method='gui_web_dom')
    artifact = runtime.store.artifact(task['accountId'], task['id'], 'answer', '已从另一公开来源读取正文。')
    workspace.data.finish_turn(conversation['id'], task, artifact['content'], artifact['id'])
    server = app.ReuseAddrHTTPServer(('::1', 0), app.ApiHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://localhost:{server.server_port}'
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width': 1100, 'height': 850})
            page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base) else route.abort())
            page.goto(base)
            page.locator('.project-heading').click()
            page.locator('.execution summary').click()
            expect(page.locator('.execution-body')).to_contain_text('读取参考原文 · 未成功')
            expect(page.locator('.execution-body')).to_contain_text('已切换 GUI 浏览器')
            expect(page.locator('.execution-body')).to_contain_text('读取参考原文（GUI） · 完成')
            expect(page.locator('.activity-error span').first).to_have_text('!')
            assert '已记录结果' not in page.locator('.execution-body').inner_text()
            page.set_viewport_size({'width': 390, 'height': 844})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.screenshot(path='/tmp/xtransfer-agentic-search-summary.png', full_page=True)
            browser.close()
    finally:
        server.shutdown(); server.server_close()
        runtime.executor.shutdown(); runtime.tools.browser.close()
