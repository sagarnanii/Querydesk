import sqlite3
from contextlib import closing

import pytest

from sql_backend import connection
from sql_backend.config import DATABASES, ROLES
from sql_backend.connection import get_connection, get_secure_connection
from sql_backend.guardrails import authorizer_for
from sql_backend.tools import check_sql, execute_sql, run_sql, schema_for


@pytest.mark.parametrize(
    "sql",
    [
        "",
        "SELECT 1; DELETE FROM Track",
        "ATTACH DATABASE 'other.db' AS other",
        "PRAGMA table_info(Customer)",
        "UPDATE Artist SET Name='A'",
        "SELECT * FROM sqlite_master",
        "SELECT COUNT(*) FROM sqlite_schema",
        "SELECT * FROM pragma_table_info('Customer')",
        "SELECT 1 UNION SELECT 2",
        "SELECT randomblob(50)",
        "WITH RECURSIVE x(i) AS (SELECT 1) SELECT * FROM x",
        "SELECT x FROM temp.Track",
        "SELECT * FROM Customer",
        "SELECT Email AS City FROM Customer",
        "SELECT COUNT(Email) FROM Customer",
        "WITH c AS (SELECT Email FROM Customer) SELECT * FROM c",
        "SELECT CustomerId FROM Customer WHERE Email IS NOT NULL",
        "SELECT (SELECT FirstName FROM Employee)",
        "SELECT Name FROM Track; SELECT 2",
        "SELECT 1\x00",
        "SELECT " + "1" * 10001,
    ],
)
def test_restricted(sql):
    args = {"query": sql, "role": "Analyst", "database": "Chinook"}
    assert not check_sql.invoke(args)["valid"]
    assert execute_sql.invoke(args)["status"] == "error"


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT COUNT(*) FROM Track",
        "SELECT COUNT(*) FROM main.Track",
        "SELECT COUNT(TrackId) FROM Track",
    ],
)
def test_count_star(sql):
    assert execute_sql.invoke({"query": sql})["rows"] == [(3503,)]


def test_missing_database_exception_is_narrow():
    auth = authorizer_for("ERP", "Analyst")

    def read(table, col, db):
        return auth(sqlite3.SQLITE_READ, table, col, db, None)

    assert read("Customers", "", None) == sqlite3.SQLITE_OK
    for args in [
        ("Customers", "email", None),
        ("Customers", "customer_id", None),
        ("Customers", "", "temp"),
        ("Invoices", "", None),
        ("Customers", "email", "main"),
    ]:
        assert read(*args) == sqlite3.SQLITE_DENY


@pytest.mark.parametrize("database", DATABASES)
@pytest.mark.parametrize("role", ROLES)
def test_catalog_matches_every_preview(database, role):
    schema = schema_for(database, role)
    for table, info in schema.items():
        cols = ", ".join('"' + column["name"] + '"' for column in info["columns"])
        r = run_sql(f'SELECT {cols} FROM "{table}" LIMIT 10', database, role)
        assert r["status"] == "success", r
        assert r["row_count"] <= 10
        for fk in info["foreign_keys"]:
            assert fk["references_table"] in schema
            assert fk["to_column"] in {x["name"] for x in schema[fk["references_table"]]["columns"]}
    if role == "Analyst":
        assert "email" not in str(schema).lower()
        assert "Invoices" not in schema
    if role != "Admin":
        assert "salary_inr" not in str(schema)


def test_access_and_read_only():
    assert run_sql("SELECT salary_inr FROM Employees", "ERP", "Manager")["status"] == "error"
    assert run_sql("SELECT salary_inr FROM Employees", "ERP", "Admin")["status"] == "success"
    assert run_sql("SELECT email FROM Customers", "ERP", "Manager")["status"] == "success"
    assert run_sql("SELECT COUNT(*) FROM Payables", "ERP", "Analyst")["status"] == "error"
    with pytest.raises(ValueError):
        schema_for("ERP", "anything")
    with closing(get_connection("ERP")) as db:
        assert db.execute("PRAGMA query_only").fetchone() == (1,)
    with closing(get_secure_connection("ERP", "Analyst")) as db:
        with pytest.raises(sqlite3.DatabaseError):
            db.execute("SELECT email FROM Customers")
        with pytest.raises(sqlite3.DatabaseError):
            db.execute("CREATE TEMP TABLE test(value TEXT)")


def test_limits(monkeypatch):
    assert run_sql("SELECT Name FROM Track", "Chinook", "Analyst")["truncated"]
    assert not run_sql("SELECT Name FROM Track LIMIT 50", "Chinook", "Analyst")["truncated"]
    large = "SELECT group_concat(Name) FROM (SELECT Name FROM Track LIMIT 750)"
    r = run_sql(f"SELECT ({large}) AS names FROM Album", "Chinook", "Analyst")
    assert r["truncated"] and 0 < r["row_count"] < 50
    assert run_sql("SELECT 1 AS a, 2 AS a", "Chinook", "Analyst")["status"] == "error"
    monkeypatch.setattr(connection, "QUERY_TIMEOUT", 0)
    assert run_sql("SELECT SUM(Milliseconds) FROM Track", "Chinook", "Analyst")["status"] == "error"


