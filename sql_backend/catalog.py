"""Curated offline questions and transparent data quality rules."""

import json
import re

from .config import DATA, UPLOAD
from .uploads import upload_questions

GLOSSARY = json.loads((DATA / "business_glossary.json").read_text())


def retrieve(question, schema, database):
    tokens = set(re.findall(r"[a-z]+", question.lower()))
    ranked = []
    for entry in GLOSSARY:
        if entry["database"] == database and entry["table"] in schema:
            score = len(tokens.intersection(entry["keywords"].split()))
            if score:
                ranked.append((score, entry["term"], entry["definition"]))
    return {name: definition for _, name, definition in sorted(ranked, reverse=True)[:3]}


ERP_CHECKS = {
    "Find duplicate supplier invoices": """
SELECT s.supplier, i.invoice_number, COUNT(*) AS copies
FROM Invoices i JOIN Suppliers s USING(supplier_id)
GROUP BY i.supplier_id, s.supplier, i.invoice_number HAVING COUNT(*) > 1
ORDER BY s.supplier, i.invoice_number""",
    "Reconcile invoice totals with line items": """
SELECT i.invoice_id, i.amount_inr AS billed_inr,
       COALESCE(SUM(l.quantity*l.unit_price_inr),0) AS calculated_inr,
       i.amount_inr-COALESCE(SUM(l.quantity*l.unit_price_inr),0) AS difference_inr
FROM Invoices i LEFT JOIN Invoice_Lines l USING(invoice_id)
GROUP BY i.invoice_id, i.amount_inr
HAVING COUNT(l.line_id)=0 OR difference_inr <> 0 ORDER BY i.invoice_id""",
    "Find payments without an invoice": """
SELECT p.payment_id, p.invoice_id, p.amount_inr
FROM Payments p LEFT JOIN Invoices i USING(invoice_id)
WHERE i.invoice_id IS NULL ORDER BY p.payment_id""",
    "Find overpaid invoices": "SELECT invoice_id, -balance_inr AS excess_inr FROM Payables WHERE balance_inr<0 ORDER BY invoice_id",
    "Find overdue invoices with no payment": """
SELECT invoice_id, due_on, balance_inr FROM Payables WHERE days_past_due>0 AND paid_inr=0 AND balance_inr>0
ORDER BY due_on, invoice_id""",
    "Find invoices above three times the average": """
SELECT invoice_id, amount_inr FROM Invoices WHERE amount_inr>3*(SELECT AVG(amount_inr) FROM Invoices)
ORDER BY amount_inr DESC""",
    "Find missing invoice references": "SELECT invoice_id FROM Invoices WHERE COALESCE(TRIM(invoice_number),'')='' ORDER BY invoice_id",
}
MUSIC_CHECKS = {
    "Reconcile invoice totals with line items": """
SELECT i.InvoiceId, i.Total, ROUND(SUM(l.UnitPrice*l.Quantity),2) AS calculated
FROM Invoice i LEFT JOIN InvoiceLine l USING(InvoiceId)
GROUP BY i.InvoiceId, i.Total
HAVING COUNT(l.InvoiceLineId)=0 OR ROUND(i.Total*100)<>SUM(ROUND(l.UnitPrice*100)*l.Quantity)
ORDER BY i.InvoiceId""",
    "Find tracks without an album": "SELECT TrackId, Name FROM Track WHERE AlbumId IS NULL ORDER BY TrackId",
}
OUTSTANDING = """SELECT s.supplier, SUM(p.balance_inr) AS outstanding_inr
FROM Payables p JOIN Suppliers s USING(supplier_id)
WHERE p.balance_inr>0 GROUP BY s.supplier_id, s.supplier"""
BALANCES = "Show outstanding payments by supplier"
THRESHOLD = "Which suppliers have outstanding payments exceeding ₹5 lakh?"
OVERDUE = "Show invoices overdue by more than 30 days"
PAYABLES = {
    BALANCES: OUTSTANDING + " ORDER BY outstanding_inr DESC, s.supplier",
    THRESHOLD: OUTSTANDING
    + " HAVING SUM(p.balance_inr)>500000 ORDER BY outstanding_inr DESC, s.supplier",
    OVERDUE: """SELECT invoice_id, supplier, days_past_due, balance_inr
FROM Payables JOIN Suppliers USING(supplier_id)
WHERE balance_inr>0 AND days_past_due>30 ORDER BY days_past_due DESC, invoice_id""",
    "Show total outstanding payments": "SELECT SUM(balance_inr) AS outstanding_inr FROM Payables WHERE balance_inr>0",
    "Which departments exceeded their 2025 budgets?": """
SELECT d.department, SUM(o.amount_inr) AS spend_inr, d.budget_inr, SUM(o.amount_inr)-d.budget_inr AS variance_inr
FROM Purchase_Orders o JOIN Departments d USING(department_id)
WHERE o.ordered_on >= '2025-01-01' AND o.ordered_on < '2026-01-01'
GROUP BY d.department_id, d.department, d.budget_inr HAVING variance_inr>0 ORDER BY variance_inr DESC""",
    "How many invoices are overdue?": "SELECT COUNT(*) AS overdue_invoices FROM Payables WHERE days_past_due>0 AND balance_inr>0",
    "How many invoices are there?": "SELECT COUNT(*) AS invoices FROM Invoices",
    "Show monthly purchasing spend": "SELECT SUBSTR(ordered_on,1,7) AS month, SUM(amount_inr) AS spend_inr FROM Purchase_Orders GROUP BY month ORDER BY month",
}
COUNTRIES = "Show the top 5 countries by revenue"
REGIONS = "Show revenue by region"


