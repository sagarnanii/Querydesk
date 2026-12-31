import json
from types import SimpleNamespace

import pytest

from sql_backend import model, nodes
from sql_backend.audit import events, mask_sql, redact, usage_summary
from sql_backend.catalog import BALANCES, COUNTRIES, ERP_CHECKS, THRESHOLD
from sql_backend.state import SQLGeneration
from sql_backend.workspace import Conversation


@pytest.fixture
def c(tmp_path):
    return Conversation(tmp_path, "test", "ERP", "Manager", "Offline")


def approve(c):
    assert c.pending and not c.state["approved_query"] and not c.state["result"]
    state = c.decide("approve", c.state["validated_query"])
    assert state["status"] == "success"
    return state


def test_approval_and_context(c):
    c.ask(BALANCES)
    assert "Outstanding balance" in c.state["glossary"]
    with pytest.raises(ValueError):
        c.ask("Another")
    assert approve(c)["result"]["row_count"] == 8
    with pytest.raises(ValueError):
        c.decide("approve", "SELECT 1")
    c.ask("Only above ₹5 lakh")
    assert c.state["resolved"] == THRESHOLD
    assert approve(c)["result"]["row_count"] == 6
    c.clear()
    assert c.ask("Only above ₹5 lakh")["status"] == "clarification"


def test_chinook_followup(tmp_path):
    c = Conversation(tmp_path, "test", "Chinook", "Analyst", "Offline")
    for q, row in [
        (COUNTRIES, ("USA", 523.06)),
        ("Now show only the results for 2013", ("USA", 85.14)),
        ("Compare them with 2012", ("USA", 85.14, 127.98)),
    ]:
        c.ask(q)
        assert approve(c)["result"]["rows"][0] == list(row)


def test_edit_revalidation_and_rejection(c):
    c.ask(BALANCES)
    edited = "SELECT COUNT(*) AS suppliers FROM Suppliers"
    c.decide("edit", edited)
    assert c.state["validated_query"] == edited
    assert approve(c)["result"]["rows"] == [[8]]
    c.ask(BALANCES)
    result = c.decide("approve", "SELECT 1")
    assert result["status"] == "rejected" and not result["result"]
    c.ask(BALANCES)
    result = c.decide("edit", "SELECT salary_inr FROM Employees")
    assert result["status"] == "error" and not result["approved_query"]
    c.ask(BALANCES)
    assert c.decide("reject", "")["status"] == "rejected"
    assert not c.state["result"]


def test_stale_scope_and_budget(c):
    c.ask(BALANCES)
    c.role = "Analyst"
    with pytest.raises(ValueError):
        c.decide("approve", c.state["query"])
    c.role = "Manager"
    for _ in range(4):
        c.decide("edit", "SELECT 1")
    assert c.state["status"] == "rejected" and not c.state["result"]


def test_reconciliation(c):
    title = "Reconcile invoice totals with line items"
    c.ask(title, kind="check", sql=ERP_CHECKS[title].strip())
    result = approve(c)
    assert [row[0] for row in result["result"]["rows"]] == [14, 97, 119]
    assert not result["memory"]
    assert "3 exception" in result["answer"]


@pytest.mark.parametrize(
    ("question", "status"),
    [
        ("hi", "conversation"),
        ("Give all primary keys", "metadata"),
        ("Delete the table", "rejected"),
        ("", "rejected"),
        ("x" * 4001, "rejected"),
        ("a\x00b", "rejected"),
        ("What about it?", "clarification"),
    ],
)
def test_no_execution(c, question, status):
    r = c.ask(question)
    assert r["status"] == status and not r["result"] and not r["approved_query"]


def test_audit_and_replay(c):
    c.ask(BALANCES)
    approve(c)
    c.ask("Repeat", kind="replay", sql=c.history[0]["approved_query"])
    c.decide("reject", "")
    log = events(c.audit, "Admin", "test")
    assert [r["event"] for r in log] == ["rejected", "pending", "success", "pending"]
    assert "Malabar Systems" not in str(log)
    assert not events(c.audit, "Admin", "unrelated")
    with pytest.raises(PermissionError):
        events(c.audit, "Analyst", "test")
    assert "sample@example.test" not in redact("email sample@example.test")
    assert "sensitive" not in mask_sql("SELECT 'sensitive' AS x /* sensitive */")


