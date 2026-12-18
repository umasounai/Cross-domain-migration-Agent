"""Bad provider envelopes recover within the same durable, bounded execution."""
import json
import time

import pytest

from backend.agent.runtime import AgentRuntime, StageOutputError
from backend.agent.store import Store, dumps
from backend.agent.workspace import Workspace
from backend.services.profile_store import parse_llm_json
from tests.test_workspace import PROFILE, CONFIG, reply


pytestmark = pytest.mark.usefixtures("stub_workspace_route")


@pytest.fixture
def runtime(tmp_path):
    agent = AgentRuntime(Store(tmp_path/'agent.sqlite3'))
    yield agent
    agent.executor.shutdown(); agent.tools.browser.close()


def test_json_envelope_preserves_embedded_code_and_accepts_outer_fences():
    data = {'kind': 'answer', 'content': '代码示例：\n```json\n{"nested":"sample"}\n```\n完整内容'}
    text = dumps(data)
    assert parse_llm_json(text) == data
    assert parse_llm_json('\ufeff' + text) == data
    assert parse_llm_json('以下是回复：\n```JSON\r\n' + text + '\r\n```') == data
    with pytest.raises(ValueError):
        parse_llm_json('```json\n{"kind":"answer"}\n```\n```json\n{"kind":"draft"}\n```')
    with pytest.raises(ValueError):
        parse_llm_json('{"content": "unfinished\n```json\n{"kind":"answer","content":"nested example"}\n```')


def test_only_redundant_trailing_closers_are_repaired_locally():
    assert parse_llm_json('{"critiques":[]}}') == {'critiques': []}
    assert parse_llm_json('["完整值"]]]') == ['完整值']
    for invalid in ('{"critiques":[]', '{"critiques":[]} {"other":1}',
                    '{"critiques":[]}忽略错误', '{"critiques":[]}]',
                    '{"content":"没有结束的正文}', '{"critiques":[]}}}}}}'):
        with pytest.raises(ValueError):
            parse_llm_json(invalid)


def test_saved_review_recovers_without_requests_even_after_budget_and_rate_failure(runtime):
    workspace = Workspace(runtime)
    runtime.model = lambda *a, **kw: reply({'kind': 'draft', 'content': '已经保存的完整稿件。'})
    project = workspace.create_project({'name': '账号', 'posts': '真实历史文章。'})
    project.update(status='ready', profile={**PROFILE, 'accountId': project['accountId']})
    workspace.data.save_project(project)
    conversation = workspace.data.create_conversation(project['id'])
    task = workspace.submit_turn({'conversationId': conversation['id'], 'text': '写稿', 'requestId': 'saved-review'})
    result = runtime.stage({'taskId': task['id'], 'stage': 'respond', 'instruction': '写稿', 'config': CONFIG, 'requestId': 'saved-review:respond'})
    task = runtime.store.get_task(task['id'])
    task['chatTurn'].update(phase='review', reply=result)
    execution = runtime._new_execution(task, 'critique', '', {'requestId': 'saved-review:review'}, CONFIG)
    execution.update(status='failed', phase='model_inflight', modelAttempts=5, repairingOutput=True,
                     lastResponse=reply('{"critiques":[]}}'), retryAt=time.time()+120, rateLimitRetries=1)
    task.update(status='failed', pendingStage='critique')
    runtime.store.save_execution(task, execution)
    assert runtime.store.execution_summary(task)['hasSavedOutput']
    runtime.model = lambda *a, **kw: pytest.fail('已保存的有效审核不应再次请求模型')
    runtime.wait_for_rate_limit = lambda *a: pytest.fail('本地恢复无需模型冷却')
    args = {'conversationId': conversation['id'], 'config': CONFIG}
    finished = workspace.run_turn(args)
    assert finished['message']['content'] == '已经保存的完整稿件。'
    assert workspace.run_turn(args) == finished
    saved = runtime.store.get_execution(execution['id'], task['id'])
    assert saved['status'] == 'completed' and saved['phase'] == 'final'
    assert saved['modelAttempts'] == 5 and 'retryAt' not in saved
    assert len(runtime.store.get_task(task['id'])['versions']) == 1
    assert len(workspace.data.messages(conversation['id'])) == 2
    assert any(e['kind'] == 'saved_output_recovered' for e in runtime.store.events(task['id']))


