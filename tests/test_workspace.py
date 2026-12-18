"""Conditional conversations, versioned reflection, and account isolation."""
import json

import pytest

from backend.agent.runtime import AgentRuntime
from backend.agent.store import Store
from backend.agent.workspace import Workspace, legacy_profile_warning
from backend.agent.reflection import diagnose, verify, update_chat_rules


pytestmark = pytest.mark.usefixtures("stub_workspace_route")


PROFILE = dict(positioning='科普', persona='认真', audience='新手', content='经验', language='简洁', visual='短段落', emotion='平实', structure=['结论', '解释'], interaction='提问', conversion='未知')
CONFIG = dict(provider='custom', modelName='fixture', baseUrl='https://unused.invalid/v1', apiKey='fixture-key')


def reply(value):
    return {'role': 'assistant', 'content': value if isinstance(value, str) else json.dumps(value, ensure_ascii=False), 'tool_calls': []}


@pytest.fixture
def workspace(tmp_path):
    stages = []
    def model(config, system, messages, tools=None):
        data = json.loads(messages[0]['content']); stages.append(data)
        stage = data['stage']
        if stage == 'style': return reply(PROFILE)
        if stage == 'respond': return reply({'kind': 'draft' if '写稿' in data['currentRequest'] else 'answer', 'content': '初稿🙂\n\n明确的正文。' if '写稿' in data['currentRequest'] else '直接回答你的问题。'})
        if stage == 'critique': return reply({'critiques': []})
        if stage == 'polish': return reply('初稿\n\n明确的正文。')
        if stage == 'verify': return reply({'checks': [], 'new_issues': []})
        if stage == 'analyze': return reply(dict(hook='问题', emotion='平实', structure=['结论'], driver='实用', topic='测试'))
        raise AssertionError(stage)
    runtime = AgentRuntime(Store(tmp_path/'agent.sqlite3'), model=model)
    result = Workspace(runtime)
    result.seen = stages
    yield result
    runtime.executor.shutdown(); runtime.tools.browser.close()


def new_project(workspace, name='账号甲'):
    project = workspace.create_project({'name': name, 'platform': 'manual', 'posts': '真实的代表文章，先下结论再说明。'})
    return workspace.analyze_project({'projectId': project['id'], 'config': CONFIG})['project']


def turn(workspace, conversation, text, request='request-1', **options):
    task = workspace.submit_turn({'conversationId': conversation['id'], 'text': text, 'requestId': request, **options})
    return workspace.run_turn({'conversationId': conversation['id'], 'turnId': task['chatTurn']['id'], 'config': CONFIG})


def test_fresh_project_requires_real_samples_and_new_analysis(workspace):
    with pytest.raises(ValueError): workspace.create_project({'name': '空账号', 'platform': 'manual'})
    project = workspace.create_project({'name': '尚未分析', 'platform': 'manual', 'posts': '真实帖子'})
    with pytest.raises(ValueError): workspace.data.create_conversation(project['id'])
    a, b = new_project(workspace), new_project(workspace)
    assert a['accountId'] != b['accountId']
    assert a['profileArtifactId'] != b['profileArtifactId']
    assert [s['stage'] for s in workspace.seen] == ['style', 'style']
    assert workspace.store.read_artifact(a['profileArtifactId'], a['accountId'])['provenance']['inputHash']
    workspace.analyze_project({'projectId': a['id'], 'config': CONFIG})
    assert len(workspace.seen) == 2


def test_failed_project_can_resume_with_manual_samples(workspace):
    project = workspace.create_project({'name': '来源账号', 'platform': 'zhihu', 'source': 'https://www.zhihu.com/people/fixture'})
    call = workspace.runtime.tools.call
    workspace.runtime.tools.call = lambda *args: {'status': 'completed', 'items': []}
    with pytest.raises(ValueError, match='真实样本'): workspace.analyze_project({'projectId': project['id']})
    assert workspace.data.project(project['id'])['status'] == 'failed'
    workspace.runtime.tools.call = call
    result = workspace.analyze_project({'projectId': project['id'], 'posts': '补充真实样本', 'config': CONFIG})
    assert result['project']['status'] == 'ready'


