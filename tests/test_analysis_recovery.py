"""Preserve real source material and repair only unambiguous analysis formats."""
import pytest

from backend.agent.analysis import AnalysisOutputError, analyze, normalize_analysis
from backend.agent.model_errors import ModelRateLimitError
from backend.agent.store import Store, dumps
from tests.test_workspace import CONFIG, reply


SKELETON = dict(hook='问题开场', emotion='平实', structure=['提出问题', '解释原因'], driver='实用', topic='公开新闻')


@pytest.mark.parametrize('structure,expected', [
    ('提出问题\n解释原因', ['提出问题', '解释原因']),
    ({'开头': '提出问题', '正文': '解释原因'}, ['开头：提出问题', '正文：解释原因']),
    ([{'section': '开头', 'description': '提出问题'}, '解释原因'], ['section：开头；description：提出问题', '解释原因']),
])
def test_lossless_structure_variants_need_no_model_retry(structure, expected, tmp_path):
    calls = []
    def model(*args):
        calls.append(args)
        return reply({'skeleton': {**SKELETON, 'structure': structure}})
    store = Store(tmp_path/'agent.sqlite3')
    result = analyze(store, model, CONFIG, 'alice', 'task', 'decompose_reference', {'text': '真实的参考原文。'})
    assert result['skeleton']['structure'] == expected
    assert len(calls) == 1


@pytest.mark.parametrize('bad', [[], ['', '正文'], [{'step': 1}], None])
def test_invalid_steps_are_not_invented(bad):
    with pytest.raises(ValueError):
        normalize_analysis(dumps({**SKELETON, 'structure': bad}), 'decompose_reference')


def test_one_format_retry_retains_original_native_response_and_diagnostics(tmp_path):
    store = Store(tmp_path/'agent.sqlite3')
    requests = []
    def model(config, system, messages):
        requests.append(messages)
        if len(requests) == 1:
            return {**reply({**SKELETON, 'structure': []}), 'provider_parts': [{'thoughtSignature': 'native-signature'}]}
        assert messages[-2]['provider_parts'][0]['thoughtSignature'] == 'native-signature'
        assert '不增加或编造' in messages[-1]['content']
        return reply(SKELETON)
    result = analyze(store, model, CONFIG, 'alice', 'task', 'decompose_reference', {'text': '真实的参考原文。'})
    assert len(requests) == 2 and result['skeleton'] == SKELETON
    assert store.read_artifact(result['sourceArtifactId'], 'alice')['content']['content'] == '真实的参考原文。'
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM artifacts WHERE json_extract(data,'$.kind')='analysis_response'").fetchone()[0] == 2
        assert db.execute('SELECT count(*) FROM source_documents').fetchone()[0] == 1


def test_persistent_schema_failure_retains_source_without_successful_analysis(tmp_path):
    store = Store(tmp_path/'agent.sqlite3')
    calls = []
    def model(*args):
        calls.append(args)
        return reply({'structure': ['真实结构，但缺少其他必要字段']})
    with pytest.raises(AnalysisOutputError) as caught:
        analyze(store, model, CONFIG, 'alice', 'task', 'decompose_reference', {'text': '真实的参考原文。'})
    assert len(calls) == 2
    assert '原文已保留' in caught.value.user_message
    assert store.read_artifact(caught.value.source_artifact_id, 'alice')['content']['content'] == '真实的参考原文。'
    with store.connect() as db:
        assert db.execute("SELECT count(*) FROM artifacts WHERE json_extract(data,'$.kind')='reference_analysis'").fetchone()[0] == 0


def test_rate_limit_is_not_retried_as_bad_analysis(tmp_path):
    calls = []
    def model(*args):
        calls.append(args)
        raise ModelRateLimitError(2)
    store = Store(tmp_path/'agent.sqlite3')
    with pytest.raises(ModelRateLimitError):
        analyze(store, model, CONFIG, 'alice', 'task', 'decompose_reference', {'text': '真实的参考原文。'})
    assert len(calls) == 1
    assert not store.events('task')[-1]['kind'] == 'analysis_output_invalid'
