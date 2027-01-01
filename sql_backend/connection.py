import sqlite3
import time

from .config import DATABASES, QUERY_TIMEOUT, UPLOAD
from .guardrails import authorizer_for
from .uploads import active_dataset


def get_connection(database="Chinook"):
    if database == UPLOAD:
        dataset = active_dataset()
        conn = sqlite3.connect(":memory:")
        conn.deserialize(dataset.image)
        conn.execute("PRAGMA temp_store=MEMORY")
        if hasattr(sqlite3, "SQLITE_DBCONFIG_DQS_DML"):
            conn.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)
    else:
        conn = sqlite3.connect(f"{DATABASES[database].as_uri()}?mode=ro", uri=True, timeout=3)
    conn.execute("PRAGMA query_only=ON")
    conn.execute("PRAGMA trusted_schema=OFF")
    return conn


def get_secure_connection(database, role):
    policy = authorizer_for(database, role)
    conn = get_connection(database)
    conn.set_authorizer(policy)
    for limit, value in [
        (sqlite3.SQLITE_LIMIT_LENGTH, 65536),
        (sqlite3.SQLITE_LIMIT_COLUMN, 100),
        (sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 100),
        (sqlite3.SQLITE_LIMIT_ATTACHED, 0),
        (sqlite3.SQLITE_LIMIT_LIKE_PATTERN_LENGTH, 500),
    ]:
        conn.setlimit(limit, value)
    deadline = time.monotonic() + QUERY_TIMEOUT
    conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
    return conn
