"""Rate limits back off inside the durable loop; no provider secrets persist."""
from datetime import datetime, timedelta, timezone
from email.message import Message
from email.utils import format_datetime
import io
import json
import time
import urllib.error

import pytest

from backend.agent import model as model_module
from backend.agent.model_errors import ModelRateLimitError, ModelServiceError, rate_limit_error
from backend.agent.runtime import AgentRuntime
from backend.agent.store import Store, dumps
from backend.agent.tools import ToolRegistry
from tests.test_workspace import CONFIG, reply


pytestmark = pytest.mark.usefixtures("stub_workspace_route")


def http_error(body=None, headers=None):
    message = Message()
    for key, value in (headers or {}).items(): message[key] = value
    return urllib.error.HTTPError('https://provider.example/v1/chat/completions', 429, 'Too Many Requests', message,
                                  io.BytesIO(json.dumps(body or {}).encode()))


def test_provider_429_keeps_retry_after_and_discards_raw_response(monkeypatch):
    def reject(*a, **kw):
        raise http_error({'error': {'code': 'rate_limit_exceeded', 'message': 'sensitive-provider-key-and-project'}}, {'Retry-After': '2.5'})
    monkeypatch.setattr(model_module.urllib.request, 'urlopen', reject)
    with pytest.raises(ModelRateLimitError) as caught:
        model_module.chat(CONFIG, 'system', [{'role': 'user', 'content': 'hello'}])
    assert caught.value.retry_after == 2.5
    assert caught.value.code == 'model_rate_limited'
    assert 'sensitive-provider' not in str(caught.value)
    assert '额度' not in str(caught.value)


def test_retry_after_supports_http_date_and_gemini_retry_info():
    future = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=20), usegmt=True)
    assert 18 <= rate_limit_error(http_error(headers={'Retry-After': future})).retry_after <= 20
    error = rate_limit_error(http_error({'error': {'status': 'RESOURCE_EXHAUSTED', 'details': [
        {'@type': 'type.googleapis.com/google.rpc.RetryInfo', 'retryDelay': '4.75s'}]}}))
    assert isinstance(error, ModelRateLimitError) and error.retry_after == 4.75
    assert rate_limit_error(http_error(headers={'retry-after-ms': '500'})).retry_after == .5


@pytest.mark.parametrize('header', ['garbage', 'NaN', 'Infinity', '-3'])
def test_invalid_retry_headers_do_not_create_unbounded_waits(header):
    assert rate_limit_error(http_error(headers={'Retry-After': header})).retry_after is None


def test_explicit_non_transient_provider_code_does_not_enter_rate_retry():
    error = rate_limit_error(http_error({'error': {'code': 'insufficient_quota'}}))
    assert isinstance(error, ModelServiceError) and not isinstance(error, ModelRateLimitError)
    assert error.code == 'model_quota_exhausted'


@pytest.fixture
def runtime(tmp_path):
    agent = AgentRuntime(Store(tmp_path/'agent.sqlite3'))
    agent.wait_for_rate_limit = lambda seconds: None
    yield agent
    agent.executor.shutdown(); agent.tools.browser.close()


def test_transient_429_retries_identical_input_without_replaying_completed_tool(runtime, monkeypatch):
    tools, requests, waits = [], [], []
    def execute(name, args, *rest):
        tools.append(name)
        return {'status': 'completed', 'method': 'web_http', 'items': [{'artifactId': 'read-source', 'title': '已读原文', 'url': 'https://www.cls.cn/detail/2560360', 'content': '已取得的公开新闻正文。'}]}
    monkeypatch.setattr(runtime.tools, 'call', execute)
    runtime.wait_for_rate_limit = waits.append
    def model(config, system, messages, tools=None):
        requests.append((system, messages, tools))
        if len(requests) == 1:
            return {'role': 'assistant', 'content': '', 'tool_calls': [{'id': 'read1', 'type': 'function', 'function': {'name': 'fetch_post', 'arguments': dumps({'url': 'https://www.cls.cn/detail/2560360'})}}]}
        if len(requests) == 2: raise ModelRateLimitError(2)
        assert requests[-1] == requests[-2]
        return reply({'kind': 'answer', 'content': '已基于读取的原文完成分析。'})
    runtime.model = model
    task = runtime.store.create_task({'id': 'alice'}, '读取并分析新闻')
    result = runtime.stage({'taskId': task['id'], 'stage': 'respond', 'config': CONFIG})
    execution = runtime.store.get_execution(result['executionId'], task['id'])
    assert tools == ['fetch_post'] and len(waits) == 1
    assert 0 < waits[0] <= 2
    assert [event['retryAfter'] for event in runtime.store.events(task['id']) if event['kind'] == 'model_rate_limited'] == [2]
    assert execution['modelAttempts'] == 3 and execution['toolExecutions'] == 1
    assert execution['rateLimitRetries'] == 1 and 'retryAt' not in execution
    assert result['text'] == '已基于读取的原文完成分析。'


