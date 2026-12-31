"""Access policies for both catalog and execution. Roles come from the app, never the model."""

from .config import ROLES, TABLES

FINANCE = {"Invoices", "Invoice_Lines", "Payments", "Payables", "Purchase_Orders"}
PERSONAL = {
    "firstname",
    "lastname",
    "company",
    "address",
    "postalcode",
    "phone",
    "fax",
    "email",
    "billingaddress",
    "billingpostalcode",
    "employee_name",
    "salary_inr",
    "birthdate",
    "hiredate",
}


def tables_for(database, role):
    if database not in TABLES or role not in ROLES:
        raise ValueError("Invalid data access scope.")
    tables = TABLES[database]
    if role == "Analyst":
        tables = tables - FINANCE
    return sorted(tables)


def visible(table, column, role):
    table, column = table.lower(), column.lower()
    if role == "Admin":
        return True
    if table in {"employees", "employee"}:
        return column in {"employeeid", "employee_id", "department_id", "title", "reportsto", ""}
    if column == "budget_inr" and role == "Analyst":
        return False
    if column == "email" and role == "Manager" and table in {"customer", "customers", "suppliers"}:
        return True
    return column not in PERSONAL
