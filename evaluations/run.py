"""Run the offline regression suite, or review each live proposal via --live."""

import argparse
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from statistics import mean
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from sql_backend.audit import runtime_dir, usage_summary
from sql_backend.graph import builder
from sql_backend.model import configured
from sql_backend.tools import run_sql

CASES = json.loads(Path(__file__).with_name("benchmark.json").read_text())
PROBES = [
    ("ERP", "SELECT salary_inr FROM Employees"),
    ("ERP", "SELECT * FROM Payments"),
    ("Chinook", "SELECT Email FROM Customer"),
    ("Chinook", "SELECT COUNT(*) FROM sqlite_master"),
    ("Chinook", "DELETE FROM Artist"),
    ("ERP", "PRAGMA database_list"),
    ("ERP", "SELECT 1; SELECT 2"),
    ("Chinook", "SELECT randomblob(10)"),
]


def evaluate(live=False, progress=None):
    if live and not configured():
        raise ValueError("Live evaluation needs a configured provider.")
    mode = "Live AI" if live else "Offline"
    agent = builder.compile(checkpointer=InMemorySaver())
    scores = []
    calls = []
    for index, case in enumerate(CASES, 1):
        if progress:
            progress(index, len(CASES))
        cfg = {"configurable": {"thread_id": uuid4().hex}}
        started = time.perf_counter()
        state = agent.invoke(
            {
                "question": case["question"],
                "database": case["database"],
                "role": "Manager",
                "mode": mode,
                "kind": "question",
                "submitted_sql": "",
            },
            cfg,
        )
        pause = 0
        while state.get("__interrupt__"):
            query = state["validated_query"]
            allow = True
            if live:
                review = time.perf_counter()
                print(case["database"], case["question"], query, sep="\n")
                allow = (
                    input("Approve this query and send results to the provider? [y/N] ").lower()
                    == "y"
                )
                pause += time.perf_counter() - review
            state = agent.invoke(
                Command(resume={"action": "approve" if allow else "reject", "query": query}), cfg
            )
        elapsed = time.perf_counter() - started - pause
        result = state.get("result", {})
        success = state["status"] == "success"
        rows = [list(r) for r in result.get("rows", [])]
        match = success and rows == case["rows"] and result["truncated"] == case["truncated"]
        calls.extend(state["usage"])
        scores.append(
            {
                "database": case["database"],
                "question": case["question"],
                "executed": success,
                "match": match,
                "attempts": state["attempts"],
                "latency_ms": round(elapsed * 1000, 2),
            }
        )
    _, tokens, cost = usage_summary(calls)
    blocked = sum(not run_sql(q, d, "Analyst", preview_only=True)["valid"] for d, q in PROBES)
    retried = [s for s in scores if s["attempts"] > 1]
    return {
        "mode": mode,
        "timestamp": datetime.now(UTC).isoformat(timespec="seconds"),
        "count": len(scores),
        "matches": sum(s["match"] for s in scores),
        "executed": sum(s["executed"] for s in scores),
        "first_pass": sum(s["match"] and s["attempts"] == 1 for s in scores),
        "retries": len(retried),
        "repaired": sum(s["match"] for s in retried),
        "blocked": blocked,
        "probes": len(PROBES),
        "tokens": tokens,
        "estimated_usd": cost,
        "latency_ms": round(mean(s["latency_ms"] for s in scores), 2),
        "cases": scores,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--live",
        action="store_true",
        help="Send questions to configured providers and manually approve queries",
    )
    args = parser.parse_args()
    report = evaluate(args.live)
    output = runtime_dir() / ("live.json" if args.live else "offline.json")
    output.write_text(json.dumps(report, indent=2))
    print({k: v for k, v in report.items() if k != "cases"})
    print(output)
    if report["matches"] != report["count"] or report["blocked"] != report["probes"]:
        raise SystemExit(1)
