"""Generate the reproducible 2025-12-31 demo snapshot. All amounts are whole INR."""

import random
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

SCHEMA = """
CREATE TABLE Departments(department_id INTEGER PRIMARY KEY, department TEXT, budget_inr INTEGER);
CREATE TABLE Employees(employee_id INTEGER PRIMARY KEY, department_id INTEGER REFERENCES Departments,
    employee_name TEXT, email TEXT, salary_inr INTEGER);
CREATE TABLE Suppliers(supplier_id INTEGER PRIMARY KEY, supplier TEXT, city TEXT, email TEXT);
CREATE TABLE Purchase_Orders(po_id INTEGER PRIMARY KEY, supplier_id INTEGER REFERENCES Suppliers,
    department_id INTEGER REFERENCES Departments, ordered_on TEXT, amount_inr INTEGER);
CREATE TABLE Invoices(invoice_id INTEGER PRIMARY KEY, po_id INTEGER REFERENCES Purchase_Orders,
    supplier_id INTEGER REFERENCES Suppliers, invoice_number TEXT, issued_on TEXT, due_on TEXT, amount_inr INTEGER);
CREATE TABLE Invoice_Lines(line_id INTEGER PRIMARY KEY, invoice_id INTEGER REFERENCES Invoices,
    quantity INTEGER, unit_price_inr INTEGER);
CREATE TABLE Payments(payment_id INTEGER PRIMARY KEY, invoice_id INTEGER REFERENCES Invoices,
    paid_on TEXT, amount_inr INTEGER);
CREATE TABLE Customers(customer_id INTEGER PRIMARY KEY, customer TEXT, region TEXT, email TEXT);
CREATE TABLE Sales_Orders(order_id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES Customers,
    ordered_on TEXT, amount_inr INTEGER);
CREATE TABLE Inventory(item_id INTEGER PRIMARY KEY, item TEXT, on_hand INTEGER, reorder_level INTEGER);
CREATE INDEX payments_invoice ON Payments(invoice_id);
CREATE INDEX lines_invoice ON Invoice_Lines(invoice_id);
CREATE VIEW Payables AS
SELECT i.invoice_id, i.invoice_number, i.supplier_id, i.issued_on, i.due_on, i.amount_inr,
       coalesce(p.paid_inr,0) AS paid_inr, i.amount_inr-coalesce(p.paid_inr,0) AS balance_inr,
       CAST(julianday('2025-12-31')-julianday(i.due_on) AS INTEGER) AS days_past_due
FROM Invoices i LEFT JOIN (SELECT invoice_id, SUM(amount_inr) AS paid_inr FROM Payments GROUP BY invoice_id) p
ON i.invoice_id=p.invoice_id;
"""
SUPPLIERS = [
    "Deccan Components",
    "Cobalt Logistics",
    "Malabar Systems",
    "Indus Metals",
    "Aster Packaging",
    "Nila Industrial",
    "Kaveri Power",
    "Zenith Textiles",
]
CITIES = ["Hyderabad", "Pune", "Kochi", "Delhi", "Chennai", "Mumbai", "Mysuru", "Surat"]
DEPARTMENTS = ["Operations", "Technology", "Logistics", "Procurement", "Sales", "Facilities"]
PRODUCTS = [
    "Bearings",
    "Cables",
    "Adapters",
    "Housings",
    "Sensors",
    "Motors",
    "Switches",
    "Gaskets",
]


def build(path):
    rng = random.Random(760)
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(SCHEMA)
        db.executemany(
            "INSERT INTO Departments VALUES(?,?,?)",
            [(j, d, 2100000 + j * 340000) for j, d in enumerate(DEPARTMENTS, 1)],
        )
        for i in range(1, 49):
            db.execute(
                "INSERT INTO Employees VALUES(?,?,?,?,?)",
                (
                    i,
                    (i - 1) % 6 + 1,
                    f"Team member {i:02}",
                    f"staff{i}@example.test",
                    rng.randrange(40, 160) * 1000,
                ),
            )
        for i, (name, city, item) in enumerate(zip(SUPPLIERS, CITIES, PRODUCTS), 1):
            db.execute(
                "INSERT INTO Suppliers VALUES(?,?,?,?)", (i, name, city, f"vendor{i}@example.test")
            )
            db.execute("INSERT INTO Inventory VALUES(?,?,?,?)", (i, item, 7 * i, 20))
        for i in range(1, 25):
            db.execute(
                "INSERT INTO Customers VALUES(?,?,?,?)",
                (
                    i,
                    f"Account {i:02}",
                    ["North", "South", "East", "West"][i % 4],
                    f"buyer{i}@example.test",
                ),
            )
        start = date(2024, 1, 1)
        for i in range(1, 731):
            db.execute(
                "INSERT INTO Sales_Orders VALUES(?,?,?,?)",
                (
                    i,
                    rng.randint(1, 24),
                    str(start + timedelta(days=i)),
                    rng.randint(10, 240) * 1000,
                ),
            )
        for i in range(1, 193):
            supplier = (i - 1) % 8 + 1
            issued = date(2025, 1, 1) + timedelta(days=int((i - 1) * 1.88))
            amount = rng.randint(25, 160) * 1000 if i != 61 else 920000
            db.execute(
                "INSERT INTO Purchase_Orders VALUES(?,?,?,?,?)",
                (i, supplier, (i - 1) % 6 + 1, str(issued - timedelta(days=1)), amount),
            )
            # Two duplicated invoice references, two incorrect totals and a missing line set.
            number = i - 8 if i in (25, 82) else i
            db.execute(
                "INSERT INTO Invoices VALUES(?,?,?,?,?,?,?)",
                (
                    i,
                    i,
                    supplier,
                    f"INV-{number:04}",
                    str(issued),
                    str(issued + timedelta(days=30)),
                    amount,
                ),
            )
            if i != 119:
                db.execute(
                    "INSERT INTO Invoice_Lines VALUES(?,?,?,?)", (2 * i - 1, i, 2, amount // 4)
                )
                db.execute(
                    "INSERT INTO Invoice_Lines VALUES(?,?,?,?)",
                    (2 * i, i, 1, amount // 2 + (500 if i in (14, 97) else 0)),
                )
            if i % 5 and issued <= date(2025, 12, 21):
                paid = amount // 2 if i % 3 == 0 else amount
                db.execute(
                    "INSERT INTO Payments VALUES(?,?,?,?)",
                    (
                        2 * i - 1,
                        i,
                        str(issued + timedelta(days=10)),
                        paid + (700 if i == 23 else 0),
                    ),
                )
                if i % 6 == 0 and issued <= date(2025, 12, 11):
                    db.execute(
                        "INSERT INTO Payments VALUES(?,?,?,?)",
                        (2 * i, i, str(issued + timedelta(days=20)), amount // 2),
                    )
        # Deliberate unmatched payment for a referential integrity exercise.
        db.execute("INSERT INTO Payments VALUES(999,999,'2025-12-15',2500)")


if __name__ == "__main__":
    path = Path(__file__).with_name("enterprise.db")
    if path.exists():
        raise SystemExit("enterprise.db already exists. Move it before regenerating.")
    build(path)
