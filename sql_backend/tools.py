import json
import sqlite3
import time
from contextlib import closing

import sqlglot
from langchain_core.tools import tool

from .business_rules import check_business_rules
from .config import MAX_RESULT_BYTES, MAX_ROWS
from .connection import get_connection, get_secure_connection
from .guardrails import parse_select, source_tables
from .permissions import tables_for, visible


@tool
def list_tables(database: str = "Chinook", role: str = "Analyst") -> list[str]:
    """List authorized tables."""
    return tables_for(database, role)


def schema_for(database, role):
    tables = tables_for(database, role)
    result = {}
    with closing(get_connection(database)) as db:
        for table in tables:
            columns = [
                {"name": r[1], "type": r[2] or "computed", "primary_key": bool(r[5])}
                for r in db.execute(f'PRAGMA table_info("{table}")')
                if visible(table, r[1], role)
            ]
            if not columns:
                raise ValueError("Missing table or columns.")
            result[table] = {"table": table, "columns": columns, "foreign_keys": []}
        for table in tables:
            for _, _, parent, col, target, *_ in db.execute(f'PRAGMA foreign_key_list("{table}")'):
                if parent not in tables or not visible(table, col, role):
                    continue
                target = target or next(
                    (c["name"] for c in result[parent]["columns"] if c["primary_key"]), None
                )
                if target and visible(parent, target, role):
                    result[table]["foreign_keys"].append(
                        {"references_table": parent, "from_column": col, "to_column": target}
                    )
    return result


@tool
def get_schema(table_name: str, database: str = "Chinook", role: str = "Analyst") -> dict:
    """Inspect an authorized table."""
    return schema_for(database, role).get(table_name, {"error": "Unauthorized table"})


def run_sql(query, database, role, *, preview_only=False):
    start = time.perf_counter()
    try:
        if not isinstance(query, str):
            raise TypeError("A SQL string is required.")
        tree = parse_select(query)
        check_business_rules(tree)
        sources = source_tables(tree)
        if not {t.lower() for t in sources}.issubset(
            {t.lower() for t in tables_for(database, role)}
        ):
            raise ValueError("Table unavailable for this role.")
        # Prepare and run exactly the reviewed text, without dialect rewriting.
        with closing(get_secure_connection(database, role)) as db:
            db.execute("EXPLAIN QUERY PLAN " + query).fetchall()
            if preview_only:
                return {"valid": True, "query": query, "sources": sources}
            cursor = db.execute(query)
            columns = [c[0] for c in cursor.description]
            if len(set(columns)) != len(columns):
                raise ValueError("Use distinct column aliases in your SELECT.")
            rows = []
            size = len(json.dumps(columns).encode())
            truncated = False
            for row in cursor:
                if len(rows) == MAX_ROWS:
                    truncated = True
                    break
                size += len(json.dumps(row, allow_nan=False).encode()) + 2
                if size > MAX_RESULT_BYTES:
                    if not rows:
                        raise ValueError("Result too wide. Select fewer columns.")
                    truncated = True
                    break
                rows.append(row)
        return {
            "status": "success",
            "query": query,
            "sources": sources,
            "columns": columns,
            "rows": rows,
            "row_count": len(rows),
            "truncated": truncated,
            "execution_time": round(time.perf_counter() - start, 5),
        }
    except (
        ValueError,
        TypeError,
        OverflowError,
        RecursionError,
        sqlite3.Error,
        sqlglot.errors.SqlglotError,
    ) as exc:
        return {"valid": False, "status": "error", "error": str(exc)[:250]}


@tool
def check_sql(query: str, database: str = "Chinook", role: str = "Analyst") -> dict:
    """Validate syntax, permissions, business rules and query plan."""
    return run_sql(query, database, role, preview_only=True)


@tool
def execute_sql(query: str, database: str = "Chinook", role: str = "Analyst") -> dict:
    """Run one read-only, approved query within database and result limits."""
    return run_sql(query, database, role)