def test_live_repair_reapproval(tmp_path, monkeypatch):
    c = Conversation(tmp_path, "demo", "Chinook", "Analyst", "Live AI")
    sqls = iter(["SELECT missing FROM Track", "SELECT COUNT(*) FROM Track"])
    calls = []

    def reply(context, answer=False):
        obj = json.loads(context)
        calls.append(obj)
        if not answer:
            assert "Email" not in str(obj["database_schema"])
        usage = {"provider": "Groq", "model": "test", "tokens": 5, "cost": None}
        return (
            "3503 tracks"
            if answer
            else SQLGeneration(action="query", query=next(sqls), message="", explanation="")
        ), usage

    monkeypatch.setattr(model, "request", reply)
    c.ask("Count tracks")
    assert c.pending and c.state["attempts"] == 2 and calls[1]["previous_error"]
    assert len(calls) == 2
    r = approve(c)
    assert r["answer"] == "3503 tracks"
    assert usage_summary(r["usage"])[1:] == (15, None)


def test_live_retry_limit(tmp_path, monkeypatch):
    def invalid(*_):
        return SQLGeneration(
            action="query", query="SELECT * FROM unknown", message="", explanation=""
        ), {"provider": "Groq", "model": "test", "tokens": 1, "cost": 0}

    monkeypatch.setattr(model, "request", invalid)
    c = Conversation(tmp_path, "test", "ERP", "Manager", "Live AI")
    r = c.ask("fail")
    assert r["status"] == "error" and r["attempts"] == 3 and not r["result"]


def test_missing_credentials_and_fallback(monkeypatch):
    for key in ["GROQ_API_KEY", "GOOGLE_API_KEY"]:
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(RuntimeError):
        model.request("question")
    monkeypatch.setenv("GROQ_API_KEY", "dummy")
    assert model.configured() == ["Groq"]
    monkeypatch.setenv("GOOGLE_API_KEY", "dummy")
    monkeypatch.setenv("GEMINI_INPUT_USD_PER_MILLION", "1")
    monkeypatch.setenv("GEMINI_OUTPUT_USD_PER_MILLION", "3")

    def client(name):
        if name == "Groq":
            raise RuntimeError("provider unavailable")
        return SimpleNamespace(
            invoke=lambda _, **kwargs: SimpleNamespace(
                text="OK", usage_metadata={"total_tokens": 4, "input_tokens": 3, "output_tokens": 1}
            )
        )

    monkeypatch.setattr(model, "client", client)
    text, usage = model.request("context", answer=True)
    assert text == "OK" and usage["provider"] == "Gemini"
    assert usage["cost"] == pytest.approx(6 / 1_000_000)


def test_raw_approval_is_required():
    assert (
        nodes.execute_query(
            {"status": "approved", "approved_query": "SELECT 1", "validated_query": "SELECT 2"}
        )["status"]
        == "rejected"
    )


def test_execution_repair_requires_approval(tmp_path, monkeypatch):
    c = Conversation(tmp_path, "test", "ERP", "Manager", "Live AI")
    sqls = iter(["SELECT 1 AS x, 2 AS x", "SELECT 1 AS x"])

    def reply(context, answer=False):
        if answer:
            raise RuntimeError("unavailable")
        return SQLGeneration(action="query", query=next(sqls), message="", explanation=""), {
            "provider": "Groq",
            "model": "test",
            "tokens": 1,
            "cost": 0,
        }

    monkeypatch.setattr(model, "request", reply)
    c.ask("a query")
    c.decide("approve", c.state["query"])
    assert c.pending and not c.state["approved_query"] and c.state["attempts"] == 2
    assert "Local summary" in approve(c)["answer"]


def test_session_scope_remains_separate(c, tmp_path):
    c.ask(BALANCES)
    approve(c)
    other = Conversation(tmp_path, "other", "ERP", "Analyst", "Offline")
    assert other.ask("Only above ₹5 lakh")["status"] == "clarification"
    assert not other.state["memory"] and not other.state["result"]
    assert "Payables" not in other.state["schema"]
    assert "Outstanding balance" not in other.ask(BALANCES)["glossary"]


def test_failed_connection_does_not_expose_key(monkeypatch, caplog):
    secret = "fake_credential_12345"

    class Refusal(Exception):
        status_code = 401

    def failed_client(provider):
        raise Refusal(secret)

    monkeypatch.setattr(model, "client", failed_client)
    with pytest.raises(RuntimeError, match="rejected the key") as error:
        model.verify_key("Groq", secret)
    assert secret not in str(error.value) and secret not in caplog.text
    assert model._session_key.get() is None


