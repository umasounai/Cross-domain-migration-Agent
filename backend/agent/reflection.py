"""Version-bound, evidence-linked diagnosis and revision verification.

Resolved-by-rule and resolved-by-model are deliberately distinguished. Linking a
source proves provenance, not that every factual statement has been verified.
"""
import copy
import difflib
import re
import time
from typing import Literal

from pydantic import BaseModel, Field

from backend.agent.store import new_id
from backend.agent.editorial import EDITORIAL_PREAMBLE, verified_history
from backend.services.profile_store import parse_llm_json


EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF](?:[\uFE0F\u200D])?")
DIMENSIONS = {"style", "preference", "structure", "fact", "constraint", "originality", "expression"}
ASSESSMENTS = ("style", "structure", "fact", "constraint", "originality")


class EvaluationOutput(BaseModel):
    critiques: list[dict | str] = Field(max_length=30)
    assessments: dict[str, Literal["passed", "needs_review", "not_applicable"]] = Field(default_factory=dict)


class VerificationOutput(BaseModel):
    checks: list[dict] = Field(default_factory=list, max_length=50)
    new_issues: list[dict | str] = Field(default_factory=list, max_length=30)


def evaluation_payload(stage, content):
    data = parse_llm_json(content)
    if not isinstance(data, dict):
        raise ValueError("评审结果必须为对象")
    if stage == "verify":
        VerificationOutput.model_validate(data)
    else:
        if "critiques" not in data and "issues" not in data:
            raise ValueError("评审结果缺少问题数组")
        EvaluationOutput.model_validate({**data, "critiques": data.get("critiques", data.get("issues"))})
    return data


def dimension_results(issues, assessments):
    result = {}
    for dimension in ASSESSMENTS:
        aliases = {dimension, "preference"} if dimension == "style" else {dimension}
        relevant = [issue for issue in issues if issue["dimension"] in aliases]
        result[dimension] = verdict(relevant) if relevant else assessments.get(dimension, "not_assessed")
    return result


def update_chat_rules(task, text, message_id):
    rules = task.setdefault("chatRules", {})
    no_emoji = re.search(r"(?:不要|不用|不使用|禁止|去掉|移除)(?:任何|所有)?\s*(?:emoji|表情符号)", text, re.I)
    allow_emoji = re.search(r"(?:允许|可以使用|保留)(?:少量|一些)?\s*(?:emoji|表情符号)", text, re.I)
    if no_emoji or allow_emoji:
        rules["no_emoji"] = {"enabled": bool(no_emoji), "ref": f"message:{message_id}", "instruction": no_emoji.group() if no_emoji else allow_emoji.group()}
    count = re.search(r"(?:不超过|最多|控制在)\s*(\d{2,5})\s*字", text)
    if count:
        rules["max_chars"] = {"value": int(count[1]), "ref": f"message:{message_id}", "instruction": count.group()}