def test_zhihu_project_uses_ranked_article_samples_and_observed_account_name(workspace):
    project = workspace.create_project({'platform': 'zhihu', 'source': 'https://www.zhihu.com/people/alice'})
    assert project['strategy'] == 'gui'
    original = workspace.runtime.tools.call
    articles = [dict(title=f'文章{i}', format='文章', author='阿刁', content=f'真实历史文章正文{i}',
                     views=10000-i, likes=str(100-i), url=f'https://zhuanlan.zhihu.com/p/{i}') for i in range(5)]
    def call(name, arguments, *rest):
        if name == 'list_account_posts':
            assert arguments['limit'] == 10
            return {'status': 'completed', 'author': '阿刁', 'items': articles}
        if name == 'analyze_account_style':
            assert '文章4' in arguments['posts'] and '浏览量：10000' in arguments['posts']
        return original(name, arguments, *rest)
    workspace.runtime.tools.call = call
    ready = workspace.analyze_project({'projectId': project['id'], 'config': CONFIG})['project']
    assert ready['name'] == '阿刁-知乎'
    assert len(ready['profile']['articles']) == 5


def test_ready_zhihu_project_can_recollect_without_losing_previous_profile(workspace):
    project = workspace.create_project({'name': '阿刁', 'platform': 'zhihu', 'source': 'https://www.zhihu.com/people/alice'})
    project.update(status='ready', phase='done', profile=PROFILE, samples=[{'content': '旧回答'}], queue=[])
    workspace.data.save_project(project)
    refreshed = workspace.refresh_project(project['id'])
    assert refreshed['status'] == 'analyzing' and refreshed['phase'] == 'collect'
    assert refreshed['strategy'] == 'gui'
    assert refreshed['samples'] == [] and refreshed['queue'] is None
    assert refreshed['profile'] == PROFILE
    assert refreshed['analysisTaskId'] != project['analysisTaskId']


def test_legacy_zhihu_profile_with_tab_url_is_flagged_for_reanalysis():
    warning = legacy_profile_warning({'platform': 'zhihu', 'source': 'https://www.zhihu.com/people/alice/posts',
                                      'profile': {'articles': [{'format': '回答', 'content': '旧回答'}]}})
    assert '账号标识' in warning
    assert legacy_profile_warning({'platform': 'zhihu', 'source': 'https://www.zhihu.com/people/alice',
                                   'profileArtifactId': 'fresh-analysis', 'profile': {'articles': []}}) is None


def test_project_rename_pin_and_delete_persist_without_reimport(workspace, monkeypatch):
    import backend.services.profile_store as profiles
    monkeypatch.setattr(profiles, 'list_profiles', lambda: [])
    first = new_project(workspace, '账号甲')
    second = new_project(workspace, '账号乙')
    conversation = workspace.data.create_conversation(first['id'])
    task_id = conversation['taskId']
    renamed = workspace.rename_project(first['id'], '我的内容账号')
    assert renamed['customName'] and renamed['name'] == '我的内容账号'
    workspace.import_legacy()
    assert workspace.data.project(first['id'])['name'] == '我的内容账号'
    assert workspace.pin_project(first['id'], True)['pinned'] is True
    assert workspace.data.projects()[0]['id'] == first['id']
    assert workspace.pin_project(first['id'], False)['pinned'] is False
    assert workspace.delete_project(first['id'])['deleted'] is True
    with pytest.raises(ValueError, match='项目不存在'): workspace.data.project(first['id'])
    with pytest.raises(ValueError, match='任务不存在'): workspace.store.get_task(task_id)
    assert first['accountId'] in workspace.data.deleted_accounts()
    assert workspace.data.project(second['id'])['status'] == 'ready'


def test_deleted_imported_project_stays_deleted_after_bootstrap(workspace, monkeypatch):
    import backend.services.profile_store as profiles
    report = {'id': 'legacy-report', 'accountId': 'legacy-account', 'name': '旧账号-知乎', 'platform': 'zhihu',
              'searchName': 'https://www.zhihu.com/people/old', 'profile': PROFILE, 'articles': []}
    monkeypatch.setattr(profiles, 'list_profiles', lambda: [report])
    workspace.import_legacy()
    project = next(p for p in workspace.data.projects() if p['accountId'] == 'legacy-account')
    workspace.delete_project(project['id'])
    workspace.import_legacy()
    assert all(p['accountId'] != 'legacy-account' for p in workspace.data.projects())


def test_answers_skip_reflection_and_conversations_have_isolated_history(workspace):
    project = new_project(workspace)
    a = workspace.data.create_conversation(project['id']); b = workspace.data.create_conversation(project['id'])
    result = turn(workspace, a, '你好', remember=True)
    assert result['message']['kind'] == 'answer' and not result['message']['reportId']
    assert [s['stage'] for s in workspace.seen] == ['style', 'respond']
    turn(workspace, b, '另一个问题')
    assert 'conversationHistory' not in workspace.seen[-1]
    turn(workspace, a, '接着聊', request='next')
    assert workspace.seen[-1]['conversationHistory'][0]['content'] == '你好'
    assert len(workspace.data.messages(a['id'])) == 4
    assert len(workspace.data.messages(b['id'])) == 2
    assert len(workspace.store.memory_index(project['accountId'])) == 1
    other = new_project(workspace, '账号乙')
    assert workspace.store.memory_index(other['accountId']) == []