@pytest.mark.parametrize('invalid', [
    '无法直接读取新闻原文，可以根据标题和摘要进一步分析。',
    '{"content":"缺少回复类型"}',
    '{"kind":"answer|draft","content":"误用了提示中的占位符"}',
    '{"kind":"answer","content":{"text":"错误的正文类型"}}',
    '{"kind":"answer","content":""}',
    '{"kind":"draft","content":"未闭合正文',
    '[{"kind":"answer","content":"错误的顶层数组"}]',
])
def test_invalid_envelope_is_corrected_without_manual_resume(runtime, invalid):
    calls = []
    content = '无法直接读取新闻原文，可以根据标题和摘要进一步分析。'
    def model(config, system, messages, tools=None):
        calls.append(messages)
        if len(calls) == 1:
            return reply(invalid)
        assert tools is None
        assert messages[-2]['content'] == invalid
        assert 'kind' in messages[-1]['content']
        return reply({'kind': 'answer', 'content': content})
    runtime.model = model
    task = runtime.store.create_task({'id': 'alice'}, '分析近期选题')
    args = {'taskId': task['id'], 'stage': 'respond', 'config': CONFIG, 'requestId': 'format-once'}
    result = runtime.stage(args)
    assert result['kind'] == 'answer' and result['text'] == content
    execution = runtime.store.get_execution(result['executionId'], task['id'])
    assert execution['modelAttempts'] == 2 and execution['outputRepairAttempts'] == 1
    assert execution['toolExecutions'] == 0 and execution['status'] == 'completed'
    assert not any(event['kind'] == 'stage_failed' for event in runtime.store.events(task['id']))
    assert runtime.stage(args) == result
    assert len(calls) == 2


def test_format_correction_keeps_draft_classification_and_review(runtime):
    stages = []
    def model(config, system, messages, tools=None):
        stage = json.loads(messages[0]['content'])['stage']; stages.append(stage)
        if stage == 'style': return reply(PROFILE)
        if stage == 'critique': return reply({'critiques': []})
        if messages[-1]['role'] == 'user' and len(messages) > 1:
            return reply({'kind': 'draft', 'content': '真实完整的稿件正文。'})
        return reply('真实完整的稿件正文。')
    runtime.model = model; runtime.tools.model = model
    workspace = Workspace(runtime)
    project = workspace.create_project({'name': '账号', 'posts': '真实历史文章样本。'})
    project = workspace.analyze_project({'projectId': project['id'], 'config': CONFIG})['project']
    conversation = workspace.data.create_conversation(project['id'])
    workspace.submit_turn({'conversationId': conversation['id'], 'text': '请写一篇稿件', 'requestId': 'write'})
    result = workspace.run_turn({'conversationId': conversation['id'], 'config': CONFIG})
    snapshot = workspace.data.snapshot(conversation['id'])
    assert stages == ['style', 'respond', 'respond', 'critique']
    assert result['message']['kind'] == 'draft' and result['message']['reportId']
    assert len(snapshot['task']['versions']) == 1
    assert len(snapshot['messages']) == 2


def test_format_repair_reuses_tool_results_without_business_calls(runtime, monkeypatch):
    calls, searches = [], []
    def execute(name, arguments, *rest):
        searches.append(name)
        return {'items': [{'id': 'news1', 'title': '真实搜索摘要', 'url': 'https://example.com', 'snippet': '有出处的摘要'}]}
    monkeypatch.setattr(runtime.tools, 'call', execute)
    def model(config, system, messages, tools=None):
        calls.append(messages)
        if len(calls) == 1:
            return {'role': 'assistant', 'content': '', 'tool_calls': [{'id': 'search', 'type': 'function', 'function': {'name': 'search_trends', 'arguments': dumps({'query': '近期案例'})}}]}
        if len(calls) == 2:
            assert messages[-1]['role'] == 'tool'
            return reply('检索到了相关案例，但暂时无法读取全文。')
        assert tools is None
        assert len([m for m in messages if m['role'] == 'tool']) == 1
        return reply({'kind': 'answer', 'content': '检索到了相关案例，但暂时无法读取全文。'})
    runtime.model = model
    task = runtime.store.create_task({'id': 'alice'}, '近期案例')
    result = runtime.stage({'taskId': task['id'], 'stage': 'respond', 'config': CONFIG})
    execution = runtime.store.get_execution(result['executionId'], task['id'])
    assert searches == ['search_trends']
    assert execution['modelAttempts'] == 3 and execution['toolExecutions'] == 1


