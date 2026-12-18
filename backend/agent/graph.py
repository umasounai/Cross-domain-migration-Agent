"""LangGraph orchestration over the existing versioned creation stages."""
import hashlib
import logging
import sqlite3
import time
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Literal

from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field
from typing_extensions import TypedDict

from backend.agent.workspace_store import WorkspaceStore
from backend.agent.tools import invoke_tool
from backend.agent.editorial import topic_queries
from backend.agent.routing import decide_turn


LOGGER = logging.getLogger(__name__)
MAX_REVISIONS = 2
MAX_TURN_TOOLS = 12
STAGES = {"respond": "respond", "review": "critique", "revise": "polish", "verify": "verify", "research": "research"}
PHASE_NODES = {"respond": "writer", "review": "evaluator", "revise": "revision", "verify": "verify", "research": "research"}


class ReviewDecision(BaseModel):
    action: Literal["confirm", "revise"]
    turn_id: str = ""
    feedback: str = Field(default="", max_length=8000)


class GraphState(TypedDict, total=False):
    task_id: str
    conversation_id: str
    turn_id: str
    plan: dict
    phase: str
    reply_id: str | None
    reply_kind: str | None
    report_id: str | None
    revisions: int
    paused: dict | None
    decision: dict
    persona_ids: list[str]
    structure_id: str | None
    research_id: str | None
    context: dict
    outline: dict | None
    repair_targets: list[str]


@dataclass
class RunContext:
    model_config: dict
    restart: bool = False
    resolution: dict | None = None


