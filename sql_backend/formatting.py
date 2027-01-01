"""Shared value formatting for charts and local summaries."""

import re


def label(column):
    # Chinook uses names such as BillingCountry. ERP uses snake_case.
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", column)
    text = words.replace("_", " ").capitalize()
    text = re.sub(r"\bid\b", "ID", text, flags=re.IGNORECASE)
    return re.sub(r"\binr\b", "(INR)", text, flags=re.IGNORECASE)


def display(value):
    if value is None:
        return "No value"
    if isinstance(value, (int, float)):
        return f"{value:,}".removesuffix(".0")
    return str(value)[:120]
