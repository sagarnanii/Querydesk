"""Local audit trail. No response rows or model errors are copied into this log."""

import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

import sqlglot
from sqlglot import exp

from .config import ROOT


def runtime_dir():
    path = ROOT / ".runtime"
    path.mkdir(mode=0o700, exist_ok=True)
    return path


def redact(text):
    text = re.sub(
        r"(?i)\S*@\S+|(?:gsk_|sk-|AIza)\S+|(?:password|secret|token|api.key)\s*[:=]?\s*\S+|\+?\d[\d ().-]{7,}\d",
        "[redacted]",
        text,
    )
    return re.sub(r"""'[^']*'|"[^"]*" """.strip(), "[redacted]", text)[:500]


def mask_sql(sql):
    if not sql:
        return ""
    try:
        tree = sqlglot.parse_one(sql, read="sqlite")
        for n in list(tree.find_all(exp.Literal, exp.HexString)):
            n.replace(exp.Placeholder())
        return redact(tree.sql(dialect="sqlite", comments=False))
    except (sqlglot.errors.SqlglotError, ValueError, TypeError, RecursionError):
        return "[unparsed]"


def usage_summary(calls):
    if not calls:
        return "Local", 0, 0.0
    providers = " → ".join(call["provider"] + " / " + call["model"] for call in calls)

    def total(key):
        return sum(c[key] for c in calls) if all(c[key] is not None for c in calls) else None

    return providers, total("tokens"), total("cost")


SCHEMA = """CREATE TABLE IF NOT EXISTS audit (
    timestamp TEXT, session_id TEXT, request_id TEXT, database_name TEXT, role TEXT,
    event TEXT, question TEXT, generated_sql TEXT, approved_sql TEXT, attempts INTEGER,
    edits INTEGER, execution_ms REAL, model TEXT, tokens INTEGER, estimated_usd REAL)"""


def write_event(path, session_id, state):
    result = state.get("result", {})
    model, tokens, cost = usage_summary(state["usage"])
    if not state["usage"] and state.get("error") == "provider_unavailable":
        model, tokens, cost = "Live AI · request failed", None, None
    event = "pending" if state["status"] == "valid" else state["status"]
    values = (
        datetime.now(UTC).isoformat(timespec="seconds"),
        session_id,
        state["request_id"],
        state["database"],
        state["role"],
        event,
        redact(state["question"]),
        mask_sql(state["generated_query"]),
        mask_sql(state["approved_query"]),
        state["attempts"],
        state["edits"],
        round(result.get("execution_time", 0) * 1000, 2),
        model,
        tokens,
        cost,
    )
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(SCHEMA)
        db.execute("INSERT INTO audit VALUES (" + ",".join("?" for _ in values) + ")", values)


def events(path, role, session_id):
    if role != "Admin":
        raise PermissionError("Only an admin can view audit events.")
    with closing(sqlite3.connect(path)) as db:
        db.row_factory = sqlite3.Row
        db.execute(SCHEMA)
        return [
            dict(r)
            for r in db.execute(
                "SELECT * FROM audit WHERE session_id=? ORDER BY rowid DESC LIMIT 200",
                (session_id,),
            )
        ]
