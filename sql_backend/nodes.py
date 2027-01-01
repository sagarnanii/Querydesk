import json
import re
import sqlite3

from langgraph.types import interrupt

from . import model
from .catalog import checks, resolve, retrieve
from .config import MAX_ATTEMPTS, MAX_EDITS, MAX_QUESTION_LENGTH, UPLOAD
from .formatting import display, label
from .state import SQLAgentState
from .tools import run_sql, schema_for


def input_guardrail(state: SQLAgentState):
    question = state.get("question", "").strip()
    db, role, mode = (
        state.get("database", "Chinook"),
        state.get("role", "Analyst"),
        state.get("mode", "Offline"),
    )
    scope = f"{db}/{role}/{mode}"
    prior = state.get("memory", []) if scope == state.get("scope") else []
    reset = {
        "database": db,
        "role": role,
        "mode": mode,
        "scope": scope,
        "memory": prior,
        "question": question,
        "attempts": 0,
        "edits": 0,
        "query": "",
        "generated_query": "",
        "approved_query": "",
        "validated_query": "",
        "result": {},
        "answer": "",
        "status": "pending",
        "usage": [],
        "error": "",
        "sources": [],
        "explanation": "",
        "glossary": {},
        "schema": {},
        "resolved": question,
        "template": "",
    }
    if mode not in {"Live AI", "Offline"}:
        reset.update(status="rejected", answer="Unsupported query mode.")
    if not question or len(question) > MAX_QUESTION_LENGTH or "\x00" in question:
        reset.update(status="rejected", answer="Provide a valid question of 1 to 4,000 characters.")
    return reset


def discover_schema(state):
    try:
        return {"schema": schema_for(state["database"], state["role"])}
    except (ValueError, sqlite3.Error):
        return {"status": "rejected", "answer": "Cannot load this database or role."}


def context(state):
    question, template = state["question"], ""
    # Template rewrites can drop qualifiers from a free-form follow-up.
    if state["mode"] == "Offline":
        question, template = resolve(question, state["database"], state["role"], state["memory"])
    if state.get("submitted_sql"):
        template = state["submitted_sql"]
    return {
        "resolved": question,
        "template": template,
        "glossary": retrieve(question, state["schema"], state["database"]),
    }


def generate_sql(state):
    base = {
        "attempts": state["attempts"] + 1,
        "approved_query": "",
        "validated_query": "",
        "error": "",
    }
    q = state["resolved"]

    def stop(status, message):
        return {**base, "status": status, "answer": message}

    def proposal(sql, explanation):
        return {
            **base,
            "query": sql,
            "generated_query": sql,
            "explanation": explanation,
            "status": "generated",
        }

    if state.get("submitted_sql"):
        return proposal(
            state["submitted_sql"], "Review this saved or predefined SQL before running it."
        )
    if state["mode"] == "Offline":
        if state["template"]:
            return proposal(state["template"], q)
        if re.search(
            r"\b(delete|drop|alter|insert|update|truncate|attach|pragma|replace)\b",
            q,
            re.IGNORECASE,
        ):
            return stop("rejected", "This workspace only allows read-only analysis.")
        if re.search(r"\b(primary keys?|foreign keys?|tables|schema)\b", q, re.IGNORECASE):
            return stop("metadata", describe_schema(state))
        if q.lower().strip("! .") in ("hi", "hello", "hey", "thanks"):
            return stop(
                "conversation",
                "Choose a sample question or explore the schema. Offline mode supports a fixed question library.",
            )
        if (
            re.search(
                r"\b(email|salary|salaries|phone|payments?|invoices?|budget)\b", q, re.IGNORECASE
            )
            and state["database"] != UPLOAD
            and state["role"] == "Analyst"
        ):
            return stop(
                "rejected",
                "This request is outside the Analyst demo library. Check the schema for available fields.",
            )
        return stop(
            "clarification",
            "Offline mode uses a fixed library. Pick an example or switch to Live AI for free-form questions.",
        )
    payload = {
        "database": state["database"],
        "database_schema": state["schema"],
        "glossary": state["glossary"],
    }
    if state["memory"]:
        payload["earlier_approved"] = state["memory"][:-1]
        payload["last_approved"] = state["memory"][-1]
        if re.search(
            r"\b(those|these|them|their|same|that list|that group|of which|of the above)\b",
            q,
            re.IGNORECASE,
        ):
            payload["follow_up"] = (
                "Resolve the referenced records from the last approved SQL or the relevant "
                "earlier approved query if the last turn summarized them. Keep the original "
                "ranking, limits and filters unless the question changes them."
            )
    if state["error"]:
        payload.update(previous_query=state["query"], previous_error=state["error"])
    payload["question"] = q
    try:
        response, usage = model.request(json.dumps(payload))
    except RuntimeError as exc:
        return {**stop("error", str(exc)), "error": "provider_unavailable"}
    base["usage"] = state["usage"] + [usage]
    if response.action == "query":
        return proposal(response.query, response.explanation)
    if response.action == "primary_keys":
        return stop("metadata", describe_schema(state))
    return stop(
        {"refuse": "rejected", "clarify": "clarification"}.get(response.action, response.action),
        response.message,
    )


