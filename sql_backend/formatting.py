"""Shared value formatting for charts and local summaries."""

import re


def label(column):
    text = column.replace("_", " ").capitalize()
    return re.sub(r"\binr\b", "(INR)", text, flags=re.IGNORECASE)


def display(value):
    if value is None:
        return "No value"
    if isinstance(value, (int, float)):
        return f"{value:,}".removesuffix(".0")
    return str(value)[:120]
