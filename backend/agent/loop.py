"""Durable model/tool state machine with explicit handling of uncertain effects.

This resumes at API-response/tool-call boundaries, not inside a provider's token
generation. A network call and SQLite cannot share an atomic transaction: an
external tool left in `running` therefore requires a retry/skip decision.
"""
import copy
import json
import random
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from backend.agent.store import dumps
from backend.agent.model_errors import ModelRateLimitError
from backend.agent.model import token_usage
from backend.agent.retrieval import attach_citations
from backend.agent.tools import invoke_tool


MAX_RATE_RETRIES = 2
MAX_RATE_WAIT = 30
WEB_REUSE_SECONDS = 24 * 3600


def web_target(value):
    try:
        parts = urlsplit(str(value or ""))
        host = parts.hostname
        if not host or parts.username is not None:
            return ""
        query = sorted((key, val) for key, val in parse_qsl(parts.query, keep_blank_values=True)
                       if not key.lower().startswith("utm_") and not (host == "news.google.com" and key == "oc"))
        return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path.rstrip("/") or "/", urlencode(query), ""))
    except ValueError:
        return ""


class LoopPaused(Exception):
    def __init__(self, result):
        self.result = result


class PersistentLoop:
    def __init__(self, runtime):
        self.runtime = runtime
        self.store = runtime.store

    def save(self, task, execution, **event):
        events = [event] if event else []
        self.store.save_execution(task, execution, events=events)

    def pause(self, task, execution, status, message, record):
        execution["status"] = task["status"] = status
        task["pendingStage"] = execution["stage"]
        task["pendingTool"] = {"name": record["name"], "arguments": record["arguments"],
                               "sessionId": record.get("result", {}).get("sessionId"), "message": message}
        self.save(task, execution, kind=status, stage=execution["stage"], name=record["name"])
        raise LoopPaused({"status": status, "message": message, "taskId": task["id"],
                          "executionId": execution["id"], "toolCallId": record["id"],
                          "toolName": record["name"], "arguments": record["arguments"]})

    def run(self, task, execution, config, resolution=None):
        while True:
            phase = execution["phase"]
            if phase == "final":
                return execution["finalResponse"]
            if phase == "tools":
                self.run_tools(task, execution, config, resolution)
                resolution = None
                execution.update(phase="model_ready", pendingCalls=[], toolCursor=0)
                task.pop("pendingTool", None)
                self.save(task, execution)
                continue
            if phase not in {"model_ready", "model_inflight"}:
                raise ValueError("执行检查点的循环位置无效")
            if execution["modelAttempts"] >= 5:
                raise ValueError("模型调用预算已耗尽；可显式重新执行当前步骤，恢复不会重置预算")
            if execution.get("retryAt") is not None:
                remaining = max(0, execution["retryAt"] - time.time())
                if remaining > MAX_RATE_WAIT:
                    raise ModelRateLimitError(remaining)
                if remaining:
                    self.runtime.wait_for_rate_limit(remaining)
                execution.pop("retryAt", None)
                self.save(task, execution)
            if phase == "model_inflight" and "inflightTools" in execution:
                enabled = execution["inflightTools"]
            elif execution.get("repairingOutput"):
                # Formatting correction uses the saved observations only. It
                # must not replay searches, collection, or other business tools.
                enabled = []
            else:
                enabled = execution["tools"] if execution["modelAttempts"] < 4 and execution["toolExecutions"] < execution.get("maxToolExecutions", 6) else []
            if len((execution["system"] + dumps(execution["messages"]) + dumps(enabled)).encode()) > 40000:
                raise ValueError("工具消息超出上下文预算；可调整任务后显式重新执行当前步骤")
            # Persist the attempt before crossing the provider boundary. If its
            # response is lost, continuation may repeat this one API request.
            execution["modelAttempts"] += 1
            execution["phase"] = "model_inflight"
            execution["inflightTools"] = copy.deepcopy(enabled)
            self.save(task, execution, kind="model_started", stage=execution["stage"], attempt=execution["modelAttempts"])
            started = time.perf_counter()
            try:
                response = self.runtime.model(config, execution["system"], copy.deepcopy(execution["messages"]), copy.deepcopy(enabled) or None)
            except ModelRateLimitError as error:
                retries = execution.get("rateLimitRetries", 0)
                delay = error.retry_after if error.retry_after is not None else 2 ** retries + random.uniform(0, .25)
                automatic = retries < MAX_RATE_RETRIES and execution["modelAttempts"] < 5 and delay <= MAX_RATE_WAIT
                execution["retryAt"] = time.time() + delay
                if automatic:
                    execution["rateLimitRetries"] = retries + 1
                # Keep model_inflight and inflightTools: a retry must resend the
                # exact saved inputs/schema, including at the budget boundary.
                self.save(task, execution, kind="model_rate_limited", stage=execution["stage"],
                          retryAfter=delay, automatic=automatic, retryCount=execution.get("rateLimitRetries", 0),
                          durationMs=round((time.perf_counter() - started) * 1000, 2))
                if not automatic:
                    if execution["modelAttempts"] >= 5:
                        raise ModelRateLimitError(error.retry_after, budget_exhausted=True) from None
                    raise
                continue
            except Exception:
                self.save(task, execution, kind="model_failed", stage=execution["stage"],
                          durationMs=round((time.perf_counter() - started) * 1000, 2))
                raise
            calls = response.get("tool_calls", [])
            execution.pop("inflightTools", None)
            execution["lastResponse"] = copy.deepcopy(response)
            usage = token_usage(response.get("usage") or {})
            metrics = execution.setdefault("tokenUsage", {})
            for key, value in usage.items():
                if value is not None:
                    metrics[key] = metrics.get(key, 0) + value
            metrics["measuredCalls"] = metrics.get("measuredCalls", 0) + int(any(v is not None for v in usage.values()))
            event = dict(kind="model", stage=execution["stage"], usage=response.get("usage") or {}, tokens=usage,
                         durationMs=round((time.perf_counter() - started) * 1000, 2), round=execution["modelAttempts"]-1)
            if not calls:
                if execution.get("graphRole") == "topic_discovery":
                    searches = [record for record in execution["toolRecords"].values()
                                if record["name"] == "search_trends" and record.get("attempts", 0) > 0]
                    if not searches and enabled and not execution.get("freshSearchPrompted"):
                        execution["freshSearchPrompted"] = True
                        execution["messages"].append({"role": "user", "content": "本轮尚未检索。请先调用 search_trends。"})
                        execution["phase"] = "model_ready"
                        self.save(task, execution, **event)
                        continue
                    if not any(record.get("result", {}).get("items") for record in searches):
                        response = {**response, "content": dumps({"kind": "answer",
                                    "content": "本轮未取得符合要求的新线索，暂时无法推荐近期选题。"})}
                execution.update(phase="final", finalResponse=copy.deepcopy(response))
                self.save(task, execution, **event)
                return response
            ids = [c.get("id") for c in calls]
            if not enabled or len(calls) > 16 or not all(ids) or len(ids) != len(set(ids)) or any(i in execution["toolRecords"] for i in ids):
                # No tool was executed. Keep the response for inspection and let
                # a later continuation ask for a valid response within budget.
                execution["messages"].append({"role": "user", "content": "上次回复的工具调用无效或超出预算，请遵守当前工具定义和调用次数限制。"})
                execution["phase"] = "model_ready"
                self.save(task, execution, **event)
                raise ValueError("模型返回了无效或超预算的工具调用，未执行工具")
            execution["messages"].append({k: copy.deepcopy(v) for k, v in response.items() if k != "usage"})
            allowed = {t["name"] for t in enabled}
            for call in calls:
                name = call["function"]["name"]
                record = {"id": call["id"], "name": name, "status": "pending", "attempts": 0,
                          "replayPolicy": self.runtime.tools.replay_policy(name) if hasattr(self.runtime.tools, "replay_policy") else "review"}
                try:
                    record["arguments"] = json.loads(call["function"]["arguments"])
                    if name not in allowed or not isinstance(record["arguments"], dict):
                        raise ValueError("本阶段未开放此工具或参数格式错误")
                except Exception as exc:
                    record.update(arguments={}, status="completed", result={"status": "error", "message": str(exc)[:500]})
                execution["toolRecords"][record["id"]] = record
            # All calls in a parallel batch and their order are durable before
            # the first tool runs. Native provider metadata stays in messages.
            execution.update(phase="tools", pendingCalls=copy.deepcopy(calls), toolCursor=0)
            self.save(task, execution, **event)

    def run_tools(self, task, execution, config, resolution):
        while execution["toolCursor"] < len(execution["pendingCalls"]):
            call = execution["pendingCalls"][execution["toolCursor"]]
            record = execution["toolRecords"][call["id"]]
            if record["status"] == "running":
                if record["replayPolicy"] != "safe":
                    if not resolution or resolution.get("callId") != record["id"] or resolution.get("action") not in {"retry", "skip"}:
                        self.pause(task, execution, "needs_tool_resolution", "上次工具可能已执行，但结果未保存。请选择重试或跳过，避免重复访问。", record)
                    if resolution["action"] == "skip":
                        record.update(status="completed", result={"status": "skipped", "message": "用户跳过结果未确认的工具；不得假设该工具已成功。"})
                    resolution = None
                else:
                    self.save(task, execution, kind="tool_retry", name=record["name"], reason="safe_local_read")
            if record["status"] != "completed":
                previous = record.get("result", {})
                if record["status"] == "waiting" and previous.get("sessionId"):
                    record["arguments"]["session_id"] = previous["sessionId"]
                if record["status"] == "pending":
                    cached = self.cached_observation(task, execution, record)
                    if cached is not None:
                        record.update(status="completed", result=cached)
                        self.save(task, execution, kind="tool_reused", name=record["name"], callId=record["id"],
                                  reason=cached.get("reuseReason"))
                        self.apply_result(task, execution, record)
                        continue
                if execution["toolExecutions"] >= execution.get("maxToolExecutions", 6):
                    record.update(status="completed", result={"status": "error", "message": "工具执行预算已耗尽；未再次执行此工具。"})
                    self.save(task, execution)
                else:
                    record["status"] = "running"
                    record["attempts"] += 1
                    execution["toolExecutions"] += 1
                    self.save(task, execution, kind="tool_started", name=record["name"], callId=record["id"], attempt=record["attempts"])
                    started = time.perf_counter()
                    try:
                        tool_config = config
                        if record["name"] == "search_trends" and execution.get("topicQueries"):
                            tool_config = {**config, "_editorialQueries": execution["topicQueries"]}
                        result = invoke_tool(self.runtime.tools, record["name"], copy.deepcopy(record["arguments"]),
                                             task["accountId"], tool_config, task["id"])
                    except Exception as exc:
                        result = {"status": "error", "message": getattr(exc, "user_message", str(exc))[:500]}
                        if getattr(exc, 'code', None):
                            result['errorCode'] = exc.code
                        if getattr(exc, 'source_artifact_id', None):
                            result['sourceArtifactId'] = exc.source_artifact_id
                    record["result"] = result
                    record["durationMs"] = round((time.perf_counter() - started) * 1000, 2)
                    if result.get("status") in {"needs_human", "exhausted"}:
                        record["status"] = "waiting"
                        self.pause(task, execution, "needs_human", result.get("message", "请处理采集浏览器后继续"), record)
                    record["status"] = "completed"
                    # Save the exact returned value BEFORE applying it to the
                    # conversation. A crash in between reuses this result.
                    self.save(task, execution)
            self.apply_result(task, execution, record)

    def cached_observation(self, task, execution, record):
        if record["name"] == "search_trends" and execution.get("graphRole") == "topic_discovery":
            for previous in execution["toolRecords"].values():
                if previous["name"] == "search_trends" and previous.get("attempts") and previous["status"] == "completed":
                    if execution.get("topicQueries") or previous["arguments"] == record["arguments"]:
                        return {**previous["result"], "reuseReason": "same_topic_query"}
            return None
        if record["name"] != "fetch_post" or not execution.get("graphTurnId") or record["arguments"].get("session_id"):
            return None
        url = record["arguments"].get("url", "")
        target = web_target(url)
        if not target:
            return None
        request = task.get("currentRequest", "")
        if url in request and any(term in request for term in ("重试", "重新读取", "再打开")):
            return None
        for execution_id, previous in self.store.recent_web_reads(task["id"], time.time() - WEB_REUSE_SECONDS):
            if execution_id == execution["id"] and previous.get("id") == record["id"]:
                continue
            if web_target(previous["arguments"].get("url")) != target:
                continue
            result = previous.get("result") or {}
            if result.get("reuseReason"):
                continue
            if result.get("items") and result.get("status") in {"completed", "partial"}:
                return {**result, "reuseReason": "saved_article"}
            if result.get("status") in {"failed", "error"}:
                return {"status": "failed", "items": [], "reuseReason": "previous_read_failed",
                        "message": "同一链接近期已读取失败，本次没有再次打开。请换发布方直达链接或基于已取得的材料说明不确定性。"}
        return None

    def apply_result(self, task, execution, record):
        result = copy.deepcopy(record["result"])
        if record["name"] == "retrieve_sources":
            attach_citations(task, result.get("items", []))
        elif record["name"] == "search_trends":
            for source in result.get("items", []):
                if source["id"] not in {s.get("id") for s in task["sources"]}:
                    task["sources"].append(source)
        elif record["name"] == "fetch_post":
            for item in result.get("items", []):
                if item.get("artifactId") not in {s.get("id") for s in task["sources"]}:
                    task["sources"].append({"id": item.get("artifactId"), "url": item.get("url"), "title": item.get("title"), "snippet": item.get("content", "")[:4000], "sourceType": "post",
                                            "requestedUrl": record["arguments"].get("url"),
                                            "method": result.get("method"), "complete": item.get("complete", False), "fullTextRetrieved": item.get("fullTextRetrieved", False), "verifiedFullText": False})
            result = {**result, "items": [{**item, "content": item.get("content", "")[:4000]} for item in result.get("items", [])]}
        elif record["name"] == "decompose_reference" and result.get("skeleton"):
            task["skeleton"] = result["skeleton"]
            task.setdefault("referenceAnalyses", []).append(result["artifactId"])
        execution["messages"].append({"role": "tool", "tool_call_id": record["id"], "content": dumps(result)})
        execution["toolCursor"] += 1
        self.save(task, execution, kind="tool", name=record["name"], callId=record["id"],
                  status=result.get("status", "completed"), method=result.get("method"),
                  durationMs=record.get("durationMs"),
                  message=str(result.get("message", ""))[:300],
                  sourceIds=[x.get("id", x.get("artifactId")) for x in result.get("items", [])], call=execution["toolExecutions"])