@pytest.mark.parametrize("code", [500, 502, 503, 504])
def test_provider_recovers_on_transient_failure(monkeypatch, code):
    calls = []
    sleeps = []

    def invoke(provider, messages, answer):
        calls.append(provider)
        if len(calls) < 3:
            err = RuntimeError("private service response")
            err.code = code
            raise err
        return "answer", SimpleNamespace(usage_metadata={})

    monkeypatch.setattr(model, "configured", lambda: ["Gemini"])
    monkeypatch.setattr(model, "_invoke", invoke)
    monkeypatch.setattr(model.time, "sleep", sleeps.append)
    assert model.request("question")[0] == "answer"
    assert calls == ["Gemini"] * 3 and sleeps == [1, 2]


@pytest.mark.parametrize(
    ("status", "count", "message"),
    [(503, 3, "HTTP 503"), (429, 1, "quota"), (401, 1, "rejected"), (400, 1, "rejected")],
)
def test_nested_provider_status(monkeypatch, caplog, status, count, message):
    calls = []

    def invoke(provider, messages, answer):
        calls.append(provider)
        cause = RuntimeError("sensitive detail")
        cause.code = status
        raise RuntimeError("provider body") from cause

    monkeypatch.setattr(model, "configured", lambda: ["Gemini"])
    monkeypatch.setattr(model, "_invoke", invoke)
    monkeypatch.setattr(model.time, "sleep", lambda _: None)
    with pytest.raises(RuntimeError, match=message) as error:
        model.request("question")
    assert len(calls) == count
    assert "sensitive detail" not in str(error.value) + caplog.text


def test_completed_review_recovers_without_second_execution(c, monkeypatch):
    c.ask(BALANCES)
    pending = c.state.copy()
    captured = []
    c.decide("approve", pending["query"], on_rows=captured.append)
    assert captured[0]["row_count"] == 8
    c.state = pending
    c.history = []

    def no_execution(*args, **kwargs):
        pytest.fail("Recovery must use the saved result")

    monkeypatch.setattr(nodes, "run_sql", no_execution)
    assert c.recover_completed()
    assert not c.pending and c.state["result"]["row_count"] == 8
    assert not c.recover_completed()
    assert len(c.history) == 1


def test_waiting_approval_is_not_auto_approved(c):
    c.ask(BALANCES)
    assert not c.recover_completed()
    assert c.pending and not c.state["result"]


def test_flash_lite_selection_is_scoped():
    assert model.model_name("Gemini") == "gemini-3.5-flash-lite"
    with model.use_credentials(None, "gemini-3.6-flash"):
        assert model.model_name("Gemini") == "gemini-3.6-flash"
        assert model.model_name("Groq") == "openai/gpt-oss-120b"
    assert model.model_name("Gemini") == "gemini-3.5-flash-lite"


def test_explicit_context_for_free_form_followup(tmp_path, monkeypatch):
    c = Conversation(tmp_path, "test", "ERP", "Manager", "Live AI")
    saved = []

    def reply(context, answer=False):
        payload = json.loads(context)
        usage = {"provider": "Gemini", "model": "gemini-3.5-flash-lite", "tokens": 10, "cost": None}
        if answer:
            return "Done", usage
        saved.append(payload)
        if "last_approved" in payload:
            sql = "SELECT SUM(balance_inr) FROM (" + payload["last_approved"]["sql"] + ")"
        else:
            sql = "SELECT invoice_id, balance_inr FROM Payables WHERE balance_inr>0 AND days_past_due>60"
        return SQLGeneration(action="query", query=sql, message="", explanation=""), usage

    monkeypatch.setattr(model, "request", reply)
    c.ask("Show invoices overdue by more than 60 days")
    assert approve(c)["result"]["row_count"] == 48
    c.ask("What is the outstanding balance for those invoices?")
    assert "follow_up" in saved[1] and "previous_query" not in saved[1]
    assert approve(c)["result"]["rows"] == [[3754000]]


def test_skip_slow_summary_retries(monkeypatch):
    calls = []

    def unavailable(*args):
        calls.append(1)
        err = RuntimeError()
        err.code = 503
        raise err

    monkeypatch.setattr(model, "configured", lambda: ["Gemini"])
    monkeypatch.setattr(model, "_invoke", unavailable)
    with pytest.raises(RuntimeError, match="503"):
        model.request("sample", answer=True)
    assert len(calls) == 1
