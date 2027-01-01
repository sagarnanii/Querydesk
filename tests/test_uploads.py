import json
import sqlite3
from contextlib import closing

import pytest
from streamlit.testing.v1 import AppTest

from sql_backend import audit, model
from sql_backend.config import ROOT, UPLOAD
from sql_backend.connection import get_connection
from sql_backend.state import SQLGeneration
from sql_backend.tools import run_sql, schema_for
from sql_backend.uploads import active_dataset, import_dataset, upload_questions, use_dataset
from sql_backend.workspace import Conversation

DELIVERIES = b"Hub,Delivery Days,Parcels\nPune,2,80\nKochi,4,110\nPune,3,65\nKochi,1,40\n"


def test_readonly_and_permissions():
    data = import_dataset(
        "cities.csv",
        b'\xef\xbb\xbfCity,City,select,PostalCode,Email,Price,Code,Notes\n"Nova, CA",test,8,007,secret,4.75,0042,\n',
    )
    with use_dataset(data):
        schema = schema_for(UPLOAD, "Manager")["dataset"]["columns"]
        assert [c["name"] for c in schema] == ["city", "city_2", "select", "price", "code", "notes"]
        query = 'SELECT city, "select", price, code, notes FROM dataset'
        assert run_sql(query, UPLOAD, "Manager")["rows"] == [("Nova, CA", 8, 4.75, "0042", None)]
        for denied in (
            "SELECT email FROM dataset",
            "SELECT * FROM dataset",
            "SELECT * FROM Suppliers",
            "DELETE FROM dataset",
        ):
            assert run_sql(denied, UPLOAD, "Manager")["status"] == "error"
        with closing(get_connection(UPLOAD)) as db, pytest.raises(sqlite3.OperationalError):
            db.execute("DELETE FROM dataset")
    with pytest.raises(ValueError, match="session"):
        active_dataset()


@pytest.mark.parametrize(
    "file, body",
    [
        ("test.xls", b"example"),
        ("test.csv", b""),
        ("test.csv", b"just headers\n"),
        ("test.csv", b"x,y\n1,2,3"),
        ("test.csv", b'x,y\n"open,ended'),
        ("test.csv", b"\xff\xfe"),
        ("test.csv", b"bad\x00input"),
        ("test.csv", b"x," * 65 + b"last\n"),
        ("test.csv", b"x\n" + b"1\n" * 50001),
        ("test.csv", b"x\n" + b"1" * 5242880),
    ],
)
def test_invalid_files(file, body):
    with pytest.raises(ValueError):
        import_dataset(file, body)


@pytest.mark.parametrize(
    "filename,content",
    [
        ("test.csv", DELIVERIES),
        ("text.tsv", b"Plan\tStatus\na\tOK\na\tOK\nb\t\n"),
        ("numbers.csv", b"Cost;Units\n1.5;3\n5;4"),
        ("one.csv", b"id\n100\n"),
        ("reserved.csv", b"from,order,select,group,price\nA,a,3,4,5.5"),
        ("collisions.csv", b"total_amount,amount,frequency,copies\napple,8,4,2"),
    ],
)
def test_generated_questions(filename, content):
    with use_dataset(import_dataset(filename, content)):
        questions, rules = upload_questions("Manager")
        assert len(questions) >= 3
        for query in [*questions.values(), *rules.values()]:
            result = run_sql(query, UPLOAD, "Manager")
            assert result["status"] == "success", (query, result)


def test_approval_is_bound_to_session_and_no_persistence(tmp_path):
    def create(session, rows):
        return Conversation(
            tmp_path,
            session,
            UPLOAD,
            "Manager",
            "Offline",
            dataset=import_dataset("same.csv", rows),
        )

    first = create("a", DELIVERIES)
    second = create("b", b"Hub,Delivery Days,Parcels\nOther,2,5")
    for chat in [first, second]:
        chat.ask("Total parcels by hub")
        assert chat.pending and not chat.state["result"]
    for chat, rows in [(second, [["Other", 5]]), (first, [["Kochi", 150], ["Pune", 145]])]:
        with use_dataset(second.dataset):
            assert chat.decide("approve", chat.state["query"])["result"]["rows"] == rows
        chat.clear()
    assert not list(tmp_path.iterdir())


