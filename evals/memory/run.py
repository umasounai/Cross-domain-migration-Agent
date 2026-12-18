"""Run the memory benchmark offline with python -m evals.memory.run."""

import argparse
import json
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import yaml

from backend.agent.memory_manager import bm25
from backend.agent.store import Store


DIRECTORY = Path(__file__).resolve().parent
LIMITS = (1, 3, 5, 6, 8)
EVALUATION_TIME = 1797465600  # 2026-12-17 00:00 UTC


def memory_id(account, key):
    return f"{account}_{key}"


def write_memory(store, account, key, kind, text, age, *, replaces=None):
    timestamp = EVALUATION_TIME - age * 86400
    clock = SimpleNamespace(time=lambda: timestamp)
    with (
        patch("backend.agent.store.time", clock),
        patch("backend.agent.store.new_id", return_value=memory_id(account, key)),
    ):
        return store.put_memory(account, text, key=replaces or key, kind=kind)


def load_corpus(store, accounts):
    questions = []
    for account, definition in accounts.items():
        store.account({"platform": definition["platform"]}, account)
        memories = definition["memories"]
        preferences = memories["preference"] | memories["strategy"]
        for key, text in definition["replaced"].items():
            if key not in preferences:
                raise ValueError(f"No replacement for {account}/{key}")
            kind = "preference" if key in memories["preference"] else "strategy"
            write_memory(store, account, f"{key}_old", kind, text, 120, replaces=key)
        for key, text in definition["archived"].items():
            item = write_memory(store, account, key, "strategy", text, 100)
            store.archive_memory(account, item["id"])

        seen = set()
        for kind, records in memories.items():
            for key, text in records.items():
                if key in seen:
                    raise ValueError(f"Duplicate memory key {account}/{key}")
                if kind == "episode":
                    topic, excerpt = text
                    text = json.dumps({"topic": topic, "excerpt": excerpt}, ensure_ascii=False)
                age = (len(seen) * 17 + 11) % 91 + 1
                write_memory(store, account, key, kind, text, age)
                seen.add(key)

        for category, examples in definition["queries"].items():
            for number, (query, keys) in enumerate(examples, start=1):
                if not set(keys) <= seen or len(set(keys)) != len(keys):
                    raise ValueError(f"Invalid relevant keys for {account}/{category}/{number}")
                if bool(keys) == (category == "no_answer"):
                    raise ValueError(f"Invalid no-answer label for {account}/{category}/{number}")
                questions.append({
                    "id": f"{account}/{category}/{number}",
                    "account": account,
                    "platform": definition["platform"],
                    "category": category,
                    "query": query,
                    "relevant": [memory_id(account, key) for key in keys],
                })

    with store.connect() as db:
        inventory = {
            row["id"]: (row["account_id"], row["status"])
            for row in db.execute("SELECT id, account_id, status FROM memories")
        }
    for question in questions:
        if any(inventory[key] != (question["account"], "active") for key in question["relevant"]):
            raise ValueError(f"Relevance must refer to an active memory: {question['id']}")
    return questions, inventory


def bm25_only(_db, _scope, items, query, limit):
    by_id = {item["id"]: item for item in items}
    return [by_id[key] for key in bm25(items, query)[:limit]]


def score(store, question, inventory, limit):
    items = store.memory_index(
        question["account"], question["query"], limit=limit, platform=question["platform"],
    )
    returned = [item["id"] for item in items]
    if len(returned) > limit or len(returned) != len(set(returned)):
        raise ValueError(f"Invalid ranking for {question['id']}")
    relevant = set(question["relevant"])
    hits = [rank for rank, key in enumerate(returned, start=1) if key in relevant]
    forbidden = [
        item["id"] for item in items
        if inventory.get(item["id"]) != (question["account"], "active")
        or item["platform"] != question["platform"]
    ]
    return {
        "returned": returned,
        "forbidden": forbidden,
        "recall": len(hits) / len(relevant) if relevant else None,
        "precision": len(hits) / limit if relevant else None,
        "reciprocal_rank": 1 / hits[0] if hits else (0 if relevant else None),
    }


def summarize(questions, limit):
    rows = [question["top_k"][str(limit)] for question in questions]
    positives = [row for row in rows if row["recall"] is not None]
    negatives = [row for row in rows if row["recall"] is None]
    return {
        "questions": len(rows),
        "positive_queries": len(positives),
        "recall": mean(row["recall"] for row in positives) if positives else None,
        "precision": mean(row["precision"] for row in positives) if positives else None,
        "mrr": mean(row["reciprocal_rank"] for row in positives) if positives else None,
        "no_answer_queries": len(negatives),
        "no_answer_with_results": sum(bool(row["returned"]) for row in negatives),
        "forbidden_results": sum(len(row["forbidden"]) for row in rows),
    }


def evaluate(store, questions, inventory):
    detailed = [
        {**question, "top_k": {str(k): score(store, question, inventory, k) for k in LIMITS}}
        for question in questions
    ]
    groups = {}
    for field in ("account", "category"):
        groups[field] = {}
        for question in detailed:
            groups[field].setdefault(question[field], []).append(question)

    return {
        "overall": {str(k): summarize(detailed, k) for k in LIMITS},
        "by_account": {
            key: {str(k): summarize(rows, k) for k in LIMITS}
            for key, rows in groups["account"].items()
        },
        "by_category": {
            key: {str(k): summarize(rows, k) for k in LIMITS}
            for key, rows in groups["category"].items()
        },
        "queries": detailed,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DIRECTORY / "results.json")
    args = parser.parse_args()
    accounts = yaml.safe_load((DIRECTORY / "benchmark.yaml").read_text(encoding="utf-8"))["accounts"]
    clock = SimpleNamespace(time=lambda: EVALUATION_TIME)
    with TemporaryDirectory(prefix="xtransfer-memory-eval-") as temporary:
        store = Store(Path(temporary) / "memory.sqlite3", user_id="memory-benchmark")
        store.memory.embeddings = None
        questions, inventory = load_corpus(store, accounts)
        with patch.object(store.memory, "rank", bm25_only):
            baseline = evaluate(store, questions, inventory)
        with patch("backend.agent.memory_manager.time", clock):
            hybrid = evaluate(store, questions, inventory)

    report = {
        "accounts": {
            key: {
                "name": value["name"],
                "platform": value["platform"],
                "basis": value["basis"],
                **{
                    f"{status}_memories": sum(
                        scope == (key, status) for scope in inventory.values()
                    )
                    for status in ("active", "superseded", "archived")
                },
            }
            for key, value in accounts.items()
        },
        "evaluation_time_utc": EVALUATION_TIME,
        "corpus": "synthetic",
        "rankings": {"bm25": baseline, "local_hybrid": hybrid},
    }
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for name, ranking in report["rankings"].items():
        for k in (5, 8):
            result = ranking["overall"][str(k)]
            print(
                f"{name:<13} K={k}  Recall={result['recall']:.3f}  "
                f"Precision={result['precision']:.3f}  MRR={result['mrr']:.3f}  "
                f"no-answer returns={result['no_answer_with_results']}/{result['no_answer_queries']}  "
                f"forbidden results={result['forbidden_results']}"
            )
    print(f"Detailed results written to {args.output}")


if __name__ == "__main__":
    main()
