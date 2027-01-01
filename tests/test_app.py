import sqlite3
from contextlib import closing

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from data.build_erp import build
from evaluations.run import evaluate
from sql_backend import audit
from sql_backend.config import DATABASES, ROOT
from sql_backend.formatting import label
from sql_backend.visualization import chart_options, csv_bytes, figure


@pytest.fixture
def ui(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "runtime_dir", lambda: tmp_path)
    monkeypatch.delenv("ANALYST_FIXED_ROLE", raising=False)
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
    assert not app.exception
    return app


def widget(items, name):
    return next(item for item in items if item.label.startswith(name))


def click(ui, name):
    widget(ui.button, name).click().run()
    assert not ui.exception and not ui.error


def select(ui, name, option):
    widget(ui.selectbox, name).select(option).run()
    assert not ui.exception


def navigate(ui, page):
    ui.radio(key="page").set_value(page).run()
    assert not ui.exception


def test_ui_ask_chart_followup_and_replay(ui):
    click(ui, "Show outstanding")
    assert not ui.metric
    click(ui, "Approve")
    assert ui.metric[0].value == "8" and len(ui.get("plotly_chart")) == 1
    select(ui, "Chart", "Donut")
    assert len(ui.get("plotly_chart")) == 1
    click(ui, "Follow up")
    assert "500000" in ui.text_area[0].value
    click(ui, "Approve")
    assert ui.metric[0].value == "6"
    navigate(ui, "History")
    click(ui, "Review again")
    assert ui.text_area
    click(ui, "Reject")
    click(ui, "New conversation")
    assert not ui.text_area and not ui.metric


def test_ui_permissions_and_pending(ui):
    click(ui, "Show outstanding")
    select(ui, "Demo role", "Analyst")
    assert not ui.text_area
    navigate(ui, "Data quality")
    assert ui.info and "Manager" in ui.info[0].value
    navigate(ui, "Schema")
    select(ui, "6 available", "Employees")
    click(ui, "Review 10-row")
    assert "salary" not in ui.text_area[0].value
    ui.text_area[0].set_value("SELECT salary_inr FROM Employees").run()
    assert widget(ui.button, "Approve").disabled
    widget(ui.button, "Validate edit").click().run()
    assert ui.error and not ui.metric
    select(ui, "Demo role", "Admin")
    navigate(ui, "Audit")
    assert len(ui.dataframe[0].value) >= 4
    select(ui, "Demo role", "Manager")
    assert not ui.dataframe or ui.radio(key="page").value != "Audit"


def test_ui_quality_and_evaluation(ui):
    navigate(ui, "Data quality")
    select(ui, "Validation rule", "Reconcile invoice totals with line items")
    click(ui, "Review check")
    click(ui, "Approve")
    assert ui.metric[0].value == "3"
    assert list(ui.dataframe[0].value.invoice_id) == [14, 97, 119]
    select(ui, "Demo role", "Admin")
    navigate(ui, "Evaluation")
    click(ui, "Run 39")
    assert ui.metric[0].value == "39 / 39"
    assert ui.metric[2].value == "8 / 8"


def test_ui_fixed_role(tmp_path, monkeypatch):
    monkeypatch.setenv("ANALYST_FIXED_ROLE", "Analyst")
    monkeypatch.setattr(audit, "runtime_dir", lambda: tmp_path)
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=60).run()
    assert not app.exception and "Demo role" not in [s.label for s in app.selectbox]
    assert "Audit" not in app.radio(key="page").options


def test_result_labels_for_both_databases():
    assert label("BillingCountry") == "Billing country"
    assert label("InvoiceLineId") == "Invoice line ID"
    assert label("invoice_id") == "Invoice ID"
    assert label("remaining_balance_inr") == "Remaining balance (INR)"


