"""
Routing tests. OWNER: P1 (handed to P5 at integration).

Verifies that all four routes are reachable, that routing is deterministic,
that the documented precedence order holds, and that a failed or unreliable
analysis is never auto-recommended.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from f1.graph import OUTCOME_NODES, ROUTE_TO_NODE, run_application
from f1.nodes.stubs import ROUTER_PRECEDENCE, risk_router, risk_scorer
from f1.state import EvidenceSummary
from f1.nodes.risk import ROUTER_PRECEDENCE, risk_router, risk_scorer


from conftest import advance, affordability, credit, make_applicant, make_documents, state_for

ALL_ROUTES = tuple(ROUTE_TO_NODE)


# ---------------------------------------------------------------------------
# All four routes are reachable end to end
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key,expected_route,expected_node", [
    ("low_risk", "AUTO_RECOMMENDATION", "auto_recommendation"),
    ("medium_risk", "ADDITIONAL_CHECKS", "additional_checks"),
    ("high_risk", "HUMAN_REVIEW", "human_review"),
    ("missing_document", "REQUEST_DOCUMENTS", "request_documents"),
])
def test_route_matches_expectation(runs, key, expected_route, expected_node):
    final = runs[key]
    assert final["route"] == expected_route
    assert final["outcome_node"] == expected_node
    assert expected_node in [e.node for e in final["node_trace"]]


def test_all_four_routes_are_exercised_by_the_fixture_set(runs):
    observed = {state["route"] for state in runs.values()}
    assert observed == set(ALL_ROUTES), f"routes never exercised: {set(ALL_ROUTES) - observed}"


def test_all_four_outcome_nodes_are_exercised(runs):
    observed = {state["outcome_node"] for state in runs.values()}
    assert observed == set(OUTCOME_NODES)


@pytest.mark.parametrize("key,band", [
    ("low_risk", "LOW"), ("medium_risk", "MEDIUM"), ("high_risk", "HIGH"),
])
def test_risk_band_matches_expectation(runs, key, band):
    assert runs[key]["risk_band"] == band


def test_scores_are_exactly_as_computed_by_the_documented_formula(runs):
    """Pinned so a change to the scoring stub or the policy is visible in CI."""
    assert runs["low_risk"]["risk_score"] == 14
    assert runs["medium_risk"]["risk_score"] == 40
    assert runs["high_risk"]["risk_score"] == 100


# ---------------------------------------------------------------------------
# Branch failures must never be auto-recommended
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", ["affordability_branch_failure", "credit_branch_failure"])
def test_single_branch_failure_goes_to_human_review(runs, key):
    final = runs[key]
    assert final["route"] == "HUMAN_REVIEW"
    assert final["risk_band"] == "INCOMPLETE"
    assert final["risk_score"] is None, "an incomplete analysis must not be scored"


def test_both_branches_failing_requests_documents(app, scenarios):
    sc = scenarios["low_risk"]
    final = run_application(
        sc.applicant, sc.documents,
        failure_injection=["affordability_analysis", "credit_history_analysis:timeout"],
        app=app,
    )
    assert final["route"] == "REQUEST_DOCUMENTS"
    assert final["outcome_node"] == "request_documents"
    assert final["risk_band"] == "INCOMPLETE"


def test_low_extraction_confidence_requests_documents(runs):
    final = runs["low_extraction_confidence"]
    assert final["extraction_status"] == "low_confidence"
    assert final["income_confidence"] < Decimal("0.70")
    assert final["route"] == "REQUEST_DOCUMENTS"
    assert final["risk_score"] is None


def test_failed_extraction_requests_documents(app, scenarios):
    sc = scenarios["low_risk"]
    final = run_application(
        sc.applicant, sc.documents,
        failure_injection=["extract_documents"], app=app,
    )
    assert final["extraction_status"] == "failed"
    assert final["route"] == "REQUEST_DOCUMENTS"


def test_conflicting_evidence_goes_to_human_review(app):
    """affordability passes while the credit file is adverse."""
    applicant = make_applicant(
        declared_monthly_income=Decimal("200000"),
        existing_monthly_debt=Decimal("1000"),
        requested_amount=Decimal("300000"),
        tenure_months=60,
        credit_profile=make_applicant().credit_profile.model_copy(update={
            "late_payments_12m": 5, "defaults_total": 2,
            "utilisation_pct": Decimal("95"), "enquiries_6m": 6,
        }),
    )
    final = run_application(applicant, make_documents(), app=app)
    evidence = final["evidence_summary"]
    assert evidence.conflicts, "expected the branches to disagree"
    assert final["route"] == "HUMAN_REVIEW"


def test_injected_router_failure_refers_to_a_human(app, scenarios):
    sc = scenarios["low_risk"]
    final = run_application(
        sc.applicant, sc.documents,
        failure_injection=["risk_router"], app=app,
    )
    assert final["route"] == "HUMAN_REVIEW"


def test_injected_scorer_failure_is_not_auto_recommended(app, scenarios):
    sc = scenarios["low_risk"]
    final = run_application(
        sc.applicant, sc.documents,
        failure_injection=["risk_scorer"], app=app,
    )
    assert final["risk_band"] == "INCOMPLETE"
    assert final["route"] != "AUTO_RECOMMENDATION"


# ---------------------------------------------------------------------------
# Router precedence, unit-tested without the graph
# ---------------------------------------------------------------------------

def _router_state(**over):
    base = {
        "evidence_summary": EvidenceSummary(analysis_complete=True),
        "income_confidence": Decimal("1.0000"),
        "risk_band": "LOW",
    }
    base.update(over)
    return state_for(**base)


def test_precedence_order_is_documented():
    assert ROUTER_PRECEDENCE == (
        "conflicting_evidence", "both_branches_unavailable",
        "low_extraction_confidence", "single_branch_unavailable", "risk_band",
    )


def test_conflict_outranks_everything():
    state = _router_state(
        evidence_summary=EvidenceSummary(
            analysis_complete=False, conflicts=("they disagree",),
            failed_branches=("affordability",),
        ),
        income_confidence=Decimal("0.10"),
    )
    assert risk_router(state)["route"] == "HUMAN_REVIEW"


def test_both_branches_unavailable_outranks_low_confidence():
    state = _router_state(
        evidence_summary=EvidenceSummary(
            analysis_complete=False,
            failed_branches=("affordability", "credit_history"),
        ),
        income_confidence=Decimal("0.10"),
    )
    assert risk_router(state)["route"] == "REQUEST_DOCUMENTS"


def test_low_confidence_outranks_single_branch_failure():
    state = _router_state(
        evidence_summary=EvidenceSummary(
            analysis_complete=False, failed_branches=("affordability",),
        ),
        income_confidence=Decimal("0.10"),
    )
    assert risk_router(state)["route"] == "REQUEST_DOCUMENTS"


def test_single_branch_failure_outranks_the_risk_band():
    state = _router_state(
        evidence_summary=EvidenceSummary(
            analysis_complete=False, missing_branches=("credit_history",),
        ),
        risk_band="LOW",
    )
    assert risk_router(state)["route"] == "HUMAN_REVIEW"


@pytest.mark.parametrize("band,route", [
    ("LOW", "AUTO_RECOMMENDATION"), ("MEDIUM", "ADDITIONAL_CHECKS"),
    ("HIGH", "HUMAN_REVIEW"), ("INCOMPLETE", "REQUEST_DOCUMENTS"),
])
def test_clean_evidence_maps_band_to_route(band, route):
    assert risk_router(_router_state(risk_band=band))["route"] == route


def test_missing_band_does_not_auto_recommend():
    assert risk_router(_router_state(risk_band=None))["route"] == "REQUEST_DOCUMENTS"


def test_router_always_records_a_reason():
    result = risk_router(_router_state())
    assert result["decision_reasons"], "every routing decision must be explainable"


# ---------------------------------------------------------------------------
# Determinism of routing
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", [
    "low_risk", "medium_risk", "high_risk", "missing_document",
    "affordability_branch_failure", "credit_branch_failure",
    "low_extraction_confidence",
])
def test_routing_is_deterministic_across_repeats(app, scenarios, key):
    sc = scenarios[key]
    routes = {
        run_application(sc.applicant, sc.documents,
                        failure_injection=sc.failure_injection, app=app)["route"]
        for _ in range(5)
    }
    assert len(routes) == 1, f"{key} routed inconsistently: {routes}"


def test_scorer_is_deterministic_on_identical_evidence():
    state = advance(state_for(), "validate_intake", "extract_documents",
                    "affordability_analysis", "credit_history_analysis",
                    "merge_evidence")
    scores = {risk_scorer(state)["risk_score"] for _ in range(5)}
    assert len(scores) == 1


# ---------------------------------------------------------------------------
# Explainability
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", [
    "low_risk", "medium_risk", "high_risk", "missing_document",
    "affordability_branch_failure", "credit_branch_failure",
    "low_extraction_confidence",
])
def test_every_outcome_is_explainable(runs, key):
    package = runs[key]["recommendation_package"]
    assert package.reasons, f"{key} produced no reasons"
    assert package.required_actions, f"{key} produced no required actions"
    assert package.policy_version
    assert package.disclaimer


# ---------------------------------------------------------------------------
# P5 Policy Version & Band Boundary Tests
# ---------------------------------------------------------------------------

def test_p5_policy_version_recorded(runs):
    assert runs["low_risk"]["policy_version"] == "0.2.0-educational"


@pytest.mark.parametrize("dti,points,aff_status,cred_status,expected_score,expected_band", [
    (Decimal("0.32"), 85, "pass", "clean", 21, "LOW"),
    (Decimal("0.35"), 70, "pass", "minor_adverse", 36, "MEDIUM"),
    (Decimal("0.46"), 55, "fail", "adverse", 71, "HIGH"),
])
def test_scorer_band_boundaries(dti, points, aff_status, cred_status, expected_score, expected_band):
    state = state_for(
        evidence_summary=EvidenceSummary(analysis_complete=True),
        income_confidence=Decimal("0.9500"),
        affordability=affordability(status=aff_status, dti_ratio=dti),
        credit_history=credit(status=cred_status, credit_points=points),
    )
    out = risk_scorer(state)
    assert out["risk_score"] == expected_score
    assert out["risk_band"] == expected_band

