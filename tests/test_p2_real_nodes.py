"""
Tests for the real P2 nodes: ``validate_intake`` and ``extract_documents``.
OWNER: P2.

The graph still uses the stubs by default, so these tests pass the real
functions in through ``run_application(..., overrides=REAL_P2)``. graph.py is
not edited. When the one-line swap in DEFAULT_NODES is merged, these tests keep
passing and the overrides become redundant.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

import f1.nodes.extraction as extraction
from f1.graph import run_application
from f1.nodes.extraction import extract_documents
from f1.nodes.intake import validate_intake
from f1.state import NODE_OWNED_KEYS, UNIVERSAL_KEYS, initial_state

REAL_P2 = {
    "validate_intake": validate_intake,
    "extract_documents": extract_documents,
}

ALL_SCENARIOS = (
    "low_risk",
    "medium_risk",
    "high_risk",
    "missing_document",
    "affordability_branch_failure",
    "credit_branch_failure",
    "low_extraction_confidence",
)


def _returned_keys(result: dict) -> set[str]:
    """Keys a node returned, excluding the audit keys every node may return."""
    return set(result) - UNIVERSAL_KEYS


def _trace(state: dict) -> list[str]:
    return [entry.node for entry in state["node_trace"]]


# ---------------------------------------------------------------------------
# End to end through the graph, using the real P2 nodes
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", ALL_SCENARIOS)
def test_real_p2_runs_every_scenario_to_an_outcome(scenarios, key):
    s = scenarios[key]
    state = run_application(
        s.applicant, s.documents,
        failure_injection=s.failure_injection,
        overrides=REAL_P2,
    )
    assert state["route"] in {
        "AUTO_RECOMMENDATION", "ADDITIONAL_CHECKS", "HUMAN_REVIEW", "REQUEST_DOCUMENTS",
    }


def test_low_risk_extracts_complete_evidence(scenarios):
    s = scenarios["low_risk"]
    state = run_application(s.applicant, s.documents, overrides=REAL_P2)
    assert state["intake_valid"] is True
    assert state["extraction_status"] == "complete"
    assert state["extracted_income"] == Decimal("85000.00")
    assert state["income_confidence"] == Decimal("1")


def test_missing_bank_statement_stops_before_analysis(scenarios):
    s = scenarios["missing_document"]
    state = run_application(s.applicant, s.documents, overrides=REAL_P2)
    assert state["intake_valid"] is False
    assert state["missing_documents"] == ["bank_statement"]
    assert state["route"] == "REQUEST_DOCUMENTS"
    assert state["outcome_node"] == "request_documents"
    # Financial analysis must never run on an incomplete file.
    assert "affordability_analysis" not in _trace(state)
    assert "extract_documents" not in _trace(state)


def test_thin_bank_statement_gives_low_confidence(scenarios):
    s = scenarios["low_extraction_confidence"]
    state = run_application(s.applicant, s.documents, overrides=REAL_P2)
    assert state["intake_valid"] is True
    assert state["extraction_status"] == "low_confidence"
    assert state["income_confidence"] == Decimal("0.65")
    assert state["route"] == "REQUEST_DOCUMENTS"


# ---------------------------------------------------------------------------
# validate_intake, called directly
# ---------------------------------------------------------------------------

def test_missing_declared_income_is_reported_never_zero(scenarios):
    s = scenarios["low_risk"]
    applicant = s.applicant.model_copy(update={"declared_monthly_income": None})
    out = validate_intake(initial_state(applicant, s.documents))
    assert out["intake_valid"] is False
    assert "declared_monthly_income" in out["missing_fields"]


def test_zero_page_bank_statement_counts_as_missing(scenarios):
    s = scenarios["low_risk"]
    docs = [
        d.model_copy(update={"pages": 0}) if d.doc_type == "bank_statement" else d
        for d in s.documents
    ]
    out = validate_intake(initial_state(s.applicant, docs))
    assert out["intake_valid"] is False
    assert "bank_statement" in out["missing_documents"]


def test_complete_application_is_valid(scenarios):
    s = scenarios["low_risk"]
    out = validate_intake(initial_state(s.applicant, s.documents))
    assert out["intake_valid"] is True
    assert out["missing_fields"] == []
    assert out["missing_documents"] == []
    assert out["intake_errors"] == []


def test_intake_injected_failure_is_reported_as_state(scenarios):
    s = scenarios["low_risk"]
    state = initial_state(s.applicant, s.documents, failure_injection=["validate_intake"])
    out = validate_intake(state)
    assert out["intake_valid"] is False
    assert any("injected" in err for err in out["intake_errors"])


def test_intake_returns_only_its_owned_keys(scenarios):
    s = scenarios["low_risk"]
    out = validate_intake(initial_state(s.applicant, s.documents))
    assert _returned_keys(out) == NODE_OWNED_KEYS["validate_intake"]


# ---------------------------------------------------------------------------
# extract_documents, called directly
# ---------------------------------------------------------------------------

def test_extraction_returns_only_its_owned_keys_with_decimal_money(scenarios):
    s = scenarios["low_risk"]
    out = extract_documents(initial_state(s.applicant, s.documents))
    assert _returned_keys(out) == NODE_OWNED_KEYS["extract_documents"]
    assert isinstance(out["extracted_income"], Decimal)
    assert isinstance(out["income_confidence"], Decimal)


def test_missing_bank_statement_is_partial_with_income_only(scenarios):
    s = scenarios["missing_document"]
    out = extract_documents(initial_state(s.applicant, s.documents))
    assert out["extraction_status"] == "partial"
    assert out["bank_summary"] is None
    assert out["income_confidence"] == Decimal("0.7")


def test_unreadable_pdfs_give_failed_and_never_zero(scenarios, tmp_path, monkeypatch):
    # Point the node at an empty folder: no PDF can be read.
    monkeypatch.setattr(extraction, "DOCUMENTS_DIR", tmp_path)
    s = scenarios["low_risk"]
    out = extract_documents(initial_state(s.applicant, s.documents))
    assert out["extraction_status"] == "failed"
    assert out["extracted_income"] is None
    assert out["income_confidence"] is None
    assert out["bank_summary"] is None


def test_extraction_injected_failure_is_reported_as_state(scenarios):
    s = scenarios["low_risk"]
    state = initial_state(s.applicant, s.documents, failure_injection=["extract_documents"])
    out = extract_documents(state)
    assert out["extraction_status"] == "failed"
    assert out["extracted_income"] is None
