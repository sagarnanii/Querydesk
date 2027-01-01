import sqlite3

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope

from .config import ALLOWED_FUNCTIONS
from .permissions import tables_for, visible


def authorizer_for(database, role):
    allowed = {t.lower() for t in tables_for(database, role)}

    def authorize(action, arg1, arg2, db_name, source):
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ:
            table, column = (arg1 or "").lower(), (arg2 or "").lower()
            # SQLite reports an empty name for reads like COUNT(*) and may omit
            # the database. Only this callback on an allowed table is exceptional.
            if db_name != "main" and not (db_name is None and arg2 == ""):
                return sqlite3.SQLITE_DENY
            if table in allowed and visible(table, column, role):
                return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION and (arg2 or "").lower() in ALLOWED_FUNCTIONS:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    return authorize


def parse_select(query):
    if not query.strip() or len(query) > 10000 or "\x00" in query:
        raise ValueError("Provide a non-empty query of at most 10,000 characters.")
    statements = sqlglot.parse(query, read="sqlite")
    tree = statements[0] if len(statements) == 1 else None
    if tree is not None and tree.find(exp.SetOperation) is not None:
        raise ValueError(
            "UNION, INTERSECT and EXCEPT are disabled, including inside CTEs. "
            "Use joins or conditional aggregation with SUM(CASE WHEN ... THEN ... ELSE 0 END)."
        )
    if tree is None or not isinstance(tree, exp.Select):
        raise ValueError("Only one SELECT statement is allowed.")
    if any(
        isinstance(n, (exp.DML, exp.DDL, exp.Command, exp.Into, exp.Pragma)) for n in tree.walk()
    ):
        raise ValueError("Only read-only SELECT queries are supported.")
    if any(cte.args.get("recursive") for cte in tree.find_all(exp.With)):
        raise ValueError("Recursive queries are disabled.")
    if any(
        isinstance(t.this, exp.Func) or t.catalog or t.db.lower() not in {"", "main"}
        for t in tree.find_all(exp.Table)
    ):
        raise ValueError("Use tables in the selected database only.")
    return tree


def source_tables(tree):
    return sorted(
        {
            s.name
            for scope in traverse_scope(tree)
            for s in scope.sources.values()
            if isinstance(s, exp.Table)
        }
    )