class AgentGraph:
    def __init__(self, runtime):
        self.runtime = runtime
        self.store = runtime.store
        self.data = WorkspaceStore(self.store)
        graph = StateGraph(GraphState, context_schema=RunContext)
        graph.add_node("supervisor", self.traced("supervisor", self.supervise))
        graph.add_node("persona", self.traced("persona", self.persona))
        graph.add_node("structure", self.traced("structure", self.structure))
        graph.add_node("external_structure", self.traced("external_structure", self.structure))
        graph.add_node("context_builder", self.traced("context_builder", self.build_context))
        graph.add_node("outline", self.traced("outline", self.outline))
        graph.add_node("research", self.traced("research", self.stage_node("research")))
        graph.add_node("research_answer", self.traced("research_answer", self.stage_node("respond")))
        for name, phase in (("writer", "respond"), ("evaluator", "review"), ("revision", "revise"), ("verify", "verify")):
            graph.add_node(name, self.traced(name, self.stage_node(phase)))
        for name in ("writer", "research_answer", "evaluator", "revision", "verify"):
            graph.add_conditional_edges(name, self.after_stage,
                                        {"tool_review": "tool_review", "evaluator": "evaluator",
                                         "reflect": "reflect", "verify": "verify", "publish": "publish"})
        for name in ("persona", "structure", "research"):
            graph.add_edge(name, "context_builder")
        graph.add_edge("external_structure", "context_builder")
        graph.add_conditional_edges("context_builder", self.after_context, {
            "tool_review": "tool_review", "external_structure": "external_structure", "outline": "outline",
            "writer": "writer", "revision": "revision", "research_answer": "research_answer",
        })
        graph.add_conditional_edges("outline", lambda s: "revision" if s.get("repair_targets") else "writer",
                                    ["revision", "writer"])
        graph.add_node("reflect", self.traced("reflect", self.reflect))
        graph.add_conditional_edges("reflect", self.select_preparation,
                                    ["research", "structure", "persona", "context_builder"])
        graph.add_node("tool_review", self.tool_review)
        graph.add_conditional_edges("tool_review", self.resume_node, [*PHASE_NODES.values(), "research_answer"])
        graph.add_node("publish", self.traced("publish", self.publish))
        graph.add_node("human_review", self.human_review)
        graph.add_node("memory_update", self.traced("memory_update", self.memory_update))
        graph.add_edge(START, "supervisor")
        graph.add_conditional_edges("supervisor", self.first_nodes,
                                    [*PHASE_NODES.values(), "persona", "structure", "context_builder"])
        graph.add_conditional_edges("publish", lambda s: s["reply_kind"], {"draft": "human_review", "answer": END})
        graph.add_conditional_edges("human_review", lambda s: s["decision"]["action"], {
            "confirm": "memory_update", "revise": "supervisor",
        })
        graph.add_edge("memory_update", END)
        self.builder = graph

    def traced(self, name: str, func: Callable):
        def node(state: GraphState, runtime: Runtime[RunContext]):
            started = time.perf_counter()
            status = "completed"
            try:
                result = func(state, runtime)
                if result.get("paused"):
                    status = "waiting"
                return result
            except Exception:
                status = "failed"
                raise
            finally:
                duration = round((time.perf_counter() - started) * 1000, 2)
                try:
                    self.store.event(state["task_id"], "graph_node", node=name, turnId=state["turn_id"],
                                     status=status, durationMs=duration)
                except Exception:
                    LOGGER.exception("Could not record graph node timing")
        return node

    def supervise(self, state, runtime):
        task = self.store.get_task(state["task_id"])
        turn = task["chatTurn"]
        plan = self.route_turn(task, runtime.context.model_config)
        return {"plan": plan, "phase": turn["phase"],
                "revisions": int(turn["phase"] in {"revise", "verify"}), "paused": None,
                "reply_id": turn.get("reply", {}).get("artifactId"), "reply_kind": turn.get("reply", {}).get("kind"),
                "report_id": turn.get("reportId"), "context": {}, "outline": None, "repair_targets": [],
                "persona_ids": [], "structure_id": None, "research_id": None}

    def route_turn(self, task, config):
        turn = task["chatTurn"]
        if "route" in turn:
            return turn["route"]
        draft_id = turn.get("priorArtifactId") or task.get("currentArtifactId")
        draft = self.store.read_artifact(draft_id, task["accountId"])["content"] if draft_id else None
        started = time.perf_counter()
        plan, usage = decide_turn(self.runtime.model, config, turn["input"], task.get("conversationHistory", []), draft)
        turn["route"] = plan
        self.store.save_task(task)
        self.store.event(task["id"], "route", turnId=turn["id"], intent=plan["intent"],
                         research=plan["research"], modelUsage=usage,
                         durationMs=round((time.perf_counter() - started) * 1000, 2))
        return plan

    def first_nodes(self, state):
        if state["phase"] != "respond":
            return PHASE_NODES[state["phase"]]
        return self.select_preparation(state)

    @staticmethod
    def select_preparation(state):
        plan = state["plan"]
        targets = state.get("repair_targets", [])
        if targets:
            nodes = ["persona"] if {"preference", "style"}.intersection(targets) else []
        else:
            creative = plan["intent"] in {"draft", "revise"}
            nodes = ["persona"] if creative else []
            if creative and plan["research"]:
                nodes.append("research")
            if plan["inline_reference"]:
                nodes.append("structure")
        return list(dict.fromkeys(nodes)) or ["context_builder"]

    def persona(self, state, runtime):
        task = self.store.get_task(state["task_id"])
        query = state["plan"].get("query") or task["currentRequest"].partition("参考正文：")[0]
        if "preference" in state.get("repair_targets", []) or "style" in state.get("repair_targets", []):
            query += " " + " ".join(issue["action"] for issue in task["critiques"]
                                    if issue["dimension"] in {"preference", "style"} and issue["status"] != "resolved")
        items = self.store.memory_index(task["accountId"], query, limit=8)
        return {"persona_ids": [item["id"] for item in items]}

    def structure(self, state, runtime):
        task = self.store.get_task(state["task_id"])
        text = task["currentRequest"].partition("参考正文：")[2].strip()
        if not text:
            url = state["plan"]["reference_url"]
            source = next((item for item in reversed(task.get("sources", []))
                           if url in (item.get("url"), item.get("requestedUrl")) and item.get("complete") and item.get("id")), None)
            if source:
                material = self.store.read_artifact(source["id"], task["accountId"])["content"]
                text = material.get("content", "") if isinstance(material, dict) else material
        if not text:
            return {"structure_id": ""}
        from backend.agent.analysis import AnalysisOutputError
        try:
            result = invoke_tool(self.runtime.tools, "decompose_reference", {"text": text[:12000]},
                                 task["accountId"], runtime.context.model_config, task["id"])
        except AnalysisOutputError:
            return {"structure_id": ""}
        return {"structure_id": result["artifactId"]}

    def build_context(self, state, runtime):
        if state.get("paused"):
            return {}
        task = self.store.get_task(state["task_id"])
        changed = False
        additions = {"personaIds": state.get("persona_ids") or [], "repairTargets": state.get("repair_targets", [])}
        if state["plan"].get("query"):
            additions["resolvedQuery"] = state["plan"]["query"]
        if state.get("structure_id"):
            artifact = self.store.read_artifact(state["structure_id"], task["accountId"])
            task["skeleton"] = artifact["content"]
            if artifact["id"] not in task.setdefault("referenceAnalyses", []):
                task["referenceAnalyses"].append(artifact["id"])
                changed = True
        if state.get("research_id"):
            from backend.agent.retrieval import attach_citations
            brief = self.store.read_artifact(state["research_id"], task["accountId"])
            additions["researchBrief"] = brief["content"][:1800]
            chunks = self.store.opening_source_chunks(task["accountId"], brief.get("sourceArtifactIds", []))
            size = len(task["sources"])
            attach_citations(task, chunks)
            changed |= len(task["sources"]) > size
        if changed:
            self.store.save_task(task)
        return {"context": additions}

    @staticmethod
    def after_context(state):
        if state.get("paused"):
            return "tool_review"
        plan = state["plan"]
        targets = state.get("repair_targets", [])
        if state.get("structure_id") is None and plan["reference_url"] and state.get("research_id"):
            return "external_structure"
        if "structure" in targets or (not targets and plan["intent"] == "draft"):
            return "outline"
        if targets:
            return "revision"
        return "research_answer" if plan["intent"] in {"research", "topics"} else "writer"

    def outline(self, state, runtime):
        from backend.agent.context import plan_outline
        task = self.store.get_task(state["task_id"])
        return {"outline": plan_outline(task, regenerate="structure" in state.get("repair_targets", []))}

    def reflect(self, state, runtime):
        task = self.store.get_task(state["task_id"])
        issues = [issue for issue in task["critiques"] if
                  issue["anchored"] and issue["basisLinked"] and issue["status"] != "resolved"]
        return {"repair_targets": sorted({issue["dimension"] for issue in issues})}

    def stage_node(self, phase):
        def run(state, runtime):
            task = self.store.get_task(state["task_id"])
            turn = task["chatTurn"]
            context = runtime.context
            # Reuse the old request keys for in-flight conversations after upgrade.
            revision = state.get("revisions", 0)
            phase_key = f"{phase}-r{revision}" if ((phase in {"revise", "verify"} and revision > 1) or
                                                   (phase == "research" and revision)) else phase
            attempts = turn.setdefault("phaseAttempts", {})
            if context.restart:
                attempts[phase_key] = attempts.get(phase_key, 0) + 1
                self.store.save_task(task)
            suffix = attempts.get(phase_key, 0)
            request_id = turn["id"] + ":" + phase_key + (":" + str(suffix) if suffix else "")
            args = {"taskId": task["id"], "stage": STAGES[phase], "config": context.model_config, "requestId": request_id,
                    "maxToolExecutions": max(0, MAX_TURN_TOOLS - self.store.turn_tool_count(task["id"], turn["id"])),
                    "graphContext": {**state.get("context", {}), "outline": state.get("outline")}}
            if suffix and not self.store.execution_for_request(task["id"], request_id):
                args["restart"] = True
            if phase == "respond":
                args["instruction"] = turn["input"]
                plan = state["plan"]
                if plan["intent"] in {"draft", "revise"}:
                    args["graphRole"] = "writer"
                elif plan["intent"] == "topics":
                    args["graphRole"] = "topic_discovery"
                    args["graphContext"]["topicQueries"] = topic_queries(task.get("profile", {}), plan.get("query") or turn["input"])
            elif phase in {"review", "verify", "revise"}:
                args["graphRole"] = "writer" if phase == "revise" else "evaluator"
                existing = self.store.execution_for_request(task["id"], request_id)
                if existing and existing["status"] != "completed" and not self.runtime.has_cached_evaluation(existing) and any(
                        tool["name"] in {"search_trends", "fetch_post"} for tool in existing["tools"]):
                    attempts[phase_key] = suffix + 1
                    self.store.save_task(task)
                    args.update(requestId=turn["id"] + ":" + phase_key + ":" + str(suffix + 1), restart=True)
            elif phase == "research":
                query = turn["input"].partition("参考正文：")[0]
                if revision:
                    # Old graph checkpoints could still be queued for post-draft research.
                    execution_id = task.get("executionId")
                    if execution_id:
                        prior = self.store.get_execution(execution_id, task["id"])
                        if prior["stage"] == "research" and prior["status"] not in {"completed", "superseded"}:
                            prior["status"] = "superseded"
                            task.update(status="ready")
                            task.pop("pendingTool", None)
                            task.pop("pendingStage", None)
                            self.store.save_execution(task, prior, events=[{"kind": "post_draft_research_superseded"}])
                    return {"paused": None}
                args["instruction"] = query[:6000]
                args["graphRole"] = "research"
                if state["plan"].get("query"):
                    args["graphContext"]["resolvedQuery"] = state["plan"]["query"]
            if context.resolution and not args.get("restart"):
                args["resolution"] = context.resolution
            context.restart, context.resolution = False, None
            result = self.runtime.stage(args)
            if result.get("status") in {"needs_human", "needs_tool_resolution"}:
                return {"phase": phase, "paused": result}
            if phase == "research":
                return {"research_id": result["artifactId"], "paused": None}
            task = self.store.get_task(task["id"])
            turn = task["chatTurn"]
            update = {"paused": None}
            if phase in {"respond", "revise"}:
                turn["reply"] = result
                update.update(reply_id=result["artifactId"], reply_kind=result["kind"])
                next_phase = ("review" if result["kind"] == "draft" else "publish") if phase == "respond" else "verify"
            else:
                turn["reportId"] = result["reportId"]
                update["report_id"] = result["reportId"]
                actionable = any(issue["anchored"] and issue["basisLinked"] and issue["status"] != "resolved"
                                 for issue in result["report"]["issues"])
                next_phase = "revise" if actionable and revision < MAX_REVISIONS else "publish"
                if next_phase == "revise":
                    update["revisions"] = revision + 1
            # Keep the public task projection used by the chat UI. Request keys
            # make replay after this write safe if the graph checkpoint lags.
            turn["phase"] = next_phase if next_phase != "publish" else phase
            self.store.save_task(task)
            return {**update, "phase": next_phase}
        return run

    @staticmethod
    def after_stage(state):
        if state.get("paused"):
            return "tool_review"
        return {"review": "evaluator", "revise": "reflect", "verify": "verify", "publish": "publish"}[state["phase"]]

    @staticmethod
    def resume_node(state):
        if state["phase"] == "respond" and state["plan"]["intent"] in {"research", "topics"}:
            return "research_answer"
        return PHASE_NODES[state["phase"]]

    @staticmethod
    def tool_review(state: GraphState, runtime: Runtime[RunContext]):
        interrupt(state["paused"])
        return {"paused": None}

    def publish(self, state, runtime):
        task = self.store.get_task(state["task_id"])
        turn = task["chatTurn"]
        if turn["phase"] != "done":
            self.data.finish_turn(state["conversation_id"], task, turn["reply"]["text"], state["reply_id"], state.get("report_id"))
        if state["reply_kind"] == "draft":
            self.store.bind_graph_review(task["id"], state["reply_id"], turn["graphThreadId"])
        return {}

    @staticmethod
    def human_review(state: GraphState, runtime: Runtime[RunContext]):
        decision = ReviewDecision.model_validate(interrupt({
            "kind": "draft_review", "artifactId": state["reply_id"], "reportId": state.get("report_id"),
        }))
        return {"decision": decision.model_dump(), **({"turn_id": decision.turn_id} if decision.action == "revise" else {})}

    def memory_update(self, state, runtime):
        task = self.store.get_task(state["task_id"])
        artifact = self.store.read_artifact(state["reply_id"], task["accountId"])
        self.runtime.record_acceptance(task, artifact, state["decision"].get("feedback", ""))
        return {}

    def _compile(self, saver):
        return self.builder.compile(checkpointer=saver)

    @contextmanager
    def _saver(self):
        connection = sqlite3.connect(self.store.path, timeout=15, check_same_thread=False)
        try:
            yield SqliteSaver(connection, serde=JsonPlusSerializer(allowed_msgpack_modules=[]))
        finally:
            connection.close()

    @staticmethod
    def config(thread_id):
        return {"configurable": {"thread_id": thread_id}, "recursion_limit": 80}

    def run(self, conversation, task, payload):
        with self.runtime._lock("graph:" + task["id"]), self._saver() as saver:
            workflow = self._compile(saver)
            turn = task["chatTurn"]
            request = turn["id"]
            thread = turn.get("graphThreadId")
            if not thread and turn["phase"] != "done":
                prior = turn.get("priorArtifactId")
                if self.route_turn(task, payload.get("config", {}))["intent"] == "revise" and prior:
                    candidate = self.store.graph_review(task["id"], prior)
                    if candidate:
                        saved = self.open_review(workflow, self.config(candidate), prior)
                        if saved.next == ("human_review",) and saved.values.get("reply_id") == prior:
                            thread = candidate
                if not thread:
                    thread = task["id"] + ":" + hashlib.sha256(request.encode()).hexdigest()
                turn["graphThreadId"] = thread
                self.store.save_task(task)
            if turn["phase"] == "done":
                if thread:
                    self.open_review(workflow, self.config(thread), turn["reply"]["artifactId"])
                return {"message": self._message(conversation["id"], turn)}
            config = self.config(thread)
            snapshot = workflow.get_state(config)
            if not snapshot.values:
                arg = {"task_id": task["id"], "conversation_id": conversation["id"], "turn_id": request}
            elif snapshot.values["turn_id"] != request:
                arg = Command(resume={"action": "revise", "turn_id": request})
            elif snapshot.interrupts:
                arg = Command(resume={"action": "continue"})
            else:
                arg = None
            result = workflow.invoke(arg, config=config, context=RunContext(
                payload.get("config", {}), bool(payload.get("restart")), payload.get("resolution"),
            ))
            if result.get("paused"):
                return result["paused"]
            turn = self.store.get_task(task["id"])["chatTurn"]
            return {"message": self._message(conversation["id"], turn)}

    def confirm(self, task, artifact, feedback=""):
        thread = self.store.graph_review(task["id"], artifact["id"])
        if thread:
            with self._saver() as saver:
                workflow = self._compile(saver)
                config = self.config(thread)
                snapshot = self.open_review(workflow, config, artifact["id"])
                if snapshot.values.get("reply_id") == artifact["id"]:
                    if snapshot.next == ("human_review",):
                        decision = ReviewDecision(action="confirm", feedback=feedback).model_dump()
                        workflow.invoke(Command(resume=decision), config=config, context=RunContext({}))
                    elif "memory_update" in snapshot.next:
                        workflow.invoke(None, config=config, context=RunContext({}))
        return self.runtime.record_acceptance(task, artifact, feedback)

    @staticmethod
    def open_review(workflow, config, artifact_id):
        snapshot = workflow.get_state(config)
        if snapshot.values.get("reply_id") == artifact_id and snapshot.next in {("publish",), ("human_review",)} and not snapshot.interrupts:
            workflow.invoke(None, config=config, context=RunContext({}))
            return workflow.get_state(config)
        return snapshot

    def _message(self, conversation_id, turn):
        return next(m for m in self.data.messages(conversation_id) if m["id"] == turn["assistantMessageId"])