def test_repeated_format_failures_are_bounded_and_job_error_is_readable(runtime):
    calls = []
    runtime.model = lambda *a, **kw: (calls.append(1) or reply('持续返回未包装的正文'))
    task = runtime.store.create_task({'id': 'alice'}, '普通问答')
    runtime._work({'id': 'failed-format-job', 'taskId': task['id'], 'status': 'queued'}, 'stage',
                  {'taskId': task['id'], 'stage': 'respond', 'config': CONFIG})
    job = runtime.store.get_job('failed-format-job')
    execution = runtime.store.get_execution(runtime.store.get_task(task['id'])['executionId'], task['id'])
    assert len(calls) == 3 and execution['outputRepairAttempts'] == 2
    assert execution['phase'] == 'model_ready' and execution['modelAttempts'] == 3
    assert job['status'] == 'failed' and job['errorCode'] == 'invalid_reply_format'
    assert '进度已保存' in job['error'] and 'kind=' not in job['error']
    assert not runtime.store.get_task(task['id'])['versions']
    runtime.model = lambda *a, **kw: reply({'kind': 'answer', 'content': '现在恢复成功。'})
    result = runtime.stage({'taskId': task['id'], 'stage': 'respond', 'resume': True, 'config': CONFIG})
    assert result['text'] == '现在恢复成功。'
    assert runtime.store.get_execution(result['executionId'], task['id'])['modelAttempts'] == 4


def test_repair_never_resets_or_exceeds_existing_model_budget(runtime):
    task = runtime.store.create_task({'id': 'alice'}, '问答')
    execution = runtime._new_execution(task, 'respond', '', {}, CONFIG)
    execution['modelAttempts'] = 4
    runtime.store.save_execution(task, execution)
    calls = []
    runtime.model = lambda *a, **kw: (calls.append(1) or reply('未包装的正文'))
    with pytest.raises(StageOutputError):
        runtime.stage({'taskId': task['id'], 'stage': 'respond', 'resume': True, 'config': CONFIG})
    saved = runtime.store.get_execution(execution['id'], task['id'])
    assert len(calls) == 1 and saved['modelAttempts'] == 5
    with pytest.raises(ValueError, match='预算已耗尽'):
        runtime.stage({'taskId': task['id'], 'stage': 'respond', 'resume': True, 'config': CONFIG})
    assert len(calls) == 1


def test_interrupt_during_repair_preserves_snapshot_metadata_and_budget(runtime):
    class Crash(BaseException): pass
    requests = []
    def model(config, system, messages, tools=None):
        requests.append((system, messages, tools))
        if len(requests) == 1:
            return {'role': 'assistant', 'content': '未包装正文', 'tool_calls': [], 'provider_parts': [{'text': '未包装正文', 'thoughtSignature': 'native-signature'}]}
        raise Crash()
    runtime.model = model
    task = runtime.store.create_task({'id': 'alice'}, '问答')
    with pytest.raises(Crash):
        runtime.stage({'taskId': task['id'], 'stage': 'respond', 'config': CONFIG})
    execution_id = runtime.store.get_task(task['id'])['executionId']
    saved = runtime.store.get_execution(execution_id, task['id'])
    assert saved['phase'] == 'model_inflight' and saved['outputRepairAttempts'] == 1
    assert saved['messages'][-2]['provider_parts'][0]['thoughtSignature'] == 'native-signature'
    def resumed(config, system, messages, tools=None):
        assert (system, messages, tools) == requests[-1]
        return reply({'kind': 'answer', 'content': '恢复后的完整回答。'})
    runtime.model = resumed
    result = runtime.stage({'taskId': task['id'], 'stage': 'respond', 'resume': True, 'config': CONFIG})
    assert runtime.store.get_execution(result['executionId'], task['id'])['modelAttempts'] == 3
    assert result['text'] == '恢复后的完整回答。'