def test_continuous_limits_are_bounded_and_resume_keeps_budget(runtime):
    requests, waits = [], []
    def reject(*a, **kw): requests.append(1); raise ModelRateLimitError()
    runtime.model = reject; runtime.wait_for_rate_limit = waits.append
    task = runtime.store.create_task({'id': 'alice'}, '普通问题')
    with pytest.raises(ModelRateLimitError):
        runtime.stage({'taskId': task['id'], 'stage': 'respond', 'config': CONFIG})
    saved = runtime.store.get_execution(runtime.store.get_task(task['id'])['executionId'], task['id'])
    assert len(requests) == 3 and len(waits) == 2
    delays = [event['retryAfter'] for event in runtime.store.events(task['id']) if event['kind'] == 'model_rate_limited' and event['automatic']]
    assert 1 <= delays[0] <= 1.25 and 2 <= delays[1] <= 2.25
    # Persisting the checkpoint takes some of the scheduled cooldown; the wait
    # callback receives its remaining duration rather than the original delay.
    assert all(0 < remaining <= planned for remaining, planned in zip(waits, delays))
    assert saved['modelAttempts'] == 3 and saved['rateLimitRetries'] == 2
    runtime.model = lambda *a, **kw: reply({'kind': 'answer', 'content': '稍后恢复成功。'})
    result = runtime.stage({'taskId': task['id'], 'stage': 'respond', 'resume': True, 'config': CONFIG})
    assert runtime.store.get_execution(result['executionId'], task['id'])['modelAttempts'] == 4


def test_long_retry_after_pauses_without_sending_early_request(runtime):
    requests = []
    def reject(*a, **kw): requests.append(1); raise ModelRateLimitError(120)
    runtime.model = reject
    task = runtime.store.create_task({'id': 'alice'}, '普通问题')
    args = {'taskId': task['id'], 'stage': 'respond', 'config': CONFIG}
    with pytest.raises(ModelRateLimitError): runtime.stage(args)
    with pytest.raises(ModelRateLimitError): runtime.stage({**args, 'resume': True})
    saved = runtime.store.get_execution(runtime.store.get_task(task['id'])['executionId'], task['id'])
    assert len(requests) == 1 and saved['modelAttempts'] == 1
    assert saved['retryAt'] > time.time() + 100


def test_cooldown_and_native_tool_schema_survive_interruption(runtime):
    class Crash(BaseException): pass
    seen = []
    def reject(config, system, messages, tools=None):
        seen.append((system, messages, tools)); raise ModelRateLimitError(2)
    runtime.model = reject
    runtime.wait_for_rate_limit = lambda seconds: (_ for _ in ()).throw(Crash())
    task = runtime.store.create_task({'id': 'alice'}, '普通问题')
    with pytest.raises(Crash): runtime.stage({'taskId': task['id'], 'stage': 'respond', 'config': CONFIG})
    saved = runtime.store.get_execution(runtime.store.get_task(task['id'])['executionId'], task['id'])
    assert saved['retryAt'] > time.time() and saved['rateLimitRetries'] == 1
    runtime.wait_for_rate_limit = lambda seconds: None
    def resumed(config, system, messages, tools=None):
        assert (system, messages, tools) == seen[0]
        return reply({'kind': 'answer', 'content': '恢复成功。'})
    runtime.model = resumed
    result = runtime.stage({'taskId': task['id'], 'stage': 'respond', 'resume': True, 'config': CONFIG})
    assert runtime.store.get_execution(result['executionId'], task['id'])['modelAttempts'] == 2