def describe_schema(state):
    lines = []
    for table, info in state["schema"].items():
        keys = ", ".join(c["name"] for c in info["columns"] if c["primary_key"])
        refs = ", ".join(
            f"{f['from_column']} → {f['references_table']}.{f['to_column']}"
            for f in info["foreign_keys"]
        )
        lines.append(f"{table}  ·  PK {keys or '—'}  ·  FK {refs or '—'}")
    return "\n".join(lines)


def failure(state, message):
    retry = (
        state["mode"] == "Live AI"
        and state["attempts"] < MAX_ATTEMPTS
        and not state["edits"]
        and not state.get("submitted_sql")
    )
    return {
        "error": message,
        "status": "retry" if retry else "error",
        "approved_query": "",
        "validated_query": "",
        "answer": message,
        "result": {},
    }


def validate_query(state):
    result = run_sql(state["query"], state["database"], state["role"], preview_only=True)
    if not result["valid"]:
        return failure(state, result["error"])
    return {
        "validated_query": result["query"],
        "sources": result["sources"],
        "status": "valid",
        "error": "",
    }


def human_approval_node(state):
    decision = interrupt(
        {
            "question": state["resolved"],
            "query": state["validated_query"],
            "scope": state["scope"],
            "sources": state["sources"],
            "explanation": state["explanation"],
        }
    )
    if not isinstance(decision, dict):
        decision = {}
    if decision.get("action") == "approve" and decision.get("query") == state["validated_query"]:
        return {"status": "approved", "approved_query": state["validated_query"]}
    if decision.get("action") == "edit" and isinstance(decision.get("query"), str):
        if state["edits"] >= MAX_EDITS:
            return {"status": "rejected", "answer": "Edit limit reached. Start a fresh request."}
        return {
            "status": "edited",
            "edits": state["edits"] + 1,
            "query": decision["query"],
            "approved_query": "",
            "validated_query": "",
            "explanation": "Reviewer edit. Check the updated query.",
        }
    return {
        "status": "rejected",
        "answer": "Request rejected. No analysis was run.",
        "approved_query": "",
    }


def execute_query(state):
    query = state.get("approved_query", "")
    if (
        not query
        or state["status"] != "approved"
        or query != state["validated_query"]
        or query != state["query"]
        or state["scope"] != f"{state['database']}/{state['role']}/{state['mode']}"
    ):
        return {"status": "rejected", "answer": "Approval mismatch."}
    result = run_sql(query, state["database"], state["role"])
    if result["status"] != "success":
        return failure(state, result["error"])
    return {"result": result, "status": "success", "error": ""}


def generate_answer(state):
    result = state["result"]
    rows, cols = result["rows"], result["columns"]
    usage = state["usage"]
    question = state["resolved"]
    is_check = (
        state["approved_query"]
        == checks(state["database"], state["role"]).get(question, "").strip()
    )
    if is_check:
        answer = (
            f"{len(rows)} exception rows found." if rows else "Check passed. No exceptions found."
        )
    elif not rows:
        answer = "No matching records."
    else:
        detail = "  ·  ".join(f"{label(c)}  {display(v)}" for c, v in zip(cols, rows[0]))
        answer = detail if len(rows) == 1 else f"First of {len(rows)} displayed rows  ·  {detail}"
        if (
            state["database"] == "ERP"
            and cols == ["supplier", "outstanding_inr"]
            and not state["edits"]
            and not state.get("submitted_sql")
            and state["mode"] == "Offline"
            and not result["truncated"]
        ):
            highest = max(rows, key=lambda row: row[1])
            answer = (
                f"{len(rows)} suppliers account for ₹{sum(row[1] for row in rows):,} outstanding. "
                f"{highest[0]} has the highest balance at ₹{highest[1]:,}."
            )
        elif (
            state["database"] == "ERP"
            and cols == ["month", "revenue_inr"]
            and not state["edits"]
            and not state.get("submitted_sql")
            and state["mode"] == "Offline"
            and not result["truncated"]
        ):
            peak = max(rows, key=lambda row: row[1])
            answer = f"Sales total ₹{sum(row[1] for row in rows):,}. The peak month was {peak[0]} at ₹{peak[1]:,}."
        # Only send explicitly approved results when using live question mode.
        if state["mode"] == "Live AI" and not state.get("submitted_sql"):
            try:
                answer, call = model.request(
                    json.dumps(
                        {
                            "question": question,
                            "database": state["database"],
                            "prior_questions": [item["question"] for item in state["memory"]],
                            "sql_query": state["approved_query"],
                            "columns": cols,
                            "rows": rows,
                            "truncated": result["truncated"],
                        }
                    ),
                    answer=True,
                )
                usage = usage + [call]
            except RuntimeError:
                answer += "  ·  Local summary (live summary unavailable)."
    if result["truncated"]:
        answer += "  ·  Partial result. Narrow the question for complete rows."
    memory = state["memory"]
    if state.get("kind", "question") not in ("preview", "check"):
        memory = (
            memory
            + [
                {
                    "question": "Edited query" if state["edits"] else question,
                    "sql": state["approved_query"],
                }
            ]
        )[-3:]
    return {"answer": answer, "memory": memory, "usage": usage}