def test_unseen_live_schema_and_followup(tmp_path, monkeypatch):
    calls = []

    def generate(message, answer=False):
        payload = json.loads(message)
        calls.append(payload)
        usage = {"provider": "Gemini", "model": "stub", "tokens": 1, "cost": None}
        if answer:
            return "Kochi", usage
        assert "Pune" not in message and "Kochi" not in message
        assert list(payload["database_schema"]) == ["dataset"]
        assert not payload["glossary"]
        if "last_approved" in payload:
            sql = "SELECT SUM(total) AS combined FROM (" + payload["last_approved"]["sql"] + ")"
        else:
            sql = "SELECT hub, SUM(parcels) AS total FROM dataset GROUP BY hub ORDER BY total DESC"
        return SQLGeneration(action="query", query=sql, explanation="", message=""), usage

    monkeypatch.setattr(model, "request", generate)
    chat = Conversation(
        tmp_path, "one", UPLOAD, "Manager", "Live AI", dataset=import_dataset("new.csv", DELIVERIES)
    )
    chat.ask("Rank hubs by parcels")
    assert len(calls) == 1
    assert chat.decide("approve", chat.state["query"])["result"]["rows"] == [
        ["Kochi", 150],
        ["Pune", 145],
    ]
    chat.ask("How many parcels did those hubs handle together?")
    assert len(calls) == 3
    assert chat.decide("approve", chat.state["query"])["result"]["rows"] == [[295]]
    assert not list(tmp_path.iterdir())


def test_ui_replace_and_remove(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "runtime_dir", lambda: tmp_path)
    monkeypatch.setenv("ANALYST_FIXED_ROLE", "Manager")
    ui = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()

    def click(label):
        next(b for b in ui.button if b.label.startswith(label)).click().run()
        assert not ui.exception and not ui.error

    click("Upload dataset")
    ui.file_uploader[0].upload("delivery.csv", DELIVERIES, "text/csv").run()
    assert not ui.exception and not ui.error
    assert "Audit" not in ui.radio(key="page").options
    click("Total delivery_days by hub")
    click("Approve")
    assert ui.metric[0].value == "2"
    ui.radio(key="page").set_value("Schema").run()
    click("Review 10-row preview")
    assert ui.text_area and not ui.metric
    old = ui.session_state["conversation"].thread
    ui.file_uploader[0].upload("delivery.csv", b"month,units\nJan,7", "text/csv").run()
    assert not ui.exception and not ui.text_area and not ui.metric
    assert ui.session_state["conversation"].thread != old
    assert not ui.session_state["conversation"].history
    ui.radio(key="page").set_value("Ask").run()
    click("Total units by month")
    click("Approve")
    assert ui.session_state["conversation"].state["result"]["rows"] == [["Jan", 7]]
    ui.file_uploader[0].clear().run()
    assert "conversation" not in ui.session_state and "dataset" not in ui.session_state
    assert not ui.exception and not ui.metric
    ui.selectbox(key="source").select("ERP").run()
    click("Show outstanding payments")


def test_uploaded_quality_and_example_results():
    data = import_dataset("deliveries.csv", (ROOT / "data" / "deliveries.csv").read_bytes())
    with use_dataset(data):

        def rows(query):
            return run_sql(query, UPLOAD, "Manager")["rows"]

        assert rows(
            "SELECT hub, SUM(parcels) AS n FROM dataset GROUP BY hub ORDER BY n DESC LIMIT 1"
        ) == [("Kochi", 150)]
        assert rows(
            "SELECT SUM(parcels) FROM dataset WHERE hub=(SELECT hub FROM dataset GROUP BY hub ORDER BY SUM(parcels) DESC LIMIT 1) AND delivery_days>2"
        ) == [(110,)]
    with use_dataset(import_dataset("example.csv", b"area,qty\nYork,1\nYork,1\nBath,\n")):
        _, checks = upload_questions("Manager")
        assert rows(checks["Find rows with missing values"]) == [("Bath", None)]
        assert rows(checks["Find duplicate rows"]) == [("York", 1, 2)]