def test_draft_rule_violation_revised_verified_and_report_bound_to_versions(workspace):
    project = new_project(workspace); conversation = workspace.data.create_conversation(project['id'])
    result = turn(workspace, conversation, '请写稿，不要 Emoji')
    assert [s['stage'] for s in workspace.seen] == ['style', 'respond', 'critique', 'polish', 'verify']
    assert '🙂' not in result['message']['content']
    snapshot = workspace.data.snapshot(conversation['id']); report = snapshot['messages'][-1]['report']
    assert report['phase'] == 'verification' and report['verdict'] == 'passed'
    assert report['issues'][0]['status'] == 'resolved'
    assert report['issues'][0]['verificationMethod'] == 'rule'
    assert report['sourceDraftId'] != report['draftId'] == result['message']['artifactId']
    assert report['changes'][0]['before'] == '初稿🙂'
    parent = workspace.store.read_artifact(report['parentReportId'], project['accountId'])['content']
    assert parent['issues'][0]['status'] == 'open'
    assert workspace.seen[-2]['critiques'][0]['basisLinked']


def test_no_issues_skip_revision_and_done_turn_is_idempotent(workspace):
    project = new_project(workspace); c = workspace.data.create_conversation(project['id'])
    result = turn(workspace, c, '请写稿')
    assert [s['stage'] for s in workspace.seen] == ['style', 'respond', 'critique']
    again = turn(workspace, c, '请写稿')
    assert again == result and len(workspace.data.messages(c['id'])) == 2
    assert len(workspace.seen) == 3


def test_resume_after_stage_commit_does_not_repeat_model_or_duplicate_message(workspace):
    project = new_project(workspace); c = workspace.data.create_conversation(project['id'])
    task = workspace.submit_turn({'conversationId': c['id'], 'text': '你好', 'requestId': 'resume'})
    workspace.runtime.stage({'taskId': task['id'], 'stage': 'respond', 'instruction': '你好', 'requestId': 'resume:respond', 'config': CONFIG})
    # Crash between the committed model loop and the workflow phase transition.
    reopened = AgentRuntime(Store(workspace.store.path), model=lambda *a, **k: pytest.fail('不能重复已提交模型调用'))
    try:
        ws = Workspace(reopened)
        ws.run_turn({'conversationId': c['id'], 'turnId': 'resume', 'config': CONFIG})
        ws.run_turn({'conversationId': c['id'], 'turnId': 'resume', 'config': CONFIG})
        assert len(ws.data.messages(c['id'])) == 2
    finally:
        reopened.executor.shutdown(); reopened.tools.browser.close()


def test_bad_basis_unanchored_quotes_and_model_cannot_forge_program_rules(workspace):
    project = new_project(workspace); c = workspace.data.create_conversation(project['id'])
    task = workspace.store.get_task(c['taskId']); task['currentRequest'] = '写稿'
    parsed = {'critiques': [
        dict(dimension='preference', quote='稿件原文', criterion_ref='memory:invented', explanation='不符偏好'),
        dict(dimension='expression', quote='不存在的内容', criterion_ref='rule:editorial', explanation='空想问题'),
        dict(dimension='constraint', ruleKey='no_emoji', criterion_ref='request', verificationMethod='rule', explanation='伪造检测')
    ]}
    report = diagnose(task, parsed, '稿件原文', workspace.store)
    assert all(i['status'] == 'unverified' for i in report['issues'])
    assert all(i['verificationMethod'] == 'model' and 'ruleKey' not in i for i in report['issues'])


def test_verification_missing_checks_stays_unverified_and_detects_new_regression(workspace):
    project = new_project(workspace); c = workspace.data.create_conversation(project['id'])
    task = workspace.store.get_task(c['taskId']); task.update(currentRequest='写稿', currentArtifactId='v1')
    update_chat_rules(task, '不要 Emoji', 'user-rule')
    report = diagnose(task, {'critiques': [dict(dimension='expression', quote='坏表达', criterion_ref='rule:editorial', explanation='表达重复', action='精简')]}, '坏表达', workspace.store)
    task['currentArtifactId'] = 'v2'
    checked = verify(task, {}, '改好后的表达🙂', report, '坏表达', workspace.store)
    assert checked['issues'][0]['status'] == 'unverified'
    assert checked['issues'][1]['ruleKey'] == 'no_emoji' and checked['issues'][1]['status'] == 'open'
    assert checked['draftId'] == 'v2' and checked['sourceDraftId'] == 'v1'