@pytest.mark.parametrize(
    ("db", "query"),
    [
        (
            "Chinook",
            "SELECT SUM(i.Total) FROM Invoice i JOIN InvoiceLine l ON l.InvoiceId=i.InvoiceId",
        ),
        ("Chinook", "SELECT AVG(Total) FROM Invoice JOIN InvoiceLine USING(InvoiceId)"),
        ("ERP", "SELECT SUM(i.amount_inr) FROM Invoices i JOIN Invoice_Lines l USING(invoice_id)"),
        ("ERP", "SELECT SUM(p.balance_inr) FROM Payables p JOIN Payments USING(invoice_id)"),
        (
            "ERP",
            "SELECT SUM(d.budget_inr) FROM Departments d JOIN Purchase_Orders USING(department_id)",
        ),
    ],
)
def test_header_overcounts(db, query):
    assert "Double counting" in run_sql(query, db, "Manager")["error"]


def test_financial_answers():
    def rows(sql, database="Chinook"):
        return run_sql(sql, database, "Manager")["rows"]

    assert rows("SELECT ROUND(SUM(Total),2) FROM Invoice") == [(2328.60,)]
    assert rows("SELECT ROUND(SUM(UnitPrice*Quantity),2) FROM InvoiceLine") == [(2328.60,)]
    assert rows("SELECT SUM(balance_inr) FROM Payables WHERE balance_inr>0", "ERP") == [(4879500,)]
    assert rows("SELECT COUNT(*) FROM Payables", "ERP") == [(192,)]
    assert rows("SELECT SUM(amount_inr) FROM Sales_Orders", "ERP") == [(91133000,)]


@pytest.mark.parametrize(
    "query",
    [
        "WITH x AS (SELECT i.Total AS billed FROM Invoice i JOIN InvoiceLine l USING(InvoiceId)) SELECT SUM(billed) FROM x",
        "SELECT SUM(i.Total) FROM Invoice i JOIN (SELECT * FROM InvoiceLine) l USING(InvoiceId)",
        "SELECT SUM(Total) FROM (SELECT i.* FROM Invoice i JOIN InvoiceLine USING(InvoiceId))",
        "WITH headers(id,billed) AS (SELECT InvoiceId,Total FROM Invoice) SELECT SUM(billed) FROM headers h JOIN InvoiceLine l ON l.InvoiceId=h.id",
    ],
)
def test_nested_aggregation(query):
    assert "Double counting" in run_sql(query, "Chinook", "Analyst")["error"]


def test_preaggregated_details_are_allowed():
    r = run_sql(
        """WITH totals AS (SELECT InvoiceId,SUM(Quantity*UnitPrice) AS sales
    FROM InvoiceLine GROUP BY InvoiceId)
    SELECT ROUND(SUM(i.Total),2),ROUND(SUM(t.sales),2) FROM Invoice i JOIN totals t USING(InvoiceId)""",
        "Chinook",
        "Manager",
    )
    assert r["rows"] == [(2328.6, 2328.6)]


def test_combined_overspend_with_department_attributes():
    sql = """
    WITH dept_spend AS (
        SELECT d.department_id, d.department, d.budget_inr, SUM(p.amount_inr) AS spend
        FROM Departments d LEFT JOIN Purchase_Orders p ON d.department_id=p.department_id
        WHERE p.ordered_on >= '2025-01-01' AND p.ordered_on < '2026-01-01'
        GROUP BY d.department_id, d.department, d.budget_inr
    ), over_budget AS (
        SELECT spend, budget_inr, spend - budget_inr AS excess
        FROM dept_spend WHERE spend > budget_inr
    )
    SELECT SUM(spend), SUM(budget_inr), SUM(excess),
           ROUND(100.0 * SUM(excess) / NULLIF(SUM(budget_inr), 0), 2)
    FROM over_budget"""
    assert run_sql(sql, "ERP", "Manager")["rows"] == [(7353000, 5220000, 2133000, 40.86)]


@pytest.mark.parametrize(
    "grouping",
    [
        "d.department_id, p.po_id",
        "d.department_id, d.department, p.supplier_id",
        "p.department_id, p.ordered_on",
        "d.department_id, substr(p.ordered_on,1,7)",
    ],
)
def test_budget_still_blocked_when_orders_split_departments(grouping):
    sql = f"""WITH grouped AS (
        SELECT d.budget_inr FROM Departments d JOIN Purchase_Orders p
        ON d.department_id = p.department_id GROUP BY {grouping}
    ) SELECT SUM(budget_inr) FROM grouped"""
    assert "Double counting" in run_sql(sql, "ERP", "Manager")["error"]
