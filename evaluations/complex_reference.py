"""Independent ERP control totals. Use raw rows, calendar dates and integer INR."""

from collections import Counter, defaultdict
from contextlib import closing
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from sql_backend.connection import get_connection


def pct(change, base):
    return float((Decimal(change) * 100 / base).quantize(Decimal(".01"), rounding=ROUND_HALF_UP))


def reference():
    with closing(get_connection("ERP")) as db:
        customers = dict(db.execute("SELECT customer_id, region FROM Customers"))
        revenue = defaultdict(Counter)
        large_orders = defaultdict(list)
        for customer, day, amount in db.execute(
            "SELECT customer_id, ordered_on, amount_inr FROM Sales_Orders"
        ):
            day = date.fromisoformat(day)
            if amount >= 100000:
                large_orders[customers[customer]].append((day.year, amount))
            if day.month >= 10:
                revenue[customers[customer]][day.year] += amount

        def regional_orders(year=None):
            output = []
            for region, orders in large_orders.items():
                values = [amount for y, amount in orders if year is None or year == y]
                if values:
                    output.append([region, sum(values), len(values)])
            return sorted(output, key=lambda row: -row[1])

        regions = []
        for region, sales in revenue.items():
            old, new = sales[2024], sales[2025]
            regions.append([region, old, new, pct(new - old, old)])
        regions.sort(key=lambda r: -r[-1])
        top = regions[:2]
        old, new = sum(r[1] for r in top), sum(r[2] for r in top)
        suppliers = dict(db.execute("SELECT supplier_id,supplier FROM Suppliers"))
        payments = Counter()
        for invoice, amount in db.execute("SELECT invoice_id,amount_inr FROM Payments"):
            payments[invoice] += amount
        lines = Counter()
        for invoice, qty, price in db.execute(
            "SELECT invoice_id,quantity,unit_price_inr FROM Invoice_Lines"
        ):
            lines[invoice] += qty * price
        overdue = defaultdict(list)
        exceptions = []
        for invoice, supplier, due, billed in db.execute(
            "SELECT invoice_id,supplier_id,due_on,amount_inr FROM Invoices"
        ):
            days = (date(2025, 12, 31) - date.fromisoformat(due)).days
            balance = billed - payments[invoice]
            if balance > 0 and days > 90:
                overdue[suppliers[supplier]].append((balance, payments[invoice]))
            if billed != lines[invoice]:
                exceptions.append(
                    [invoice, suppliers[supplier], billed, lines[invoice], billed - lines[invoice]]
                )
        exceptions.sort()
        ranked = sorted(
            [[s, len(items), sum(row[0] for row in items)] for s, items in overdue.items()],
            key=lambda row: (-row[-1], row[0]),
        )
        leaders = ranked[:3]
        partial = [b for name, _, _ in leaders for b, paid in overdue[name] if paid > 0]
        total = sum(row[-1] for row in ranked)
        subtotal = sum(row[-1] for row in leaders)
        with_lines = [row[-1] for row in exceptions if row[0] in lines]
        large = [abs(diff) for diff in with_lines if abs(diff) > 1000]
        return {
            "regions": regions,
            "top_two": [[old, new, pct(new - old, old)]],
            "suppliers": leaders,
            "share": [[subtotal, total, pct(subtotal, total)]],
            "partial": [[len(partial), sum(partial)]],
            "exceptions": exceptions,
            "signed_absolute": [
                [sum(row[-1] for row in exceptions), sum(abs(row[-1]) for row in exceptions)]
            ],
            "with_lines": [[sum(with_lines), sum(map(abs, with_lines))]],
            "no_matches": [[len(large), sum(large), sum(large) / len(large) if large else None]],
            "large_orders": regional_orders(),
            "large_orders_2024": regional_orders(2024),
        }


if __name__ == "__main__":
    for key, value in reference().items():
        print(key, value)