def test_graph_options_and_csv():
    df = pd.DataFrame(
        {"month": ["2025-02", "2025-01"], "quantity": [3, 5], "amount_inr": [100, 10]}
    )
    opts, _, _ = chart_options(df)
    assert opts == ["Line", "Bar", "Donut", "Scatter"]
    for style in opts:
        chart = figure(df, style, "month" if style != "Scatter" else "quantity", ["amount_inr"])
        assert chart.data
    assert chart.layout.yaxis.automargin
    assert chart_options(df.head(1))[0] == ["KPI"]
    exported = csv_bytes(pd.DataFrame({"=alias": ["+1", "  =test", "@foo", "-3"]})).decode(
        "utf-8-sig"
    )
    assert all(line.startswith("'") for line in exported.splitlines())


def test_reference_suite():
    r = evaluate()
    assert r["matches"] == r["executed"] == r["count"] == 39
    assert r["blocked"] == r["probes"] == 8


def test_seed_reproducible(tmp_path):
    demo = tmp_path / "sample.db"
    build(demo)

    def dump(path):
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as db:
            return list(db.iterdump())

    assert dump(demo) == dump(DATABASES["ERP"])


def test_ui_form_submission_and_edits(ui):
    widget(ui.selectbox, "Examples").select("Show monthly revenue for 2025")
    click(ui, "Prepare SQL")
    assert "2025" in ui.text_area[0].value
    ui.text_area[0].set_value("SELECT COUNT(*) AS suppliers FROM Suppliers").run()
    click(ui, "Validate edit")
    assert ui.text_area and not ui.metric
    click(ui, "Approve")
    assert ui.dataframe[0].value.iloc[0, 0] == 8
    navigate(ui, "Schema")
    select(ui, "11 available", "Suppliers")
    click(ui, "Review 10-row")
    click(ui, "Approve")
    assert widget(ui.selectbox, "11 available").value == "Suppliers"