def revenue(database, years):
    if database == "ERP":
        dim, amount, source, date = (
            "region",
            "amount_inr",
            "Sales_Orders JOIN Customers USING(customer_id)",
            "ordered_on",
        )
    else:
        dim, amount, source, date = "BillingCountry", "Total", "Invoice", "InvoiceDate"
    if len(years) == 2:
        expr = ", ".join(
            f"ROUND(SUM(CASE WHEN SUBSTR({date},1,4)='{year}' THEN {amount} ELSE 0 END),2) AS sales_{year}"
            for year in years
        )
        metric = "sales_" + years[0]
    else:
        metric = "revenue_inr" if database == "ERP" else "revenue"
        expr = f"ROUND(SUM({amount}),2) AS {metric}"
    where = f" WHERE SUBSTR({date},1,4)='{years[0]}'" if len(years) == 1 else ""
    return f"SELECT {dim}, {expr} FROM {source}{where} GROUP BY {dim} ORDER BY {metric} DESC, {dim} LIMIT 5"


SALES = {
    REGIONS: revenue("ERP", []),
    "Show monthly revenue for 2025": "SELECT SUBSTR(ordered_on,1,7) AS month, SUM(amount_inr) AS revenue_inr FROM Sales_Orders WHERE ordered_on>='2025-01-01' GROUP BY month ORDER BY month",
    "Show the top 5 customers by revenue this quarter": """SELECT customer, SUM(amount_inr) AS revenue_inr
FROM Sales_Orders JOIN Customers USING(customer_id) WHERE ordered_on>='2025-10-01' AND ordered_on<'2026-01-01'
GROUP BY customer_id, customer ORDER BY revenue_inr DESC, customer LIMIT 5""",
    "Which items need reordering?": "SELECT item, on_hand, reorder_level FROM Inventory WHERE on_hand<reorder_level ORDER BY on_hand",
    "How many employees are there?": "SELECT COUNT(*) AS employees FROM Employees",
    "How many suppliers are there?": "SELECT COUNT(*) AS suppliers FROM Suppliers",
    "How many customers are there?": "SELECT COUNT(*) AS customers FROM Customers",
    "Show total revenue": "SELECT SUM(amount_inr) AS revenue_inr FROM Sales_Orders",
    "Show employee counts by department": "SELECT department, COUNT(employee_id) AS employees FROM Employees JOIN Departments USING(department_id) GROUP BY department ORDER BY department",
}
MUSIC = {
    COUNTRIES: revenue("Chinook", []),
    "Which genre generates the highest revenue?": """SELECT g.Name AS genre, ROUND(SUM(l.UnitPrice*l.Quantity),2) AS revenue
FROM InvoiceLine l JOIN Track t USING(TrackId) JOIN Genre g USING(GenreId)
GROUP BY g.GenreId,g.Name ORDER BY revenue DESC,genre LIMIT 1""",
    "Find the top 5 artists by total sales": """SELECT a.Name AS artist, ROUND(SUM(l.UnitPrice*l.Quantity),2) AS revenue
FROM InvoiceLine l JOIN Track t USING(TrackId) JOIN Album USING(AlbumId) JOIN Artist a USING(ArtistId)
GROUP BY a.ArtistId,a.Name ORDER BY revenue DESC,artist LIMIT 5""",
    "Calculate monthly revenue for 2013": "SELECT SUBSTR(InvoiceDate,1,7) AS month, ROUND(SUM(Total),2) AS revenue FROM Invoice WHERE SUBSTR(InvoiceDate,1,4)='2013' GROUP BY month ORDER BY month",
    "Which album contains the most tracks?": "SELECT Title, COUNT(*) AS tracks FROM Album JOIN Track USING(AlbumId) GROUP BY AlbumId,Title ORDER BY tracks DESC,Title LIMIT 1",
    "What is the average track price by genre?": "SELECT g.Name AS genre, ROUND(AVG(t.UnitPrice),2) AS average_price FROM Track t JOIN Genre g USING(GenreId) GROUP BY g.GenreId,g.Name ORDER BY genre",
    "How many tracks are available?": "SELECT COUNT(*) AS tracks FROM Track",
    "How many invoices are there?": "SELECT COUNT(*) AS invoices FROM Invoice",
    "How many customers are there?": "SELECT COUNT(*) AS customers FROM Customer",
    "Show total revenue": "SELECT ROUND(SUM(Total),2) AS revenue FROM Invoice",
    "How many albums are there?": "SELECT COUNT(*) AS albums FROM Album",
    "How many artists are there?": "SELECT COUNT(*) AS artists FROM Artist",
    "How many genres are there?": "SELECT COUNT(*) AS genres FROM Genre",
}


