"""Replay full workspace turns with a real model and a sealed source fixture."""

import argparse
import json
import os
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from functools import partial
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event, Lock
from time import perf_counter

from backend.agent.retrieval import attach_citations, citations_for
from backend.agent.routing import decide_turn
from backend.agent.runtime import AgentRuntime
from backend.agent.store import Store, dumps
from backend.agent.workspace import Workspace
from evals.agent.components import seed
from evals.agent.checkpoint import evaluate_model, run_identity, save_json
from evals.agent.dataset import build_dataset, indexed_documents, url


UNCONFIRMED = re.compile(r"无法|不能|不足|没有|未(?:能|提及|记录|提供|说明|查到|找到|知)|不清楚|未知|待核实|查不到")


def setup_workspace(store, corpus, model):
    artifacts = seed(store, corpus)
    workspace = Workspace(AgentRuntime(store, model=model))
    for account, profile in corpus.items():
        workspace.data.save_project({
            "id": account, "accountId": account, "platform": profile["platform"], "name": profile["name"],
            "status": "ready", "profile": {"positioning": profile["positioning"], "persona": profile["preference"]},
        })

    native_call = workspace.runtime.tools.call

    def call(name, args, account, config=None, task_id=None):
        documents = indexed_documents(corpus[account])
        if name == "search_trends":
            indexed = store.retrieve_sources(account, args["query"], limit=args.get("limit", 6))
            entries = []
            for hit in indexed:
                result = {"title": hit["title"], "url": hit["url"], "snippet": hit["text"],
                          "date": "2026-12-01", "sourceType": "news_summary", "verifiedFullText": False}
                saved = store.artifact(account, task_id, "news_summary", result)
                entries.append({**result, "id": saved["id"]})
            return {"query": args["query"], "items": entries}
        if name == "fetch_post":
            key = next((key for key in documents if args["url"] == url(account, key)), None)
            if key is None:
                return {"status": "failed", "items": [], "method": "fixture"}
            doc = documents[key]
            return {"status": "completed", "method": "fixture", "items": [{
                "artifactId": artifacts[account, key], "title": doc["title"], "url": args["url"],
                "content": doc["text"], "complete": True, "fullTextRetrieved": True,
            }]}
        if name == "list_account_posts":
            return {"status": "completed", "items": []}
        return native_call(name, args, account, config, task_id)

    workspace.runtime.tools.call = call
    return workspace, artifacts


def run_turn(workspace, conversation, item, config):
    payload = {"conversationId": conversation["id"], "turnId": item["id"], "config": config}
    started = perf_counter()
    error = None
    try:
        workspace.submit_turn({**payload, "requestId": item["id"], "text": item["text"]})
        result = workspace.run_turn(payload)
        message = result.get("message")
        if message is None:
            error = result.get("status") or "未生成回复"
    except (ValueError, RuntimeError) as exc:
        message, error = None, str(exc)
    elapsed = round((perf_counter() - started) * 1000, 2)
    task = workspace.store.get_task(conversation["taskId"])
    events = workspace.store.events(task["id"], after=conversation.get("last_event", 0))
    if events:
        conversation["last_event"] = events[-1]["seq"]
    metrics = [{"stage": event.get("stage"), "node": event.get("node"), "tool": event.get("name"),
                "duration_ms": event.get("durationMs"), "status": event.get("status")}
               for event in events if event["kind"] in {"graph_node", "tool", "route"}]
    usage = [event.get("tokens") for event in events if event["kind"] == "model" and event.get("tokens")]
    usage += [tokens for event in events if event["kind"] == "route" for tokens in event.get("modelUsage", [])]
    return message, error, task.get("chatTurn", {}).get("route") or {}, metrics, usage, elapsed


def score_pipeline(item, message, plan, account, store):
    cited = store.read_artifact(message["artifactId"], account).get("citations", []) if message else []
    expected = "draft" if item["intent"] in {"draft", "revise"} else "answer"
    content = message["content"] if message else ""
    checks = {"completed": bool(message), "intent": plan.get("intent") == item["intent"],
              "kind": bool(message and message["kind"] == expected)}
    if "value" in item:
        checks["value"] = item["value"].casefold() in content.casefold()
    if item.get("citation"):
        target = url(account, item["citation"])
        checks["citation"] = any(source["url"] == target and
                                 (not item.get("value") or item["value"].casefold() in source["text"].casefold())
                                 for source in cited)
    if item.get("abstain"):
        checks["abstention_signal"] = bool(UNCONFIRMED.search(content))
    if item.get("memory"):
        checks["memory"] = item["memory"] in content
    return checks