def test_analysis_tools_reusable_without_task_and_reference_persists_in_loop(workspace):
    p = new_project(workspace)
    result = workspace.runtime.tools.call('decompose_reference', {'text': '一篇真实参考文章'}, p['accountId'], CONFIG)
    assert result['skeleton']['hook'] == '问题'
    artifact = workspace.store.read_artifact(result['artifactId'], p['accountId'])
    assert artifact['taskId'].startswith('analysis_')
    with pytest.raises(ValueError): workspace.store.read_artifact(result['artifactId'], 'other-account')


def test_historical_request_id_cannot_create_duplicate_turn(workspace):
    project = new_project(workspace); c = workspace.data.create_conversation(project['id'])
    turn(workspace, c, '第一条', request='one')
    turn(workspace, c, '第二条', request='two')
    with pytest.raises(ValueError, match='历史轮次'):
        workspace.submit_turn({'conversationId': c['id'], 'text': '第一条', 'requestId': 'one'})
    assert len(workspace.data.messages(c['id'])) == 4


def test_explicit_restart_keeps_prior_checkpoint_and_changes_bound_model(workspace):
    project = new_project(workspace); c = workspace.data.create_conversation(project['id'])
    task = workspace.submit_turn({'conversationId': c['id'], 'text': '普通问题', 'requestId': 'restart-turn'})
    original_model = workspace.runtime.model
    workspace.runtime.model = lambda *a, **k: (_ for _ in ()).throw(ValueError('模拟接口故障'))
    with pytest.raises(ValueError): workspace.run_turn({'conversationId': c['id'], 'config': CONFIG})
    old = workspace.store.get_task(task['id'])['executionId']
    workspace.runtime.model = original_model
    result = workspace.run_turn({'conversationId': c['id'], 'config': {**CONFIG, 'modelName': 'another-model'}, 'restart': True})
    assert result['message']['kind'] == 'answer'
    assert workspace.store.get_execution(old, task['id'])['status'] == 'superseded'
    assert len(workspace.data.messages(c['id'])) == 2


def test_fact_claim_is_not_verified_by_an_invented_source(workspace):
    project = new_project(workspace); c = workspace.data.create_conversation(project['id'])
    task = workspace.store.get_task(c['taskId']); task.update(currentArtifactId='v1', currentRequest='写稿')
    report = diagnose(task, {'issues': [dict(dimension='fact', quote='销量翻倍', criterion_ref='rule:fact_grounding', explanation='缺少来源', action='查证或移除')]}, '销量翻倍', workspace.store)
    task['currentArtifactId'] = 'v2'
    checks = {'checks': [dict(issue_id=report['issues'][0]['id'], status='resolved', evidence='已经查证', evidence_refs=['source:invented'])]}
    result = verify(task, checks, '销量翻倍', report, '销量翻倍', workspace.store)
    assert result['issues'][0]['status'] == 'unverified'
    checks['checks'][0]['method'] = 'removed_claim'
    checks['checks'][0]['evidence'] = '已移除原断言'
    result = verify(task, checks, '暂无销量数据', report, '销量翻倍', workspace.store)
    assert result['issues'][0]['status'] == 'resolved' and result['issues'][0]['verificationMethod'] == 'model'


def test_unanchored_issue_is_visible_but_does_not_trigger_revision(workspace):
    project = new_project(workspace); c = workspace.data.create_conversation(project['id'])
    model = workspace.runtime.model
    def with_bad_quote(config, system, messages, tools=None):
        if json.loads(messages[0]['content'])['stage'] == 'critique':
            return reply({'issues': [dict(dimension='expression', quote='未出现在稿件里的句子', explanation='模型误引', criterion_ref='rule:editorial')]})
        return model(config, system, messages, tools)
    workspace.runtime.model = with_bad_quote
    result = turn(workspace, c, '请写稿')
    report = workspace.store.read_artifact(result['message']['reportId'], project['accountId'])['content']
    assert report['issues'][0]['status'] == 'unverified'
    assert not report['issues'][0]['anchored']
    assert not any(s['stage'] in {'polish', 'verify'} for s in workspace.seen)


def test_assistant_message_is_not_a_user_requirement(workspace):
    project = new_project(workspace); c = workspace.data.create_conversation(project['id'])
    task = workspace.store.get_task(c['taskId'])
    task['conversationHistory'] = [dict(id='assistant-1', role='assistant', content='虚构要求')]
    report = diagnose(task, {'issues': [dict(dimension='constraint', quote='原文', criterion_ref='message:assistant-1')]}, '原文', workspace.store)
    assert not report['issues'][0]['basisLinked']