def checks(database, role):
    if database == UPLOAD:
        return upload_questions(role)[1]
    if database == "Chinook":
        return MUSIC_CHECKS
    return ERP_CHECKS if role != "Analyst" else {}


def examples(database, role):
    if database == UPLOAD:
        return upload_questions(role)[0]
    if database == "Chinook":
        return MUSIC
    return {**(PAYABLES if role != "Analyst" else {}), **SALES}


def normalize(question):
    return " ".join(question.lower().strip(" .?!").replace("five", "5").split())


def resolve(question, database, role, memory):
    """Resolve curated follow-ups against the last successful approved query."""
    candidates = {**examples(database, role), **checks(database, role)}
    if database == UPLOAD:
        # Sample-specific substitutions (e.g. "five" -> "5") can change column names.
        query = question.strip(" .?!").casefold()
        for title, sql in candidates.items():
            if title.strip(" .?!").casefold() == query:
                return title, sql
        return question, ""
    q = normalize(question)
    for title, sql in candidates.items():
        if normalize(title) == q:
            return title, sql.strip()
    if not memory:
        return question, ""
    previous = memory[-1]
    if previous["question"] == BALANCES and q in {"only above ₹5 lakh", "only above 500000"}:
        return THRESHOLD, candidates.get(THRESHOLD, "")
    base = REGIONS if database == "ERP" else COUNTRIES
    if previous["question"].startswith(base):
        years = re.findall(r"\b20\d\d\b", q)
        valid = {"ERP": {"2024", "2025"}, "Chinook": {str(y) for y in range(2009, 2014)}}[database]
        if len(years) == 1 and years[0] in valid:
            if re.fullmatch(
                r"(?:now )?(?:show )?(?:only )?(?:the results )?(?:for |in )?20\d\d", q
            ):
                return f"{base} in {years[0]}", revenue(database, years)
            prior = re.findall(r"\b20\d\d\b", previous["question"])
            if (
                prior
                and years[0] != prior[0]
                and re.fullmatch(r"compare (?:them |it )?with 20\d\d", q)
            ):
                years.insert(0, prior[0])
                return f"{base} in {' vs '.join(years)}", revenue(database, years)
    return question, ""
