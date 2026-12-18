"""Checkpointed content stages and a bounded native tool-use loop."""
import copy
import hashlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from pydantic import BaseModel, Field
from typing import Literal

from backend.agent.context import ContextBuilder
from backend.agent.editorial import EDITORIAL_PREAMBLE
from backend.agent.model import chat, token_usage
from backend.agent.model_errors import ModelServiceError
from backend.agent.loop import LoopPaused, PersistentLoop
from backend.agent.store import Store, dumps, new_id
from backend.agent.tools import ToolRegistry, invoke_tool, persist_stage_result
from backend.services.profile_store import parse_llm_json


class StageOutputError(ValueError):
    """A persisted model response needs correction, rather than a DB retry."""

    def __init__(self, detail, code="invalid_stage_output"):
        super().__init__(detail)
        self.code = code
        self.user_message = ("模型回复格式异常，自动修复未成功。本轮进度已保存，可继续重试或重新执行当前步骤。"
                             if code == "invalid_reply_format" else
                             "模型回复未通过检查，本轮进度已保存。可继续重试或重新执行当前步骤。")


MAX_OUTPUT_REPAIRS = 2


class StageReply(BaseModel):
    kind: Literal["answer", "draft"]
    content: str = Field(min_length=1)


class AgentRuntime:
    def __init__(self, store=None, model=chat, tools=None):
        self.store = store or Store()
        self.model = model
        self.tools = tools or ToolRegistry(self.store, model=model)
        self.context = ContextBuilder(self.store)
        self.executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="content-agent")
        self._locks = {}
        self._guard = threading.Lock()
        self.wait_for_rate_limit = time.sleep
        self.store.recover_interrupted()

    def start(self, kind, payload):
        if kind not in {"stage", "chat", "tool", "project_analysis", "conversation"}:
            raise ValueError("未知操作类型")
        job = {"id": new_id("job"), "kind": kind, "taskId": payload.get("taskId"), "status": "queued", "createdAt": time.time()}
        if kind == "stage":
            job["stage"] = payload.get("stage")
        if kind == "conversation":
            job["turnId"] = payload["turnId"]
        self.store.save_job(job)
        if kind == "conversation":
            task = self.store.get_task(payload["taskId"])
            task["conversationJobId"] = job["id"]
            self.store.save_task(task)
        elif kind == "project_analysis":
            from backend.agent.workspace_store import WorkspaceStore
            data = WorkspaceStore(self.store)
            project = data.project(payload["projectId"])
            project["jobId"] = job["id"]
            data.save_project(project)
        self.executor.submit(self._work, job, kind, payload)
        return job

    def _work(self, job, kind, payload):
        job["status"] = "running"
        self.store.save_job(job)
        try:
            if kind == "stage":
                result = self.stage(payload)
            elif kind == "chat":
                result = self.one_shot(payload)
            elif kind in {"project_analysis", "conversation"}:
                from backend.agent.workspace import Workspace
                workspace = Workspace(self)
                result = workspace.analyze_project(payload) if kind == "project_analysis" else workspace.run_turn(payload)
            else:
                result = invoke_tool(self.tools, payload["name"], payload.get("arguments", {}),
                                     payload["accountId"], payload.get("config"), payload.get("taskId"))
            job.update(status="completed", result=result)
        except Exception as exc:
            job.update(status="failed", error=getattr(exc, "user_message", str(exc))[:1200])
            if isinstance(exc, (StageOutputError, ModelServiceError)):
                job["errorCode"] = exc.code
            if isinstance(exc, ModelServiceError) and exc.retry_after is not None:
                job["retryAfter"] = exc.retry_after
        job["finishedAt"] = time.time()
        self.store.save_job(job)

    def _lock(self, task_id):
        with self._guard:
            return self._locks.setdefault(task_id, threading.Lock())

    @staticmethod
    def model_fingerprint(config):
        # Bind native provider messages/signatures to the same model and endpoint.
        # Credentials are deliberately excluded, allowing a fresh key on resume.
        identity = {k: config.get(k) or "" for k in ("provider", "modelName", "baseUrl")}
        return hashlib.sha256(dumps(identity).encode()).hexdigest()

    @staticmethod
    def has_cached_evaluation(execution):
        from backend.agent.reflection import evaluation_payload
        response = execution.get("finalResponse") if execution["phase"] == "final" else (
            execution.get("lastResponse") if execution.get("repairingOutput") else None)
        if not response or response.get("tool_calls"):
            return False
        try:
            evaluation_payload(execution["stage"], response.get("content", ""))
        except (ValueError, TypeError, AttributeError):
            return False
        return True

    def stage(self, payload):
        task_id, stage = payload["taskId"], payload["stage"]
        if stage not in {"respond", "draft", "critique", "verify", "polish", "refine", "research"}:
            raise ValueError("无效创作阶段")
        lock = self._lock(task_id)
        if not lock.acquire(blocking=False):
            raise ValueError("此任务正在运行，请等待当前操作结束")
        task, execution, started = None, None, False
        try:
            task = self.store.get_task(task_id)
            config = payload.get("config", {})
            request_id = payload.get("requestId")
            if request_id is not None and (not isinstance(request_id, str) or not 1 <= len(request_id) <= 160):
                raise ValueError("无效的阶段请求 ID")
            requested = self.store.execution_for_request(task_id, request_id)
            if requested:
                if requested["stage"] != stage:
                    raise ValueError("此请求 ID 已被其他阶段使用")
                if payload.get("restart") or ("instruction" in payload and str(payload["instruction"]).strip() != requested.get("instruction", "")):
                    raise ValueError("相同请求 ID 不能用于不同输入或重新执行，请使用新的请求 ID")
                if "currentDraft" in payload and hashlib.sha256(payload["currentDraft"].encode()).hexdigest() != requested.get("inputDraftHash"):
                    raise ValueError("相同请求 ID 不能用于不同稿件")
                if requested["status"] == "completed":
                    return requested["result"]
            current = self.store.get_execution(task["executionId"], task_id) if task.get("executionId") else None
            if payload.get("executionId") and (not current or current["id"] != payload["executionId"]):
                raise ValueError("执行位置已变化，请刷新任务后继续")
            if requested and current and requested["id"] != current["id"]:
                raise ValueError("此请求对应的执行已被替换，请刷新任务")
            unfinished = current and current["status"] not in {"completed", "superseded"}
            if payload.get("resume") and current and current["stage"] == stage and current["status"] == "completed" and not payload.get("restart"):
                return current["result"]
            if unfinished and not payload.get("restart"):
                if current["stage"] != stage:
                    raise ValueError("当前有未完成阶段，请先继续或显式重新执行当前步骤")
                instruction = str(payload.get("instruction", current.get("instruction", ""))).strip()
                if instruction != current.get("instruction", ""):
                    raise ValueError("修改要求已变化，请先继续旧执行或显式重新执行当前步骤")
                if "currentDraft" in payload and hashlib.sha256(payload["currentDraft"].encode()).hexdigest() != current.get("inputDraftHash"):
                    raise ValueError("稿件与检查点输入不同，请显式重新执行当前步骤")
                if current["modelFingerprint"] != self.model_fingerprint(config):
                    raise ValueError("检查点绑定了原模型和接口；请恢复原配置，或显式重新执行当前步骤")
                execution = current
                execution["status"] = task["status"] = "running"
                task["pendingStage"] = stage
                self.store.save_execution(task, execution, events=[{"kind": "execution_resumed", "stage": stage, "phase": execution["phase"]}])
                started = True
            else:
                if payload.get("resolution"):
                    raise ValueError("此执行没有可处理的未确认工具")
                if unfinished:
                    current["status"] = "superseded"
                    self.store.save_execution(task, current)
                task["status"], task["pendingStage"] = "running", stage
                # A fresh stage must not point at an older completed loop if
                # context preparation fails before creating its checkpoint.
                task.pop("executionId", None)
                task.pop("pendingTool", None)
                instruction = str(payload.get("instruction", "")).strip()
                if stage == "refine":
                    if not instruction:
                        raise ValueError("请输入修改要求")
                    if not task["constraints"] or task["constraints"][-1]["instruction"] != instruction:
                        task["constraints"].append({"instruction": instruction, "time": time.time()})
                    if payload.get("remember"):
                        self.store.memory.from_feedback(task["accountId"], instruction, task_id, remember=True,
                                                        key=payload.get("memoryKey"))
                if "currentDraft" in payload:
                    draft = payload["currentDraft"]
                    prior = self.store.read_artifact(task["currentArtifactId"], task["accountId"])["content"] if task.get("currentArtifactId") else None
                    if draft != prior:
                        self._version(task, draft, "user_edit")
                self.store.save_task(task)
                started = True
                execution = self._new_execution(task, stage, instruction, payload, config)
            cached = execution.get("lastResponse", {})
            if execution.get("repairingOutput") and cached.get("content") and not cached.get("tool_calls"):
                # A newer parser/validator may now accept a saved response. Try
                # committing it before spending another request or rate budget.
                execution["recoveredSavedOutput"] = True
                try:
                    return self._finish_execution(task, execution, cached)
                except StageOutputError:
                    execution.pop("recoveredSavedOutput", None)
            resolution = payload.get("resolution")
            while True:
                response = PersistentLoop(self).run(task, execution, config, resolution)
                resolution = None
                try:
                    return self._finish_execution(task, execution, response)
                except StageOutputError as exc:
                    # Correct formatting inside the existing execution. Completed
                    # tools, the context snapshot and all consumed budgets remain.
                    if not self._queue_output_repair(task, execution, response, exc):
                        if execution.get("graphRole") == "evaluator":
                            return self._finish_execution(task, execution, response, incomplete_evaluation=True)
                        raise
        except LoopPaused as paused:
            return paused.result
        except Exception as exc:
            if task is not None and started:
                task["status"], task["pendingStage"] = "failed", stage
                if execution is not None:
                    execution["status"] = "failed"
                    self.store.save_execution(task, execution, events=[{"kind": "stage_failed", "stage": stage}])
                else:
                    self.store.save_task(task)
                    self.store.event(task_id, "stage_failed", stage=stage)
            raise
        finally:
            lock.release()

    def _queue_output_repair(self, task, execution, response, error):
        attempts = execution.get("outputRepairAttempts", 0)
        can_retry = attempts < MAX_OUTPUT_REPAIRS and execution["modelAttempts"] < 5
        instruction = ("上次输出未通过当前阶段校验：" + str(error)[:300] + "。只修正输出结构或指出的校验问题，保留已有正文、来源标记和有效要求。"
                       "已完成的工具结果就在对话中，不要重复执行已完成的搜索或采集。")
        if execution["stage"] == "respond":
            instruction += ('仅返回一个 JSON 对象，kind 只能为 answer 或 draft，content 必须为非空字符串。'
                            '普通回答、追问和无法完成任务的说明用 {"kind":"answer","content":"完整回复"}；'
                            '已经生成或修改的可交付稿件用 {"kind":"draft","content":"完整稿件"}。不得把稿件改标为 answer 来跳过检查。')
        execution["messages"].extend([
            {k: copy.deepcopy(v) for k, v in response.items() if k != "usage"},
            {"role": "user", "content": instruction},
        ])
        execution["phase"] = "model_ready"
        execution["repairingOutput"] = True
        execution.pop("finalResponse", None)
        if can_retry:
            execution["outputRepairAttempts"] = attempts + 1
        self.store.save_execution(task, execution, events=[{
            "kind": "output_repair", "stage": execution["stage"], "errorCode": error.code,
            "reason": str(error)[:300], "automatic": can_retry, "attempt": execution.get("outputRepairAttempts", 0),
        }])
        return can_retry

    def _new_execution(self, task, stage, instruction, payload, config):
        names = {"retrieve_memory", "retrieve_sources", "read_memory", "read_artifact"}
        if stage in {"respond", "draft", "critique", "verify"}:
            names |= {"search_trends", "fetch_post", "check_constraints"}
        if stage == "respond":
            names |= {"list_account_posts", "analyze_account_style", "decompose_reference"}
        if stage == "research":
            names = {"search_trends", "fetch_post", "retrieve_sources", "read_artifact"}
        role = payload.get("graphRole")
        if role in {"writer", "evaluator"}:
            names = {"retrieve_memory", "retrieve_sources", "read_memory", "read_artifact",
                     "check_constraints", "list_draft_versions"}
        if role == "topic_discovery":
            names = {"search_trends"}
        tools = self.tools.definitions(names)
        context = self.context.build(task, stage, instruction, budget=24000-len(dumps(tools).encode()),
                                     workflow=payload.get("graphContext"), token_budget=config.get("contextTokenBudget"), role=role)
        artifact = self.store.artifact(task["accountId"], task["id"], "context", context)
        execution = dict(id=new_id("execution"), taskId=task["id"], accountId=task["accountId"], stage=stage,
                         status="running", phase="model_ready", system=context["system"], messages=context["messages"], tools=tools,
                         modelAttempts=0, toolExecutions=0, outputRepairAttempts=0, rateLimitRetries=0, pendingCalls=[], toolCursor=0, toolRecords={},
                         modelFingerprint=self.model_fingerprint(config), instruction=instruction,
                         inputDraftHash=hashlib.sha256(payload["currentDraft"].encode()).hexdigest() if "currentDraft" in payload else None,
                         requestId=payload.get("requestId"), contextId=artifact["id"], createdAt=time.time())
        if "maxToolExecutions" in payload and task.get("chatTurn"):
            execution.update(graphTurnId=task["chatTurn"]["id"],
                             maxToolExecutions=max(0, min(6, int(payload["maxToolExecutions"]))))
        if role:
            execution["graphRole"] = role
        if role == "topic_discovery":
            execution["topicQueries"] = payload.get("graphContext", {}).get("topicQueries", [])
        task["executionId"] = execution["id"]
        try:
            self.store.save_execution(task, execution, events=[{"kind": "context", "contextId": artifact["id"], **context["meta"]}])
        except Exception:
            task.pop("executionId", None)
            raise
        return execution

    def _finish_execution(self, task, execution, response, *, incomplete_evaluation=False):
        text = response.get("content", "")
        finished_task, finished_execution = copy.deepcopy(task), copy.deepcopy(execution)
        artifacts = []
        if execution["stage"] in {"critique", "verify"}:
            try:
                from backend.agent.reflection import diagnose, evaluation_payload, verify
                data = ({"critiques": [], "checks": [], "new_issues": []} if incomplete_evaluation else
                        evaluation_payload(execution["stage"], text))
                draft = self.store.read_artifact(task["currentArtifactId"], task["accountId"])["content"] if task.get("currentArtifactId") else ""
                if execution["stage"] == "critique":
                    report = diagnose(task, data, draft, self.store)
                else:
                    parent = self.store.read_artifact(task["currentReportId"], task["accountId"])["content"]
                    original = self.store.read_artifact(parent["draftId"], task["accountId"])["content"]
                    report = verify(task, data, draft, parent, original, self.store)
            except (ValueError, TypeError, AttributeError):
                raise StageOutputError("反思或复核结果格式无效，请按当前阶段要求返回 JSON") from None
            if incomplete_evaluation:
                report.update(verdict="needs_review", evaluationIncomplete=True)
                report["dimensions"] = {key: "needs_review" if value in {"passed", "not_assessed"} else value
                                        for key, value in report["dimensions"].items()}
            critiques = data.get("critiques", data.get("issues", [])) if execution["stage"] == "critique" else report["issues"]
            finished_task["critiques"] = report["issues"]
            artifacts.append(dict(id=report["id"], accountId=task["accountId"], taskId=task["id"], kind="reflection_report", content=report, createdAt=time.time()))
            finished_task.setdefault("reflectionReports", []).append({"id": report["id"], "draftId": report["draftId"], "phase": report["phase"]})
            finished_task["currentReportId"] = report["id"]
            result = {"critiques": critiques, "report": report, "reportId": report["id"]}
        else:
            reply_kind = "research_brief" if execution["stage"] == "research" else "draft"
            if execution["stage"] == "respond":
                try:
                    reply = StageReply.model_validate(parse_llm_json(text))
                    reply_kind, text = reply.kind, reply.content
                    if not text.strip():
                        raise ValueError("回复正文必须为非空字符串")
                except (ValueError, TypeError, KeyError):
                    raise StageOutputError("对话回复需要 kind=answer 或 draft，以及非空字符串 content 字段", "invalid_reply_format") from None
            if not isinstance(text, str) or not text.strip():
                raise StageOutputError("模型返回空稿件，未覆盖已有版本")
            if execution.get("graphRole") == "topic_discovery" and reply_kind != "answer":
                raise StageOutputError("选题发现阶段须返回 kind=answer 的选题建议")
            if reply_kind == "draft" and execution.get("graphRole") == "writer" and EDITORIAL_PREAMBLE.search(text):
                raise StageOutputError("回复开头含修改分析或计划。仅提交读者可直接阅读的完整文章正文")
            from backend.agent.retrieval import citations_for
            try:
                citations = citations_for(text, execution, self.store, task["accountId"])
            except ValueError as exc:
                raise StageOutputError(str(exc)) from None
            artifact = dict(id=new_id("artifact"), accountId=task["accountId"], taskId=task["id"], kind=reply_kind,
                            content=text, citations=citations, stage=execution["stage"], createdAt=time.time(),
                            topic=task["topic"].partition("参考正文：")[0][:800])
            if reply_kind == "research_brief":
                artifact["sourceArtifactIds"] = list(dict.fromkeys(
                    item["artifactId"] for record in execution["toolRecords"].values() if record["name"] == "fetch_post"
                    for item in record.get("result", {}).get("items", [])
                    if item.get("artifactId") and item.get("complete")
                ))[:8]
            artifacts.append(artifact)
            if reply_kind == "draft":
                finished_task["versions"].append({"id": artifact["id"], "stage": execution["stage"], "createdAt": artifact["createdAt"]})
                finished_task["currentArtifactId"] = artifact["id"]
            result = {"text": text, "artifactId": artifact["id"], "kind": reply_kind, "citations": citations}
        result.update(taskId=task["id"], accountId=task["accountId"], executionId=execution["id"])
        finished_task.update(status="ready", lastStage=execution["stage"])
        finished_task.pop("pendingTool", None)
        finished_task.pop("pendingStage", None)
        finished_execution.update(status="completed", phase="final", finalResponse=copy.deepcopy(response), result=result)
        finished_execution.pop("retryAt", None)
        finished_execution.pop("inflightTools", None)
        events = [{"kind": "execution_completed", "stage": execution["stage"]}]
        if incomplete_evaluation:
            events.append({"kind": "evaluation_incomplete", "stage": execution["stage"]})
        if execution.get("recoveredSavedOutput"):
            events.append({"kind": "saved_output_recovered", "stage": execution["stage"]})
        persist_stage_result(self.store, finished_task, finished_execution, artifacts, events)
        return result

    def _version(self, task, content, stage):
        if not isinstance(content, str) or not content.strip():
            raise ValueError("稿件内容不能为空")
        artifact = self.store.artifact(task["accountId"], task["id"], "draft", content, stage=stage)
        task["versions"].append({"id": artifact["id"], "stage": stage, "createdAt": artifact["createdAt"]})
        task["currentArtifactId"] = artifact["id"]
        return artifact

    def one_shot(self, payload):
        stage = payload.get("stage", "chat")
        # Existing analysis modules also pass through the same context builder.
        task = {"id": new_id("analysis"), "accountId": payload.get("accountId", "analysis"), "profile": payload.get("profile", {}),
                "topic": "", "constraints": [], "sources": payload.get("sources", [])}
        context = self.context.build(task, stage, payload.get("prompt", ""), budget=64000)
        context["system"] += "\n" + payload.get("system", "")
        context["meta"]["inputBytes"] = len((context["system"] + dumps(context["messages"])).encode("utf-8"))
        if context["meta"]["inputBytes"] > 64000:
            raise ValueError("分析输入超过上下文预算，请减少样本或分批分析")
        context_artifact = self.store.artifact(task["accountId"], task["id"], "context", context)
        self.store.event(task["id"], "context", contextId=context_artifact["id"], **context["meta"])
        started = time.perf_counter()
        response = self.model(payload.get("config", {}), context["system"], context["messages"])
        self.store.event(task["id"], "model", stage=stage, tokens=token_usage(response.get("usage") or {}),
                         durationMs=round((time.perf_counter() - started) * 1000, 2), round=0)
        return {"text": response["content"], "context": context["meta"]}

    def feedback(self, payload):
        task_id = payload["taskId"]
        feedback = str(payload.get("feedback", "")).strip()
        if len(feedback) > 8000:
            raise ValueError("反馈须在 8000 字以内")
        with self._lock("graph:" + task_id), self._lock(task_id):
            task = self.store.get_task(task_id)
            artifact = self.store.read_artifact(payload.get("artifactId") or task["currentArtifactId"], task["accountId"])
            if artifact.get("taskId") != task_id or artifact.get("kind") != "draft":
                raise ValueError("只能接受当前任务的稿件版本")
            from backend.agent.graph import AgentGraph
            return AgentGraph(self).confirm(task, artifact, feedback)

    def record_acceptance(self, task, artifact, feedback=""):
        account_id = task["accountId"]
        if feedback:
            outcome = self.store.memory.from_feedback(account_id, feedback, task["id"])
            if outcome["operation"] != "NOOP":
                self.store.event(task["id"], "memory_update", operation=outcome["operation"], memoryId=outcome.get("id"))
        existing = self.store.active_episode(account_id, artifact["id"])
        if existing:
            return existing
        episode = {"topic": artifact.get("topic", task["topic"])[:800], "artifactId": artifact["id"],
                   "excerpt": artifact["content"][:1800]}
        if feedback:
            episode["feedback"] = feedback[:1500]
        if artifact.get("stage") in {"respond", "refine", "polish"}:
            episode["writingInstruction"] = artifact.get("topic", "")[:600]
        memory = self.store.put_memory(account_id, dumps(episode), key=artifact["id"], kind="episode", task_id=task["id"])
        self.store.event(task["id"], "accepted", artifactId=artifact["id"], memoryId=memory["id"])
        return memory
