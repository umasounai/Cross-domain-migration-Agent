"""Evaluate routing and raw source retrieval independently of generation."""

import json
from collections import Counter
from functools import partial
from pathlib import Path
from statistics import mean, median
from tempfile import TemporaryDirectory
from time import perf_counter

from backend.agent.routing import decide_turn
from backend.agent.store import Store
from evals.agent.baseline import classify
from evals.agent.checkpoint import evaluate_model, run_identity, save_json
from evals.agent.dataset import build_dataset, indexed_documents, url


def seed(store, corpus):
    artifacts = {}
    for account, profile in corpus.items():
        store.account({"platform": profile["platform"], "positioning": profile["positioning"]}, account)
        for key, source in indexed_documents(profile).items():
            artifact = store.add_source(account, source["text"], source["title"], url(account, key))
            artifacts[account, key] = artifact["id"]
    return artifacts


def routing(dataset, model, config, *, emit=None, completed=()):
    rows = []
    saved = {row["id"]: row for row in completed}
    intent_ids = set(dataset["intent_ids"])
    for session in dataset["dialogues"]:
        history, draft = [], None
        for item in session["turns"]:
            if item["id"] in intent_ids:
                if item["id"] in saved:
                    rows.append(saved[item["id"]])
                else:
                    started = perf_counter()
                    try:
                        candidate, usage = decide_turn(model, config, item["text"], history, draft)
                        error = None
                    except (ValueError, RuntimeError) as exc:
                        candidate, usage, error = {}, [], str(exc)
                    row = {
                        "id": item["id"], "gold": item["intent"], "search": item["search"],
                        "baseline": classify(item["text"], draft is not None), "model": candidate,
                        "error": error, "duration_ms": round((perf_counter() - started) * 1000, 2),
                        "usage": usage,
                    }
                    if item.get("rewrite"):
                        row["rewrite_required"] = item["rewrite"][:4]
                    rows.append(row)
                    if emit:
                        emit(rows)
            if item["intent"] in {"draft", "revise"}:
                draft = item["assistant"]
            history.extend([{"role": "user", "content": item["text"]},
                            {"role": "assistant", "content": item["assistant"]}])

    creative = [row for row in rows if row["gold"] in {"draft", "revise"}]
    rewrite = [row for row in rows if "rewrite_required" in row]
    summary = {variant: {
        "intent_correct": sum(row[variant].get("intent") == row["gold"] for row in rows),
        "creative_search_correct": sum(row[variant].get("research") == row["search"] for row in creative),
        "rewrite_entity_correct": sum(row["rewrite_required"] in row[variant].get("query", "") for row in rewrite),
        "by_intent": {
            intent: sum(row["gold"] == row[variant].get("intent") == intent for row in rows)
            for intent in Counter(row["gold"] for row in rows)
        },
    } for variant in ("baseline", "model")}
    return {"n": len(rows), "creative_n": len(creative), "rewrite_n": len(rewrite), "summary": summary,
            "model_format_errors": sum(row["error"] is not None for row in rows),
            "model_median_ms": round(median(row["duration_ms"] for row in rows), 2), "cases": rows}


def retrieval(dataset, store):
    rows = []
    for case in dataset["retrieval"]:
        hits = store.retrieve_sources(case["account"], case["query"], limit=5)
        predicted = list(dict.fromkeys(hit["url"].rsplit("/", 1)[-1] for hit in hits))
        expected = set(case["expected"])
        rows.append({**case, "results": predicted,
                     "recall": len(expected.intersection(predicted)) / len(expected) if expected else None,
                     "rr": next((1 / rank for rank, key in enumerate(predicted, 1) if key in expected), 0)})
    positive = [row for row in rows if row["expected"]]
    negative = [row for row in rows if not row["expected"]]
    return {"positive_n": len(positive), "negative_n": len(negative),
            "recall_at_5": mean(row["recall"] for row in positive), "mrr_at_5": mean(row["rr"] for row in positive),
            "negative_with_results": sum(bool(row["results"]) for row in negative), "cases": rows}


if __name__ == "__main__":
    import argparse
    import os

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--base-url")
    parser.add_argument("--model")
    parser.add_argument("--model-label")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--retrieval-only", action="store_true",
                        help="Update only the source-retrieval section in an existing report.")
    args = parser.parse_args()
    if not args.retrieval_only and (not args.base_url or not args.model):
        parser.error("--base-url and --model are required for routing evaluation")
    config = {"provider": "custom", "baseUrl": args.base_url, "modelName": args.model,
              "apiKey": os.environ.get("XTRANSFER_EVAL_API_KEY", "local")}
    dataset = build_dataset()
    with TemporaryDirectory(prefix="xtransfer-agent-components-") as directory:
        store = Store(Path(directory) / "eval.sqlite3", user_id="agent-eval")
        store.memory.embeddings = None
        seed(store, dataset["corpus"])
        raw_retrieval = retrieval(dataset, store)
    if args.retrieval_only:
        report = json.loads(args.output.read_text(encoding="utf-8")) if args.output.exists() else {}
    else:
        identity = run_identity(dataset, args.model_label or args.model, 650)
        progress = args.output.with_suffix(".progress.json")
        completed = []
        if args.resume and progress.exists():
            checkpoint = json.loads(progress.read_text(encoding="utf-8"))
            if checkpoint["identity"] != identity:
                parser.error("路由评测数据、模型或提示已变更；请使用新的输出路径。")
            completed = checkpoint["cases"]

        def emit(rows):
            save_json(progress, {"identity": identity, "cases": rows})
            if len(rows) % 10 == 0:
                print(f"Routing {len(rows)}/{len(dataset['intent_ids'])}", flush=True)

        routes = routing(dataset, partial(evaluate_model, max_tokens=650), config,
                         emit=emit, completed=completed)
        report = {"model": args.model, "identity": identity, "routing": routes}
        print(json.dumps(routes["summary"], ensure_ascii=False), flush=True)
    if args.model_label:
        report["model"] = args.model_label
    report["source_retrieval"] = raw_retrieval
    save_json(args.output, report)