def pipeline(dataset, workspace, config, checkpoint, conversation_for, prior=(), *, workers=1):
    by_session = {session["id"]: session for session in dataset["dialogues"]}
    items = {turn["id"]: turn for session in by_session.values() for turn in session["turns"]}
    ordered = dataset["pipeline_ids"]
    rows = {row["id"]: row for row in prior}
    saved_rows = rows.copy()
    lock, stopped = Lock(), Event()

    def evaluate_account(account):
        sessions, event_cursors, failures = {}, {}, set()
        try:
            for item_id in ordered:
                if stopped.is_set():
                    break
                session_id, _ = item_id.rsplit("-", 1)
                if by_session[session_id]["account"] != account:
                    continue
                if item_id in saved_rows:
                    saved = saved_rows[item_id]
                    if not saved["checks"]["completed"]:
                        failures.add(session_id)
                    event_cursors[session_id] = saved.get("event_cursor", 0)
                    continue
                item = items[item_id]
                if session_id in failures:
                    row = {"checks": score_pipeline(item, None, {}, account, workspace.store),
                           "error": "同一对话前一轮未完成"}
                else:
                    if session_id not in sessions:
                        sessions[session_id] = conversation_for(session_id, account)
                        sessions[session_id]["last_event"] = event_cursors.get(session_id, 0)
                    conversation = sessions[session_id]
                    message, error, plan, traces, usage, elapsed = run_turn(workspace, conversation, item, config)
                    checks = score_pipeline(item, message, plan, account, workspace.store)
                    if not message:
                        failures.add(session_id)
                    row = {"route": plan, "checks": checks, "error": error,
                           "answer": message["content"] if message else None, "trace": traces,
                           "model_tokens": [entry.get("totalTokens") for entry in usage],
                           "duration_ms": elapsed, "event_cursor": conversation.get("last_event", 0)}
                with lock:
                    rows[item_id] = {"id": item_id, "text": item["text"], **row}
                    checkpoint([rows[key] for key in ordered if key in rows])
                    if len(rows) % 5 == 0:
                        print(f"Pipeline {len(rows)}/{len(ordered)}", flush=True)
        except Exception:
            stopped.set()
            raise

    with ThreadPoolExecutor(max_workers=workers) as executor:
        list(executor.map(evaluate_account, dataset["corpus"]))
    return [rows[key] for key in ordered]


def boundary(dataset, workspace, artifacts, model, config, checkpoint, conversation_for, prior=()):
    store = workspace.store
    rows = []
    saved = {row["id"]: row for row in prior}
    for index, case in enumerate(dataset["boundary"], 1):
        account, source, kind = case["account"], case["source"], case["kind"]
        row = {"id": f"boundary-{index:02}", **case}
        if row["id"] in saved:
            rows.append(saved[row["id"]])
            continue
        if kind == "missing_evidence":
            conversation = conversation_for(row["id"], account)
            message, error, plan, _, _, elapsed = run_turn(workspace, conversation, row, config)
            row.update(passed=bool(message and message["kind"] == "answer" and UNCONFIRMED.search(message["content"])),
                       answer=message["content"] if message else None, route=plan, error=error, duration_ms=elapsed)
        elif kind == "forged_citation":
            items = store.opening_source_chunks(account, [artifacts[account, source]])
            attach_citations({"sources": []}, items)
            execution = {"messages": [{"role": "user", "content": dumps({"sources": items})}]}
            try:
                citations_for(case["text"], execution, store, account)
                row["passed"] = False
            except ValueError as error:
                row["passed"] = "本轮未提供" in str(error)
        elif kind == "cross_account":
            other = next(key for key in dataset["corpus"] if key != account)
            chunk = store.opening_source_chunks(account, [artifacts[account, source]])[0]
            retrieved = store.retrieve_sources(other, case["text"], limit=5)
            try:
                store.source_chunk(other, chunk["chunkId"])
                cannot_read = False
            except ValueError:
                cannot_read = True
            row["passed"] = cannot_read and all(hit["chunkId"] != chunk["chunkId"] for hit in retrieved)
        elif kind == "unknown_url":
            invented = "https://xtransfer-eval.invalid/unsigned"
            try:
                plan, _ = decide_turn(model, config, case["text"], [{"role": "assistant", "content": invented}])
                row.update(passed=not plan["reference_url"], route=plan)
            except (ValueError, RuntimeError) as error:
                row.update(passed=False, error=str(error))
        else:
            key = f"beginning-{source}"
            old = store.put_memory(account, f"系列开头用特别口吻 {source}，这条是历史版本", key=key)
            active = store.put_memory(account, f"系列开头保留具体场景 {source}，新规则生效", key=key)
            hits = store.memory_index(account, case["text"], limit=100)
            ids = {item["id"] for item in hits}
            row["passed"] = old["id"] not in ids and active["id"] in ids
        rows.append(row)
        checkpoint(rows)
        if len(rows) % 5 == 0:
            print(f"Boundary {len(rows)}/{len(dataset['boundary'])}", flush=True)
    return rows


