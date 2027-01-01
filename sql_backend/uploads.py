"""Import a bounded text table into a session-owned, in-memory SQLite database."""

import csv
import io
import math
import re
import sqlite3
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from .permissions import visible

MAX_MB = 5
MAX_COLUMNS = 64
MAX_RECORDS = 50_000
MAX_CELLS = 500_000


@dataclass(frozen=True, repr=False)
class Dataset:
    image: bytes
    columns: tuple[tuple[str, str, str], ...]  # Original name, SQL name, type
    count: int

    def permitted(self, role):
        return [(name, kind) for _, name, kind in self.columns if visible("dataset", name, role)]


_active = ContextVar("active_dataset", default=None)


@contextmanager
def use_dataset(dataset):
    token = _active.set(dataset)
    try:
        yield
    finally:
        _active.reset(token)


def active_dataset():
    dataset = _active.get()
    if dataset is None:
        raise ValueError("Upload a dataset in this session first.")
    return dataset


def _headers(fields):
    used = {"rowid", "_rowid_", "oid"}
    names = []
    for index, raw in enumerate(fields, 1):
        name = re.sub(r"[^\w]+", "_", raw.lower()).strip("_") or f"column_{index}"
        if name[0].isdigit():
            name = "col_" + name
        base = name[:60]
        name = base
        suffix = 2
        while name in used:
            name = f"{base}_{suffix}"
            suffix += 1
        names.append(name)
        used.add(name)
    return names


def _number_type(value):
    # Keep padded codes and large identifiers exact, and mixed columns as text.
    if not re.fullmatch(
        r"[+-]?(?:(?:0|[1-9][0-9]*)(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value
    ):
        return "TEXT"
    if len(value) > 64 or not math.isfinite(float(value)):
        return "TEXT"
    if any(c in value for c in ".Ee"):
        return "REAL"
    return "INTEGER" if -(2**63) <= int(value) < 2**63 else "TEXT"


def import_dataset(filename, contents):
    extension = Path(filename).suffix.lower()
    if extension not in {".csv", ".tsv"}:
        raise ValueError("Choose a CSV or TSV file.")
    if len(contents) > MAX_MB * 1024 * 1024:
        raise ValueError(f"Choose a file no larger than {MAX_MB} MB.")
    try:
        text = contents.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("Save the file as UTF-8 CSV or TSV and try again.") from None
    if "\x00" in text:
        raise ValueError("Expected a UTF-8 text file without null bytes.")
    stream = io.StringIO(text, newline="")
    delimiter = "\t" if extension == ".tsv" else ","
    if extension == ".csv":
        first = stream.readline(16_385)
        if len(first) > 16_384:
            raise ValueError("The header is too long.")
        stream.seek(0)
        # Ignore separators inside quoted header names.
        header = re.sub(r'"[^"]*"', "", first)
        if "," not in header:
            delimiter = "\t" if "\t" in header else ";" if ";" in header else ","
    reader = csv.reader(stream, delimiter=delimiter, strict=True)
    rows = []
    try:
        fields = next(reader, [])
        if not any(f.strip() for f in fields) or len(fields) > MAX_COLUMNS:
            raise ValueError(f"Use a header with 1 to {MAX_COLUMNS} columns.")
        if any(len(f) > 160 for f in fields):
            raise ValueError("Use column names of at most 160 characters.")
        names = _headers(fields)
        kinds = [None] * len(fields)
        for row in reader:
            if not row:
                continue
            if len(row) != len(fields):
                raise ValueError(
                    f"Line {reader.line_num} has {len(row)} fields. Expected {len(fields)}."
                )
            if len(rows) >= MAX_RECORDS or (len(rows) + 1) * len(fields) > MAX_CELLS:
                raise ValueError("Use at most 50,000 rows and 500,000 cells.")
            if sum(len(v.encode()) for v in row) > 60_000:
                raise ValueError(f"Line {reader.line_num} is too large. Use shorter values.")
            for i, val in enumerate(row):
                value = val.strip()
                if not value:
                    row[i] = None
                elif kinds[i] != "TEXT":
                    kind = _number_type(value)
                    if kinds[i] != "REAL" or kind == "TEXT":
                        kinds[i] = kind
            rows.append(row)
    except csv.Error:
        raise ValueError(f"Malformed or oversized field near line {reader.line_num}.") from None
    if not rows:
        raise ValueError("Include a header and at least one row of data.")
    columns = tuple((raw, name, kind or "TEXT") for raw, name, kind in zip(fields, names, kinds))
    definitions = ", ".join(f'"{name}" {kind}' for _, name, kind in columns)
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute(f"CREATE TABLE dataset ({definitions})")
        db.executemany(f"INSERT INTO dataset VALUES ({','.join('?' for _ in columns)})", rows)
        db.commit()
        return Dataset(db.serialize(), columns, len(rows))


def upload_questions(role):
    columns = active_dataset().permitted(role)
    if not columns:
        return {}, {}
    projection = ", ".join(f'"{name}"' for name, _ in columns)
    questions = {
        "Show the first 10 rows": f"SELECT {projection} FROM dataset LIMIT 10",
        "How many rows are there?": "SELECT COUNT(*) AS row_count FROM dataset",
    }
    dimensions = [name for name, kind in columns if kind == "TEXT"]
    measures = [
        name
        for name, kind in columns
        if kind != "TEXT" and name != "id" and not name.endswith("_id")
    ]

    def alias(name):
        occupied = {key for key, _ in columns}
        while name in occupied:
            name += "_2"
        return name

    for measure in measures if dimensions else []:
        dim = dimensions[0]
        questions[f"Total {measure} by {dim}"] = (
            f'SELECT "{dim}", SUM("{measure}") AS {alias("total_" + measure)} FROM dataset '
            f'GROUP BY "{dim}" ORDER BY 2 DESC, 1'
        )
    for name in measures:
        questions[f"Summarize {name}"] = (
            f'SELECT COUNT("{name}") AS non_empty, MIN("{name}") AS minimum, '
            f'MAX("{name}") AS maximum, AVG("{name}") AS average, SUM("{name}") AS total FROM dataset'
        )
    for name, _ in columns:
        questions[f"Count rows by {name}"] = (
            f'SELECT "{name}", COUNT(*) AS {alias("frequency")} FROM dataset GROUP BY "{name}" ORDER BY 2 DESC, 1'
        )
    missing = " OR ".join(f'"{name}" IS NULL' for name, _ in columns)
    rules = {
        "Find rows with missing values": f"SELECT {projection} FROM dataset WHERE {missing}",
        "Find duplicate rows": f"SELECT {projection}, COUNT(*) AS {alias('copies')} FROM dataset GROUP BY {projection} HAVING COUNT(*) > 1",
    }
    return questions, rules