def rule_findings(task, draft):
    rules = copy.deepcopy(task.get("chatRules", {}))
    for i, entry in enumerate(task.get("constraints", [])):
        temporary = {"chatRules": {}}
        update_chat_rules(temporary, entry.get("instruction", ""), "")
        for key, value in temporary["chatRules"].items():
            rules[key] = {**value, "ref": f"constraint:{i}"}
    issues = []
    if rules.get("no_emoji", {}).get("enabled") and EMOJI.search(draft):
        issue = {"dimension": "constraint", "severity": "major", "quote": EMOJI.search(draft).group(), "ruleKey": "no_emoji",
                 "explanation": "当前稿件仍包含明确要求移除的 Emoji。", "action": "删除 Emoji，保留其他内容。", "criterion_ref": rules["no_emoji"]["ref"], "verificationMethod": "rule"}
        issues.append(issue)
    bound = rules.get("max_chars", {})
    if bound and len(draft) > bound["value"]:
        issues.append({"dimension": "constraint", "severity": "major", "quote": "", "ruleKey": "max_chars", "limit": bound["value"],
                       "explanation": f"完整稿件共 {len(draft)} 个字符，超过要求的 {bound['value']} 字上限。", "action": "压缩稿件至明确上限内。", "criterion_ref": bound["ref"], "verificationMethod": "rule"})
    preamble = EDITORIAL_PREAMBLE.search(draft)
    if preamble:
        issues.append({"dimension": "expression", "severity": "major", "quote": preamble.group(),
                       "ruleKey": "editorial_preamble", "criterion_ref": "rule:editorial",
                       "explanation": "稿件开头混入了修改过程或分析提纲。",
                       "action": "保留供读者阅读的文章正文，删除修改说明。", "verificationMethod": "rule"})
    profile = task.get("profile", {})
    samples = verified_history(profile.get("articles", []), profile.get("authorName", ""))
    headings = re.findall(r"^#{2,6}\s+[^\n]+", draft, re.M)
    explicit_structure = bool(task.get("skeleton")) or re.search(
        r"小标题|分标题|标题分|Markdown|大纲|报告体|分节", task.get("currentRequest") or task.get("topic") or "", re.I)
    if len(samples) >= 3 and len(headings) >= 3 and not explicit_structure:
        prose = [sample for sample in samples if len(re.findall(r"^#{2,6}\s+[^\n]+", sample["content"], re.M)) <= 1]
        if len(prose) == len(samples) and prose[0].get("title"):
            issues.append({"dimension": "style", "severity": "minor", "quote": headings[0],
                           "ruleKey": "style_heading_density", "criterion_ref": "style_sample:" + prose[0]["title"],
                           "explanation": "稿件使用了多个报告式小标题，同账号原文多以连续自然段推进。",
                           "action": "保留必要层次，用自然段过渡推进论证。", "verificationMethod": "rule"})
    return issues


def basis(task, ref, store):
    if ref == "request":
        request = task.get("currentRequest") or task.get("topic")
        return {"ref": ref, "label": "本次明确要求", "excerpt": str(request or "")[:200], "valid": bool(request)}
    if ref.startswith("constraint:"):
        try:
            index = int(ref.split(":", 1)[1])
            if index < 0: raise ValueError("无效的约束索引")
            item = task.get("constraints", [])[index]
            return {"ref": ref, "label": item["instruction"][:200], "valid": True}
        except (IndexError, ValueError, KeyError):
            pass
    if ref.startswith("message:"):
        message_id = ref.split(":", 1)[1]
        allowed = {x["ref"] for x in task.get("chatRules", {}).values()}
        history = [m for m in task.get("conversationHistory", []) if m.get("role") == "user"]
        allowed |= {f"message:{m['id']}" for m in history}
        turn = task.get("chatTurn", {})
        if message_id == turn.get("userMessageId") or ref in allowed:
            rule = next((r for r in task.get("chatRules", {}).values() if r["ref"] == ref), None)
            message = next((m for m in history if m["id"] == message_id), None)
            excerpt = rule["instruction"] if rule else message["content"] if message else turn.get("input", "")
            return {"ref": ref, "label": "对话中的用户要求", "excerpt": excerpt[:200], "valid": True}
    if ref.startswith("profile:"):
        value = task.get("profile", {}).get(ref.split(":", 1)[1])
        if value:
            return {"ref": ref, "label": "账号画像：" + str(value)[:160], "valid": True}
    if ref.startswith("style_sample:"):
        profile = task.get("profile", {})
        title = ref.split(":", 1)[1]
        for article in verified_history(profile.get("articles", []), profile.get("authorName", "")):
            if article.get("title") == title:
                return {"ref": ref, "label": f"账号原文样本：{title}", "excerpt": article["content"][:240],
                        "url": article.get("url"), "valid": True}
    if ref.startswith("memory:"):
        try:
            memory = store.read_memory(ref.split(":", 1)[1], task["accountId"])
            return {"ref": ref, "label": "账号偏好：" + memory["summary"], "valid": memory["status"] == "active"}
        except ValueError:
            pass
    if ref.startswith("structure:"):
        index = ref.split(":", 1)[1]
        skeleton = task.get("skeleton") or {}
        steps = skeleton.get("structure", []) if isinstance(skeleton, dict) else []
        if index.isdecimal() and isinstance(steps, list) and int(index) < len(steps):
            return {"ref": ref, "label": "参考结构：" + str(steps[int(index)])[:160], "valid": True}
    if ref.startswith("source:"):
        source_id = ref.split(":", 1)[1]
        item = next((s for s in task.get("sources", []) if s.get("id") == source_id), None)
        if item:
            complete = bool(item.get("complete") and (item.get("chunkId") or item.get("fullTextRetrieved")))
            return {"ref": ref, "label": item.get("title") or "来源材料", "url": item.get("url"),
                    "excerpt": (item.get("text") or item.get("snippet") or "")[:800],
                    "valid": True, "completeEvidence": complete, "provesFact": False}
    labels = {"rule:fact_grounding": "事实须有依据", "rule:editorial": "模型的表达质量评审",
              "rule:originality": "使用原创表达，仅迁移参考结构"}
    if ref in labels:
        return {"ref": ref, "label": labels[ref], "valid": True}
    return {"ref": ref, "label": "依据尚未关联", "valid": False}


