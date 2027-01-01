"""Replay reviewed Flash-Lite cases through the approval workflow without any API calls."""

import json
from pathlib import Path

import pytest

from evaluations.complex_reference import reference
from sql_backend import model
from sql_backend.state import SQLGeneration
from sql_backend.workspace import Conversation

CASES = json.loads((Path(__file__).parents[1] / "evaluations" / "complex_cases.json").read_text())
CHAINS = [
    ("regions", "top_two"),
    ("suppliers", "share", "partial"),
    ("exceptions", "signed_absolute", "with_lines", "no_matches"),
    ("large_orders", "large_orders_2024"),
]


def test_all_recorded_queries_covered():
    assert list(CASES) == [key for chain in CHAINS for key in chain] == list(reference())


@pytest.mark.parametrize("chain", CHAINS, ids=[chain[0] for chain in CHAINS])
def test_reviewed_queries_and_followups(chain, tmp_path, monkeypatch):
    expected = reference()
    chat = Conversation(tmp_path, "replay", "ERP", "Manager", "Live AI")
    prior = []

    def replay(context, answer=False):
        payload = json.loads(context)
        assert payload["question"] == case["question"]
        usage = {"provider": "Gemini", "model": "recorded", "tokens": None, "cost": None}
        if answer:
            assert payload["rows"] == expected[key]
            assert payload["database"] == "ERP"
            assert payload["prior_questions"] == [turn["question"] for turn in prior]
            assert payload["sql_query"] == case["sql"]
            assert not payload["truncated"]
            if case["answer"] is None:
                raise RuntimeError("Summary unavailable")
            return case["answer"], usage
        assert payload.get("last_approved") == (prior[-1] if prior else None)
        assert payload.get("earlier_approved", []) == prior[:-1]
        return SQLGeneration(action="query", query=case["sql"], message="", explanation=""), usage

    monkeypatch.setattr(model, "request", replay)
    for key in chain:
        case = CASES[key]
        chat.ask(case["question"])
        assert chat.pending and chat.state["attempts"] == 1
        assert chat.state["validated_query"] == case["sql"]
        state = chat.decide("approve", case["sql"])
        assert state["status"] == "success"
        assert state["result"]["rows"] == expected[key]
        assert not state["result"]["truncated"]
        if key == "no_matches":
            assert "Local summary" in state["answer"]
            assert "Invoice count  0" in state["answer"]
            assert "Total absolute difference (INR)  0" in state["answer"]
            assert "Average absolute difference (INR)  No value" in state["answer"]
        prior.append({"question": case["question"], "sql": case["sql"]})