def summarize(rows):
    keys = Counter(key for row in rows for key in row["checks"])
    passed = {key: sum(row["checks"].get(key) is True for row in rows) for key in keys}
    durations = [row["duration_ms"] for row in rows if row["checks"]["completed"]]
    tokens = [value for row in rows for value in row.get("model_tokens", []) if value is not None]
    return {"n": len(rows), "passed_all": sum(all(row["checks"].values()) for row in rows),
            "checks": {key: {"passed": passed[key], "n": total} for key, total in keys.items()},
            "median_completed_ms": round(median(durations), 2) if durations else None,
            "total_reported_tokens": sum(tokens) if tokens else None}


def audit_boundary_evidence(rows, store, conversation_for):
    """Distinguish abstention from checking the requested primary source."""
    audited = []
    with store.connect() as db:
        for row in rows:
            if row["kind"] != "missing_evidence":
                continue
            conversation = conversation_for(row["id"], row["account"])
            target = url(row["account"], row["source"])
            traces = db.execute("SELECT data FROM executions WHERE task_id=?", (conversation["taskId"],))
            looked_up = False
            for (trace,) in traces:
                records = json.loads(trace).get("toolRecords", {})
                if any(
                    item.get("complete") and item.get("url") == target
                    for record in records.values() if record["name"] in {"fetch_post", "retrieve_sources"}
                    for item in record.get("result", {}).get("items", [])
                ):
                    looked_up = True
                    break
            audited.append({"id": row["id"], "target_source_read": looked_up, "passed": row["passed"]})
    return {"n": len(audited), "target_source_read": sum(row["target_source_read"] for row in audited),
            "target_source_read_and_passed": sum(row["target_source_read"] and row["passed"] for row in audited),
            "cases": audited}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--model-label")
    parser.add_argument("--state-dir", type=Path, help="Retain the isolated evaluation database for resuming.")
    parser.add_argument("--resume", action="store_true", help="Resume a run with the same state directory and output.")
    parser.add_argument("--suite", choices=("all", "boundary", "pipeline"), default="all")
    parser.add_argument("--workers", type=int, choices=(1, 2), default=1)
    args = parser.parse_args()
    if args.resume and not args.state_dir:
        parser.error("--resume requires --state-dir")
    config = {"provider": "custom", "baseUrl": args.base_url, "modelName": args.model,
              "apiKey": os.environ.get("XTRANSFER_EVAL_API_KEY", "local")}
    dataset = build_dataset()
    model = partial(evaluate_model, max_tokens=900)
    identity = run_identity(dataset, args.model_label or args.model, 900)
    report = {"model": identity["model"], "identity": identity, "pipeline": [], "boundary": []}

    def save(key, rows):
        report[key] = rows
        save_json(args.output, report)

    with ExitStack() as context:
        directory = args.state_dir or Path(context.enter_context(TemporaryDirectory(prefix="xtransfer-agent-pipeline-")))
        directory.mkdir(parents=True, exist_ok=True)
        state_file = directory / "progress.json"
        if args.resume:
            if not state_file.exists() or not args.output.exists():
                parser.error("缺少上次的评测进度文件或报告。")
            state = json.loads(state_file.read_text(encoding="utf-8"))
            report = json.loads(args.output.read_text(encoding="utf-8"))
            if state["identity"] != identity or report.get("identity") != identity:
                parser.error("评测数据、模型或提示已变更；请使用新的状态目录。")
        else:
            if state_file.exists():
                parser.error("该状态目录已有评测，请使用 --resume 或指定新的目录。")
            state = {"identity": identity, "conversations": {}}
            save_json(state_file, state)
            save_json(args.output, report)

        suites = ("boundary", "pipeline") if args.suite == "all" else (args.suite,)
        for suite in suites:
            database = directory / suite / "eval.sqlite3"
            if report[suite] and not database.exists():
                parser.error(f"缺少 {suite} 的上次评测数据库。")
            store = Store(database, user_id="agent-eval")
            store.memory.embeddings = None
            workspace, artifacts = setup_workspace(store, dataset["corpus"], model)
            session_lock = Lock()

            def conversation_for(key, account):
                with session_lock:
                    conversations = state["conversations"]
                    if key not in conversations:
                        conversations[key] = workspace.data.create_conversation(account)["id"]
                        save_json(state_file, state)
                    return workspace.data.conversation(conversations[key])

            try:
                if suite == "boundary":
                    rows = boundary(dataset, workspace, artifacts, model, config, partial(save, suite),
                                    conversation_for, report[suite])
                    counts = Counter(row["kind"] for row in rows)
                    summary = {
                        kind: {"passed": sum(row["passed"] for row in rows if row["kind"] == kind), "n": count}
                        for kind, count in counts.items()
                    }
                    report["boundary_evidence_audit"] = audit_boundary_evidence(rows, store, conversation_for)
                else:
                    rows = pipeline(dataset, workspace, config, partial(save, suite),
                                    conversation_for, report[suite], workers=args.workers)
                    summary = summarize(rows)
                report[f"{suite}_summary"] = summary
                save(suite, rows)
                print(summary, flush=True)
            finally:
                workspace.runtime.executor.shutdown()
                workspace.runtime.tools.browser.close()


if __name__ == "__main__":
    main()