def normalize_issue(task, value, draft, store, host_rule=False):
    raw = dict(value) if isinstance(value, dict) else {"explanation": str(value), "action": str(value)}
    if not host_rule:
        raw.pop("ruleKey", None)
        raw["verificationMethod"] = "model"
    dimension = raw.get("dimension", raw.get("type", "expression"))
    dimension = dimension if isinstance(dimension, str) and dimension in DIMENSIONS else "expression"
    refs = raw.get("evidence_refs", [])
    if not isinstance(refs, list):
        refs = []
    refs = [r for r in refs if isinstance(r, str)][:8]
    if isinstance(raw.get("criterion_ref"), str):
        refs.insert(0, raw["criterion_ref"])
    if not refs and dimension == "expression":
        refs = ["rule:editorial"]
    bases = [basis(task, ref, store) for ref in dict.fromkeys(refs)]
    quote = str(raw.get("quote", ""))[:1000]
    anchored = bool(quote and quote in draft) or bool(raw.get("ruleKey"))
    grounded = any(item["valid"] for item in bases)
    issue = {"id": new_id("issue"), "dimension": dimension, "severity": raw.get("severity") if raw.get("severity") in {"major", "minor"} else "minor",
             "quote": quote, "quoteDraftId": task.get("currentArtifactId"), "location": str(raw.get("location", ""))[:200], "explanation": str(raw.get("explanation", raw.get("evidence", "")))[:1500],
             "action": str(raw.get("action", "请人工判断是否需要修改"))[:1000], "basis": bases, "basisLinked": grounded, "anchored": anchored,
             "status": "open" if grounded and anchored and dimension != "fact" else "unverified", "verificationMethod": raw.get("verificationMethod", "model")}
    if dimension == "fact":
        issue["evidenceScope"] = "personal" if raw.get("evidence_scope") == "personal" else "public"
    if raw.get("ruleKey"):
        issue["ruleKey"] = raw["ruleKey"]
        issue["limit"] = raw.get("limit")
    return issue


def verdict(issues):
    if any(i["status"] == "open" and i["severity"] == "major" for i in issues):
        return "needs_revision"
    if any(i["status"] == "unverified" for i in issues):
        return "needs_review"
    return "suggestions" if any(i["status"] == "open" for i in issues) else "passed"


def report_verdict(issues, dimensions):
    result = verdict(issues)
    if result in {"passed", "suggestions"} and "needs_review" in dimensions.values():
        return "needs_review"
    return result