def test_rate_limit_error_is_clear_when_remaining_budget_is_exhausted(runtime):
    task = runtime.store.create_task({'id': 'alice'}, '普通问题')
    execution = runtime._new_execution(task, 'respond', '', {}, CONFIG)
    execution['modelAttempts'] = 4
    runtime.store.save_execution(task, execution)
    runtime.model = lambda *a, **kw: (_ for _ in ()).throw(ModelRateLimitError(1))
    runtime._work({'id': 'rate-budget', 'taskId': task['id']}, 'stage', {'taskId': task['id'], 'stage': 'respond', 'resume': True, 'config': CONFIG})
    job = runtime.store.get_job('rate-budget')
    assert job['errorCode'] == 'model_rate_limited'
    assert '重新执行当前步骤' in job['error'] and '预算已用完' in job['error']
    assert runtime.store.get_execution(execution['id'], task['id'])['modelAttempts'] == 5


def test_rate_limit_ui_shows_wait_and_preserves_failed_operation(tmp_path, monkeypatch):
    import threading
    import backend.app as app
    import backend.services.profile_store as profiles
    from backend.agent.workspace import Workspace
    from playwright.sync_api import expect, sync_playwright
    from tests.test_workspace import PROFILE

    release = threading.Event()
    requests = []
    def model(config, system, messages, tools=None):
        data = json.loads(messages[0]['content'])
        if data['stage'] == 'style': return reply(PROFILE)
        requests.append(data['currentRequest'])
        if data['currentRequest'] == '持续限流': raise ModelRateLimitError(120)
        if len(requests) == 1: raise ModelRateLimitError(2)
        return reply({'kind': 'answer', 'content': '等待后已恢复正常回复。'})
    runtime = AgentRuntime(Store(tmp_path/'agent.sqlite3'), model=model)
    runtime.wait_for_rate_limit = lambda seconds: release.wait(timeout=12)
    monkeypatch.setattr(app, '_agent_runtime', runtime)
    monkeypatch.setattr(profiles, 'STORAGE_DIR', tmp_path/'reports')
    workspace = Workspace(runtime)
    project = workspace.create_project({'name': '测试账号', 'posts': '真实账号文章。'})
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
            page.locator('#message-input').fill('触发临时限流')
            page.locator('#send-button').click()
            expect(page.locator('.execution > summary')).to_contain_text('等待后自动重试', timeout=10000)
            expect(page.locator('#recovery')).to_be_empty()
            release.set()
            expect(page.locator('.assistant .message-body')).to_contain_text('等待后已恢复正常回复', timeout=10000)
            expect(page.locator('#message-input')).to_be_enabled(timeout=10000)
            expect(page.locator('#notice')).to_be_empty()
            assert len(requests) == 2
            page.locator('#message-input').fill('持续限流')
            page.locator('#send-button').click()
            expect(page.locator('#recovery')).to_contain_text('120 秒', timeout=10000)
            assert len(requests) == 3
            with page.expect_response(lambda response: response.url.endswith('/api/workspace/conversation/send')) as resumed:
                page.get_by_role('button', name='继续本轮回复', exact=True).click()
            resumed_job_id = resumed.value.json()['job']['id']
            page.wait_for_function('''async id => {
                const response = await fetch('/api/agent/jobs/get', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({jobId:id})});
                return (await response.json()).status === 'failed';
            }''', arg=resumed_job_id, timeout=10000)
            expect(page.locator('#recovery')).to_contain_text('限流', timeout=10000)
            assert len(requests) == 3, '冷却时间未结束时不能再次发送模型请求'
            task = workspace.data.snapshot(conversation['id'])['task']
            job = runtime.store.get_job(resumed_job_id)
            assert task['conversationJobId'] == resumed_job_id and job['status'] == 'failed'
            job['error'] = '模型接口返回 HTTP 429，请检查模型、地址、额度及工具/视觉支持'
            runtime.store.save_job(job)
            page.reload()
            expect(page.locator('#recovery')).to_contain_text('模型服务暂时限流')
            assert '工具/视觉支持' not in page.locator('body').inner_text()
            page.screenshot(path='/tmp/xtransfer-rate-limit-recovery.png', full_page=True)
            browser.close()
    finally:
        release.set()
        server.shutdown(); server.server_close()
        runtime.executor.shutdown(); runtime.tools.browser.close()
