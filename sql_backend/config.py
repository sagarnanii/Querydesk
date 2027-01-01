from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
DATABASES = {"ERP": DATA / "enterprise.db", "Chinook": DATA / "Chinook.db"}
UPLOAD = "Upload"
TABLES = {
    UPLOAD: {"dataset"},
    "ERP": {
        "Departments",
        "Employees",
        "Suppliers",
        "Purchase_Orders",
        "Invoices",
        "Invoice_Lines",
        "Payments",
        "Payables",
        "Customers",
        "Sales_Orders",
        "Inventory",
    },
    "Chinook": {
        "Album",
        "Artist",
        "Customer",
        "Employee",
        "Genre",
        "Invoice",
        "InvoiceLine",
        "MediaType",
        "Playlist",
        "PlaylistTrack",
        "Track",
    },
}
ROLES = ("Analyst", "Manager", "Admin")
ALLOWED_FUNCTIONS = frozenset(
    [
        "count",
        "sum",
        "avg",
        "min",
        "max",
        "round",
        "abs",
        "lower",
        "upper",
        "length",
        "substr",
        "coalesce",
        "ifnull",
        "nullif",
        "strftime",
        "date",
        "datetime",
        "julianday",
        "trim",
        "like",
        "cast",
        "total",
        "group_concat",
        "row_number",
        "rank",
        "dense_rank",
        "lag",
        "lead",
    ]
)
MAX_ROWS = 50
QUERY_TIMEOUT = 5
MAX_ATTEMPTS = 3
MAX_EDITS = 3
MAX_QUESTION_LENGTH = 4000
MAX_RESULT_BYTES = 30000