def diagnose(task, parsed, draft, store):
    evaluation = EvaluationOutput.model_validate({**parsed, "critiques": parsed.get("critiques", parsed.get("issues", []))})
    rules = rule_findings(task, draft)
    issues = [normalize_issue(task, x, draft, store, host_rule=True) for x in rules]
    for raw in evaluation.critiques:
        if isinstance(raw, dict) and raw.get("ruleKey") in {x.get("ruleKey") for x in rules}:
            continue
        issues.append(normalize_issue(task, raw, draft, store))
    dimensions = dimension_results(issues, evaluation.assessments)
    return {"id": new_id("reflection"), "phase": "diagnosis", "taskId": task["id"], "draftId": task.get("currentArtifactId"),
            "createdAt": time.time(), "issues": issues, "verdict": report_verdict(issues, dimensions), "changes": [],
            "dimensions": dimensions}


def verify(task, parsed, revised, original_report, original, store):
    evaluation = VerificationOutput.model_validate(parsed)
    by_id = {x["issue_id"]: x for x in evaluation.checks if isinstance(x.get("issue_id"), str)}
    issues = copy.deepcopy(original_report["issues"])
    current_rules = rule_findings(task, revised)
    for issue in issues:
        if issue.get("ruleKey"):
            still_present = any(x["ruleKey"] == issue["ruleKey"] for x in current_rules)
            issue.update(status="open" if still_present else "resolved", verificationMethod="rule", verification="程序复核后仍存在" if still_present else "程序复核已通过")
            continue
        check = by_id.get(issue["id"], {})
        evidence = str(check.get("evidence", ""))[:1500]
        status = check.get("status")
        if status not in {"resolved", "open", "unverified"} or not evidence or not issue["basisLinked"] or not issue.get("anchored", False):
            status = "unverified"
        if issue["dimension"] == "fact" and status == "resolved":
            removed = check.get("method") == "removed_claim" and issue["quote"] and issue["quote"] not in revised
            source_refs = check.get("evidence_refs", [])
            source_refs = source_refs if isinstance(source_refs, list) else []
            supported = any(
                isinstance(ref, str) and ref.startswith("source:") and basis(task, ref, store).get("completeEvidence")
                for ref in source_refs)
            confirms_personal = (issue.get("evidenceScope") == "personal" and check.get("method") == "user_material"
                                 and any(isinstance(ref, str) and ref.startswith(("message:", "constraint:"))
                                         and basis(task, ref, store)["valid"] for ref in source_refs))
            if not removed and not confirms_personal and (issue.get("evidenceScope") == "personal" or not supported):
                status = "unverified"
        issue.update(status=status, verificationMethod="model", verification=evidence or "尚无充分的复核依据")
    existing_rules = {i.get("ruleKey") for i in issues}
    for raw in current_rules:
        if raw["ruleKey"] not in existing_rules:
            issues.append(normalize_issue(task, raw, revised, store, host_rule=True))
    issues.extend(normalize_issue(task, raw, revised, store) for raw in evaluation.new_issues)
    old, new = original.splitlines(), revised.splitlines()
    changes = []
    for tag, a, b, c, d in difflib.SequenceMatcher(a=old, b=new, autojunk=False).get_opcodes():
        if tag != "equal":
            changes.append({"kind": tag, "before": "\n".join(old[a:b])[:700], "after": "\n".join(new[c:d])[:700]})
    dimensions = dimension_results(issues, original_report.get("dimensions", {}))
    return {"id": new_id("reflection"), "phase": "verification", "taskId": task["id"], "draftId": task.get("currentArtifactId"),
            "sourceDraftId": original_report["draftId"], "parentReportId": original_report["id"], "createdAt": time.time(), "issues": issues,
            "verdict": report_verdict(issues, dimensions), "changes": changes[:12], "dimensions": dimensions}
