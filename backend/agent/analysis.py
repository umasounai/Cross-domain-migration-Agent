"""Read-only analysis operations reusable by setup, conversation tools and MCP."""
import hashlib
import copy
import time

from backend.agent.context import ContextBuilder
from backend.agent.model import token_usage
from backend.agent.store import dumps, new_id
from backend.services.profile_store import parse_llm_json


class AnalysisOutputError(ValueError):
    def __init__(self, name, source_id=None):
        message = ('参考内容分析未完成，原文已保留，可直接基于原文继续创作或重试分析。'
                   if name == 'decompose_reference' else '账号画像分析结果未通过检查，真实样本已保留，请重试分析。')
        super().__init__(message)
        self.code = 'invalid_analysis_output'
        self.user_message = message
        self.source_artifact_id = source_id


def _structure_strings(value):
    if isinstance(value, str) and value.strip():
        return [line.strip() for line in value.splitlines() if line.strip()]
    if isinstance(value, dict) and value and all(isinstance(item, str) and item.strip() for item in value.values()):
        return [f'{key}：{item}' for key, item in value.items()]
    if isinstance(value, list) and value:
        result = []
        for item in value:
            if isinstance(item, str) and item.strip():
                result.append(item)
            elif isinstance(item, dict) and item and all(isinstance(part, str) and part.strip() for part in item.values()):
                result.append('；'.join(f'{key}：{part}' for key, part in item.items()))
            else:
                raise ValueError('structure 的步骤需要有明确文字，不能包含空步骤或无法转换的值')
        return result
    raise ValueError('structure 需要包含非空的结构步骤')


def normalize_analysis(content, name):
    data = parse_llm_json(content)
    if isinstance(data, dict) and 'structure' not in data:
        wrappers = [data[key] for key in ('profile', 'skeleton', 'analysis', 'result')
                    if isinstance(data.get(key), dict) and 'structure' in data[key]]
        if len(wrappers) == 1:
            data = wrappers[0]
    if not isinstance(data, dict):
        raise ValueError('分析结果必须是 JSON 对象')
    data = dict(data)
    data['structure'] = _structure_strings(data.get('structure'))
    fields = ({'positioning', 'persona', 'audience', 'content', 'language', 'visual', 'emotion', 'interaction', 'conversion'}
              if name == 'analyze_account_style' else {'hook', 'emotion', 'driver', 'topic'})
    if not fields.issubset(data) or any(not isinstance(data[key], str) or not data[key].strip() for key in fields):
        raise ValueError('分析结果缺少必要的文字字段：' + '、'.join(sorted(fields)))
    return data


def analyze(store, model, config, account_id, task_id, name, arguments):
    task_id = task_id or new_id("analysis")
    if name == "analyze_account_style":
        stage = "style"
        instruction = "根据以下真实样本提取画像。区分平台、内容领域与一次性话题，依据多个时期的同作者作品判断。结合可取得的互动指标，不推断缺失的数值；不要把原文叙述直接当成账号主人的真实经历。分析开篇切口、论证推进、段落、措辞和收束，给出可模仿的写法。只输出 JSON，字段 positioning、persona、audience、content、language、visual、emotion、structure（字符串数组）、interaction、conversion。不足以判断的字段写未知。附 editorialDomains 数组，每项包含 name、sampleTitles（从输入逐字提取的标题）和 queries（用主体、事件或争议组成的公开搜索短语，不把平台名当账号领域）。\n" + dumps(arguments)
    else:
        stage = "analyze"
        instruction = '解构以下参考内容，只输出一个 JSON 对象，例如 {"hook":"开篇方式","emotion":"情绪节奏","structure":["开头的作用","中间的推进方式","结尾的作用"],"driver":"传播机制","topic":"主题"}。五个字段都必须提供，structure 必须是非空字符串数组，其他字段是字符串。不要使用 answer/content 包装，不要将结构步骤写成对象。仅提取表达结构，不把原帖经历当成用户经历。\n' + dumps(arguments)
    source = store.add_source(account_id, arguments['text'], arguments.get('title') or '参考正文', task_id=task_id) if stage == 'analyze' else None
    task = {"id": task_id, "accountId": account_id, "profile": {}, "topic": "", "constraints": [], "sources": []}
    context = ContextBuilder(store).build(task, stage, instruction, budget=64000)
    context_artifact = store.artifact(account_id, task_id, "context", context)
    store.event(task_id, "context", contextId=context_artifact["id"], **context["meta"])
    messages = copy.deepcopy(context['messages'])
    for attempt in range(2):
        started = time.perf_counter()
        response = model(config, context['system'], copy.deepcopy(messages))
        store.event(task_id, "model", stage=stage, tokens=token_usage(response.get("usage") or {}),
                    durationMs=round((time.perf_counter() - started) * 1000, 2), round=attempt)
        saved = store.artifact(account_id, task_id, 'analysis_response', response, analysisName=name, contextId=context_artifact['id'])
        try:
            data = normalize_analysis(response.get('content', ''), name)
            break
        except ValueError as error:
            store.event(task_id, 'analysis_output_invalid', name=name, responseId=saved['id'], attempt=attempt + 1)
            if attempt:
                raise AnalysisOutputError(name, source['id'] if source else None) from None
            messages.extend([
                {key: copy.deepcopy(value) for key, value in response.items() if key != 'usage'},
                {'role': 'user', 'content': '只修正刚才分析的输出格式，不增加或编造样本内容。' + str(error) + '。按最初要求返回完整 JSON；structure 为非空字符串数组，其他必要字段为非空字符串，不加外层包装。'},
            ])
    if name == 'analyze_account_style':
        data['platform'] = arguments.get('platform', 'manual')
    artifact = store.artifact(account_id, task_id, "style_analysis" if stage == "style" else "reference_analysis", data,
                              provenance={"sampleSource": "user_supplied_or_collected", "inputHash": hashlib.sha256(dumps(arguments).encode()).hexdigest()})
    result = {"profile" if stage == "style" else "skeleton": data, "artifactId": artifact["id"]}
    if stage == "analyze":
        result["sourceArtifactId"] = source["id"]
    return result
