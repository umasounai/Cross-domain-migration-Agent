"""Exercise saved search replies in the actual chat, without external APIs."""
import pytest

import threading

from playwright.sync_api import expect, sync_playwright

from backend.agent.runtime import AgentRuntime
from backend.agent.store import Store
from backend.agent.workspace import Workspace
from tests.test_workspace import PROFILE, CONFIG, reply


pytestmark = pytest.mark.usefixtures("stub_workspace_route")


def test_search_reply_markdown_links_copy_reload_and_mobile(tmp_path, monkeypatch):
    import backend.app as app
    import backend.services.profile_store as profiles

    long_url = 'https://news.google.com/rss/articles/' + 'CBMiXkFVX3lxTE1' * 25 + '?oc=5'
    markdown = f'''近期相关案例中筛选了以下选题方向，结合账号定位可以适当调整后创作：

1. **量化金融与投行业务的主要差异与职业路径选择**
   - 来源：CSDN
   - 链接：[核心差异、技能要求与职业选择指南]({long_url})
   - 创作角度：结合账号「专业、理性」定位，从量化工具对投行业务的支持角度切入。

2. **为什么金融领域关注量化分析认证？**
   - 来源：新浪财经
   - 链接：[关于量化金融分析师的专业讨论]
     (https://finance.example.com/quant?from=search&lang=zh)
   - 创作角度：面向希望进入量化领域的读者，梳理能力要求与学习路径。

### 如何选择切入点

优先选择与你的经验相关的方向，**先解释具体问题，再给出可操作建议**。
补充来源：{long_url}
'''
    monkeypatch.setattr(profiles, 'STORAGE_DIR', tmp_path/'reports')
    def model(config, system, messages, tools=None):
        import json
        stage = json.loads(messages[0]['content'])['stage']
        if stage == 'respond' and len(messages) == 1:
            return {"role": "assistant", "content": "", "tool_calls": [{"id": "search", "type": "function",
                    "function": {"name": "search_trends", "arguments": '{"query":"量化金融 近期讨论"}'}}]}
        return reply(PROFILE if stage == 'style' else {'kind': 'answer', 'content': markdown})
    from backend.services import topic_news
    monkeypatch.setattr(topic_news, 'search_topic_news', lambda query, limit: {
        'query': query, 'items': [{'title': '量化金融讨论', 'url': long_url}, {
            'title': '量化技能要求', 'url': 'https://finance.example.com/quant?from=search&lang=zh'}],
    })
    runtime = AgentRuntime(Store(tmp_path/'agent.sqlite3'), model=model)
    monkeypatch.setattr(app, '_agent_runtime', runtime)
    server = app.ReuseAddrHTTPServer(('::1', 0), app.ApiHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        workspace = Workspace(runtime)
        project = workspace.create_project({'name': '金融科普', 'posts': '真实账号样本：以专业、理性的方式解释金融知识。'})
        project = workspace.analyze_project({'projectId': project['id'], 'config': CONFIG})['project']
        conversation = workspace.data.create_conversation(project['id'])
        user_text = '**请搜索相关热点话题**'
        workspace.submit_turn({'conversationId': conversation['id'], 'text': user_text, 'requestId': 'search-format'})
        workspace.run_turn({'conversationId': conversation['id'], 'config': CONFIG})
        base = f'http://localhost:{server.server_port}'
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={'width': 1360, 'height': 1000})
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base) else route.abort())
            page.add_init_script("""Object.defineProperty(navigator, 'clipboard', {value: {
                writeText: async text => { window.copiedText = text; }
            }});""")
            page.goto(base)
            page.locator('.project-heading').click()
            body = page.locator('.assistant .message-richtext')
            expect(body.locator(':scope > ol > li')).to_have_count(2)
            expect(body.locator('strong').first).to_have_text('量化金融与投行业务的主要差异与职业路径选择')
            expect(body.get_by_role('link', name='核心差异、技能要求与职业选择指南')).to_have_attribute('href', long_url)
            expect(body.get_by_role('link', name='关于量化金融分析师的专业讨论')).to_have_attribute('href', 'https://finance.example.com/quant?from=search&lang=zh')
            expect(body.get_by_role('link', name='查看来源 · news.google.com')).to_have_count(1)
            assert 'https://news.google.com/rss/articles/' not in body.inner_text()
            expect(page.locator('.user .message-body')).to_have_text(user_text)
            expect(page.locator('.user strong')).to_have_count(0)
            page.get_by_role('button', name='复制', exact=True).click()
            expect(page.locator('#notice')).to_have_text('已复制')
            assert page.evaluate('window.copiedText') == markdown
            page.screenshot(path='/tmp/xtransfer-search-format-desktop.png', full_page=True)
            page.reload()
            expect(page.locator('.message-richtext > ol > li')).to_have_count(2)
            page.set_viewport_size({'width': 390, 'height': 1000})
            expect(body.get_by_role('link', name='核心差异、技能要求与职业选择指南')).to_be_visible()
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            assert body.evaluate('(node) => node.scrollWidth <= node.clientWidth')
            page.screenshot(path='/tmp/xtransfer-search-format-mobile.png', full_page=True)

            # DOM rendering must not execute HTML, load remote images, or turn
            # arbitrary protocols/encoded script schemes into clickable links.
            probe = '''**安全加粗**\n\n<script>window.markdownExecuted=true</script>
<img src="https://external.example/pixel" onerror="window.markdownExecuted=true">

[危险链接](javascript:alert%281%29) [编码链接](java&#x73;cript:alert%281%29)
[数据链接](data:text/html,test) [文件链接](file:///etc/passwd)
![图片](https://external.example/photo.png)

`[保留代码](https://code.example)`

```html
<b>代码中的 HTML 保持原样</b>
```

| 切入点 | 说明 |
| --- | --- |
| 职业路径 | 从技能与工作场景比较 |
'''
            result = page.evaluate('''async probe => {
                const {renderMessageContent} = await import('/src/ui/MessageRenderer.js');
                const node = renderMessageContent(probe);
                document.querySelector('#messages').append(node);
                return {
                    scripts: node.querySelectorAll('script, img, iframe, svg').length,
                    links: [...node.querySelectorAll('a')].map(a => a.href),
                    code: node.querySelector('pre code')?.textContent,
                    tables: node.querySelectorAll('table').length,
                    unsafe: window.markdownExecuted,
                    html: node.innerHTML
                };
            }''', probe)
            assert result['scripts'] == 0
            assert result['links'] == ['https://external.example/photo.png']
            assert result['unsafe'] is None
            assert result['code'] == '<b>代码中的 HTML 保持原样</b>'
            assert result['tables'] == 1
            assert not errors, errors
            browser.close()
    finally:
        server.shutdown(); server.server_close()
        runtime.executor.shutdown(); runtime.tools.browser.close()