def test_ui_live_without_provider(ui, monkeypatch):
    for name in ("GROQ_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    widget(ui.radio, "Query engine").set_value("Live AI").run()
    assert ui.warning
    assert widget(ui.text_input, "Groq API key").value == ""
    widget(ui.button, "Test & connect").click().run()
    assert ui.error and not ui.exception and not ui.metric
    assert "single API key" in ui.error[0].value


@pytest.mark.parametrize("provider", ["Groq", "Gemini"])
def test_session_connect_and_free_form(ui, monkeypatch, tmp_path, provider):
    from types import SimpleNamespace

    from sql_backend import model
    from sql_backend.state import SQLGeneration

    for name in ("GROQ_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    calls = []

    class Stub:
        def with_structured_output(self, *args, **kwargs):
            def generate(messages):
                question = messages[1].content
                calls.append(question)
                if "supplier count" in question:
                    proposal = SQLGeneration(
                        action="query",
                        query="SELECT COUNT(*) FROM Suppliers",
                        message="",
                        explanation="Count suppliers",
                    )
                else:
                    proposal = SQLGeneration(
                        action="conversation", query="", message="Use a left join.", explanation=""
                    )
                return {"parsed": proposal, "raw": SimpleNamespace(usage_metadata={})}

            return SimpleNamespace(invoke=generate)

        def invoke(self, messages, **kwargs):
            calls.append(messages[1].content)
            return SimpleNamespace(text="There are eight suppliers.", usage_metadata={})

    def fake_client(name):
        assert name == provider
        return Stub()

    monkeypatch.setattr(model, "client", fake_client)
    widget(ui.radio, "Query engine").set_value("Live AI").run()
    widget(ui.radio, "Provider").set_value(provider).run()
    secret = "sample_key_for_local_testing_1234"
    widget(ui.text_input, provider + " API key").set_value(secret)
    click(ui, "Test & connect")
    assert not model.configured()
    assert len(calls) == 1 and "Suppliers" not in calls[0]
    widget(ui.text_input, "Question").set_value("How would I investigate missing data?")
    click(ui, "Ask AI")
    assert any("Use a left join" in t.value for t in ui.text)
    # Mimic Streamlit retaining an instance of an earlier version of the class.
    previous = ui.session_state["conversation"]
    ui.session_state["conversation"] = SimpleNamespace(**vars(previous))
    ui.run()
    assert not ui.exception
    assert ui.session_state["conversation"].thread == previous.thread
    assert ui.session_state["conversation"].history == previous.history
    widget(ui.text_input, "Question").set_value("Please give me the supplier count")
    click(ui, "Ask AI")
    assert ui.text_area and len(calls) == 3
    click(ui, "Approve")
    assert any("eight suppliers" in t.value for t in ui.text)
    assert not model.configured() and len(calls) == 4
    assert secret not in str(calls)
    for path in tmp_path.glob("*.db*"):
        assert secret.encode() not in path.read_bytes()
    click(ui, "Disconnect key")
    assert widget(ui.text_input, "Groq API key").value == ""
    assert not ui.metric


def test_failed_provider_question_can_be_edited(ui, monkeypatch):
    from sql_backend import model

    monkeypatch.setattr(model, "configured", lambda: ["Gemini"])

    def fail(*args, **kwargs):
        raise RuntimeError("Gemini server error (HTTP 503)")

    monkeypatch.setattr(model, "request", fail)
    widget(ui.radio, "Query engine").set_value("Live AI").run()
    widget(ui.text_input, "Question").set_value("show me the")
    widget(ui.button, "Ask AI").click().run()
    assert "503" in ui.error[0].value
    assert widget(ui.text_input, "Question").value == "show me the"
    assert not ui.metric and not ui.text_area


def test_all_single_row_metrics_are_visible(ui):
    click(ui, "Show outstanding")
    ui.text_area[0].set_value(
        "SELECT COUNT(*) AS invoice_count, COALESCE(SUM(amount_inr),0) AS total_inr, "
        "AVG(amount_inr) AS average_inr FROM Invoices WHERE 1=0"
    ).run()
    click(ui, "Validate edit")
    click(ui, "Approve")
    assert [(m.label, m.value) for m in ui.metric[3:]] == [
        ("Invoice count", "0"),
        ("Total (INR)", "0"),
        ("Average (INR)", "No value"),
    ]


def test_blocked_live_followup_is_editable(ui, monkeypatch):
    from sql_backend import model
    from sql_backend.state import SQLGeneration

    monkeypatch.setattr(model, "configured", lambda: ["Gemini"])
    attempts = []

    def blocked(payload):
        attempts.append(payload)
        query = "WITH ranked AS (SELECT 1 UNION SELECT 2) SELECT * FROM ranked"
        return SQLGeneration(action="query", query=query, message="", explanation=""), {
            "provider": "Gemini",
            "model": "test",
            "tokens": 1,
            "cost": None,
        }

    monkeypatch.setattr(model, "request", blocked)
    widget(ui.radio, "Query engine").set_value("Live AI").run()
    question = "Combine the two fastest growing regions"
    widget(ui.text_input, "Question").set_value(question)
    widget(ui.button, "Ask AI").click().run()
    assert not ui.exception and not ui.metric and not ui.text_area
    assert len(attempts) == 3 and "conditional aggregation" in attempts[1]
    assert "UNION" in ui.error[0].value
    assert widget(ui.text_input, "Question").value == question


def test_measure_selection():
    from sql_backend.visualization import default_measures

    frame = pd.DataFrame({"invoice_id": [1], "paid": [20]})
    assert chart_options(frame) == (["KPI"], ["invoice_id"], ["paid"])
    assert default_measures(["invoice_count", "outstanding_inr"]) == ["outstanding_inr"]
    assert default_measures(["sales_2024", "sales_2025", "growth"]) == ["sales_2024", "sales_2025"]
    assert default_measures(["subtotal_inr", "total_inr", "percentage"]) == [
        "subtotal_inr",
        "total_inr",
    ]
