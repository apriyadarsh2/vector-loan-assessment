"""
P6 tests - outcome nodes, packaging, failure paths and the demo. OWNER: P6.

Covers:
  * each outcome node in isolation (owned keys, explainability, non-committal
    wording, graceful injected-failure handling);
  * ``package_output`` guarantees (every mandatory field, tolerates all-None,
    never binding language, carries assumptions / evidence / trace);
  * at least five failure-path scenarios, each ending in a valid route AND a
    valid package;
  * the P6 synthetic fixture set routes to its pre-registered labels;
  * the demo core (``f1.demo``) runs headlessly and the three scripted cases
    complete end to end.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from f1.demo import (
    SCRIPTED_DEMOS,
    load_demo_scenarios,
    presentation,
    run_and_present,
    run_scenario,
)
from f1.fixtures import load_scenarios
from f1.graph import run_application
from f1.nodes import outcomes
from f1.state import (
    NODE_OWNED_KEYS,
    UNIVERSAL_KEYS,
    EvidenceSummary,
    RecommendationPackage,
)

from conftest import advance, affordability, credit, make_applicant, make_documents, state_for

BANNED_WORDS = ("approved", "rejected", "declined")

P6_FIXTURE = "data/synthetic/p6_failure_cases.json"
P6_KEYS = (
    "incomplete_missing_income",
    "incomplete_missing_documents",
    "both_branches_unavailable",
    "single_branch_timeout_referral",
    "router_failure_referral",
)


# ---------------------------------------------------------------------------
# Fixtures for this module
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def p6_scenarios():
    return load_scenarios(P6_FIXTURE)


@pytest.fixture(scope="module")
def p6_runs(app, p6_scenarios):
    return {
        key: run_application(sc.applicant, sc.documents,
                             failure_injection=sc.failure_injection, app=app)
        for key, sc in p6_scenarios.items()
    }


def _low_state():
    """A completed, low-risk state at the moment the router has just run."""
    return advance(state_for(), "validate_intake", "extract_documents",
                   "affordability_analysis", "credit_history_analysis",
                   "merge_evidence", "risk_scorer", "risk_router")


# ---------------------------------------------------------------------------
# Outcome nodes - owned keys
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("node_name,fn", [
    ("auto_recommendation", outcomes.auto_recommendation),
    ("additional_checks", outcomes.additional_checks),
    ("human_review", outcomes.human_review),
    ("request_documents", outcomes.request_documents),
    ("package_output", outcomes.package_output),
])
def test_outcome_node_returns_only_owned_keys(node_name, fn):
    returned = set(fn(_low_state()))
    allowed = NODE_OWNED_KEYS[node_name] | UNIVERSAL_KEYS
    assert returned <= allowed, f"{node_name} leaked {sorted(returned - allowed)}"


@pytest.mark.parametrize("node_name,fn", [
    ("auto_recommendation", outcomes.auto_recommendation),
    ("additional_checks", outcomes.additional_checks),
    ("human_review", outcomes.human_review),
    ("request_documents", outcomes.request_documents),
])
def test_every_outcome_node_sets_itself_and_appends_one_trace_entry(node_name, fn):
    result = fn(_low_state())
    assert result["outcome_node"] == node_name
    assert len(result["node_trace"]) == 1
    assert result["node_trace"][0].node == node_name
    assert result["required_actions"], "an outcome must list at least one action"
    assert result["decision_reasons"], "an outcome must record at least one reason"


# ---------------------------------------------------------------------------
# auto_recommendation - the one outcome that must not read as an approval
# ---------------------------------------------------------------------------

def test_auto_recommendation_is_not_an_approval():
    result = outcomes.auto_recommendation(_low_state())
    text = " ".join(result["required_actions"] + result["decision_reasons"]).lower()
    for word in BANNED_WORDS:
        assert word not in text
    assert any("human" in a.lower() for a in result["required_actions"]), (
        "the lowest-risk outcome must state that a human confirms the decision"
    )


# ---------------------------------------------------------------------------
# additional_checks - checks are derived from the evidence, not boilerplate
# ---------------------------------------------------------------------------

def test_additional_checks_lists_marginal_affordability_action():
    state = state_for(affordability=affordability("marginal", dti_ratio=Decimal("0.42")))
    actions = outcomes.additional_checks(state)["required_actions"]
    assert any("tenure" in a.lower() or "marginal" in a.lower() for a in actions)


def test_additional_checks_surfaces_each_credit_flag():
    state = state_for(credit_history=credit("minor_adverse", credit_points=65,
                                            flags=("late_payments", "high_utilisation")))
    actions = outcomes.additional_checks(state)["required_actions"]
    assert any("late_payments" in a for a in actions)
    assert any("high_utilisation" in a for a in actions)


# ---------------------------------------------------------------------------
# human_review - builds a reviewer case summary and remediation
# ---------------------------------------------------------------------------

def test_human_review_includes_a_case_summary():
    state = _low_state()
    actions = outcomes.human_review(state)["required_actions"]
    assert any("case summary" in a.lower() for a in actions)
    assert any("underwriter" in a.lower() for a in actions)


def test_human_review_asks_to_rerun_a_failed_branch():
    state = state_for(evidence_summary=EvidenceSummary(
        analysis_complete=False, failed_branches=("credit_history",)))
    actions = outcomes.human_review(state)["required_actions"]
    assert any("credit_history" in a for a in actions)


def test_human_review_asks_to_reconcile_a_conflict():
    state = state_for(evidence_summary=EvidenceSummary(
        analysis_complete=False, conflicts=("the branches disagree",)))
    actions = outcomes.human_review(state)["required_actions"]
    assert any("reconcile" in a.lower() for a in actions)


# ---------------------------------------------------------------------------
# request_documents - reachable from BOTH invalid intake and the router
# ---------------------------------------------------------------------------

def test_request_documents_from_invalid_intake_has_no_evidence_summary():
    """The invalid-intake entry point: no evidence_summary exists at all."""
    state = state_for(
        intake_valid=False,
        missing_documents=["bank_statement"],
        missing_fields=["declared_monthly_income"],
        intake_errors=["mandatory documents are missing: bank_statement"],
    )
    assert state.get("evidence_summary") is None
    result = outcomes.request_documents(state)
    assert result["route"] == "REQUEST_DOCUMENTS"
    actions = result["required_actions"]
    assert any("bank_statement" in a for a in actions)
    assert any("declared_monthly_income" in a for a in actions)


def test_request_documents_from_router_both_branches_down():
    state = state_for(evidence_summary=EvidenceSummary(
        analysis_complete=False,
        failed_branches=("affordability", "credit_history")))
    result = outcomes.request_documents(state)
    assert result["route"] == "REQUEST_DOCUMENTS"
    assert result["required_actions"]


def test_request_documents_always_writes_the_route():
    # Even with nothing outstanding recorded, it must set a route and an action.
    result = outcomes.request_documents(state_for())
    assert result["route"] == "REQUEST_DOCUMENTS"
    assert result["required_actions"]


# ---------------------------------------------------------------------------
# Graceful injected-failure handling in every P6 node
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("node_name,fn", [
    ("auto_recommendation", outcomes.auto_recommendation),
    ("additional_checks", outcomes.additional_checks),
    ("human_review", outcomes.human_review),
    ("request_documents", outcomes.request_documents),
])
def test_injected_outcome_failure_still_produces_valid_owned_output(node_name, fn):
    state = state_for(failure_injection=[node_name])
    result = fn(state)
    assert set(result) <= NODE_OWNED_KEYS[node_name] | UNIVERSAL_KEYS
    assert result["outcome_node"] == node_name
    assert result["required_actions"]
    assert result["node_trace"][0].status == "failed"


def test_injected_package_failure_still_produces_a_conservative_package():
    state = _low_state()
    # drive the LOW outcome node then package with an injected failure
    state = advance_outcome(state, "auto_recommendation")
    state["failure_injection"] = ["package_output"]
    result = outcomes.package_output(state)
    package = result["recommendation_package"]
    assert package is not None
    assert package.final_approval is False
    assert "underwriter" in package.recommendation.lower()
    assert result["node_trace"][0].status == "failed"


# ---------------------------------------------------------------------------
# package_output guarantees
# ---------------------------------------------------------------------------

def advance_outcome(state, node_name):
    """Apply one outcome node's update to a state (mirrors graph reducers)."""
    fn = getattr(outcomes, node_name)
    update = fn(state)
    for key, value in update.items():
        if key in ("node_trace", "decision_reasons", "required_actions"):
            state[key] = list(state.get(key, [])) + list(value)
        elif key == "timestamps":
            merged = dict(state.get(key, {}))
            merged.update(value)
            state[key] = merged
        else:
            state[key] = value
    return state


def test_package_contains_every_mandatory_field():
    state = advance_outcome(_low_state(), "auto_recommendation")
    package = outcomes.package_output(state)["recommendation_package"]
    assert package.application_id
    assert package.run_id
    assert package.policy_version
    assert package.route
    assert package.recommendation
    assert package.reasons
    assert package.required_actions
    assert package.assumptions, "the package must carry the illustrative assumptions"
    assert package.trace, "the package must carry the node trace"
    assert package.disclaimer
    assert package.final_approval is False


def test_package_tolerates_all_none_decision_fields():
    """The invalid-intake path reaches package_output with band/score/route None."""
    state = state_for(outcome_node="request_documents")
    # no risk_band, risk_score, route, evidence_summary set
    package = outcomes.package_output(state)["recommendation_package"]
    assert package.risk_band is None
    assert package.risk_score is None
    assert package.evidence is None
    assert package.evidence_complete is False
    assert package.final_approval is False
    assert package.recommendation  # still populated


def test_package_evidence_projection_has_no_float():
    state = advance_outcome(_low_state(), "auto_recommendation")
    package = outcomes.package_output(state)["recommendation_package"]
    assert package.evidence is not None
    aff = package.evidence.get("affordability")
    assert aff is not None
    for value in aff.values():
        assert not isinstance(value, float), "a float leaked into the package"
    assert isinstance(aff["dti_ratio"], str)


def test_package_recommendation_is_never_binding_language():
    for outcome in ("auto_recommendation", "additional_checks",
                    "human_review", "request_documents"):
        text = outcomes.RECOMMENDATION_TEXT[outcome].lower()
        for word in BANNED_WORDS:
            assert word not in text


# ---------------------------------------------------------------------------
# Failure-path scenarios: each ends in a VALID route and a VALID package
# (this is the "at least 5 failure-path tests" deliverable)
# ---------------------------------------------------------------------------

VALID_ROUTES = {"AUTO_RECOMMENDATION", "ADDITIONAL_CHECKS",
                "HUMAN_REVIEW", "REQUEST_DOCUMENTS"}


@pytest.mark.parametrize("key", P6_KEYS)
def test_p6_failure_scenario_ends_in_a_valid_route_and_package(p6_runs, key):
    final = p6_runs[key]
    assert final["route"] in VALID_ROUTES
    package = final["recommendation_package"]
    assert package is not None
    assert package.final_approval is False
    assert package.required_actions
    assert package.reasons


@pytest.mark.parametrize("key", P6_KEYS)
def test_p6_scenario_reaches_its_preregistered_route(p6_runs, p6_scenarios, key):
    assert p6_runs[key]["route"] == p6_scenarios[key].expected_route
    assert p6_runs[key]["risk_band"] == p6_scenarios[key].expected_band


def test_injected_outcome_failure_through_the_graph_still_completes(app, scenarios):
    """A failure injected into the terminal outcome node still yields a package."""
    sc = scenarios["low_risk"]
    final = run_application(sc.applicant, sc.documents,
                            failure_injection=["auto_recommendation"], app=app)
    assert final["route"] == "AUTO_RECOMMENDATION"
    assert final["recommendation_package"] is not None
    assert final["recommendation_package"].final_approval is False
    # the outcome node recorded a failure but the run still produced output
    statuses = {e.node: e.status for e in final["node_trace"]}
    assert statuses["auto_recommendation"] == "failed"


def test_injected_package_failure_through_the_graph_still_completes(app, scenarios):
    sc = scenarios["high_risk"]
    final = run_application(sc.applicant, sc.documents,
                            failure_injection=["package_output"], app=app)
    package = final["recommendation_package"]
    assert package is not None
    assert package.final_approval is False
    assert "underwriter" in package.recommendation.lower()


# ---------------------------------------------------------------------------
# No output ever approves or rejects - across the full combined fixture set
# ---------------------------------------------------------------------------

def test_no_demo_scenario_output_contains_binding_language(app):
    """Text search over recommendation + required_actions for every scenario."""
    scenarios = load_demo_scenarios()
    for key, sc in scenarios.items():
        final = run_scenario(sc, app=app)
        package = final["recommendation_package"]
        blob = (package.recommendation + " "
                + " ".join(package.required_actions)).lower()
        for word in BANNED_WORDS:
            assert word not in blob, f"{word!r} appears in {key} output"
        assert package.final_approval is False


# ---------------------------------------------------------------------------
# Determinism of P6 wording
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", ["both_branches_unavailable", "single_branch_timeout_referral"])
def test_p6_outputs_are_deterministic(app, p6_scenarios, key):
    sc = p6_scenarios[key]
    runs = [run_application(sc.applicant, sc.documents,
                            failure_injection=sc.failure_injection, app=app)
            for _ in range(3)]
    first = runs[0]["recommendation_package"]
    for other in runs[1:]:
        pkg = other["recommendation_package"]
        assert pkg.recommendation == first.recommendation
        assert pkg.required_actions == first.required_actions
        assert pkg.reasons == first.reasons
        assert pkg.route == first.route


# ---------------------------------------------------------------------------
# Demo core (f1.demo) - headless, no Streamlit required
# ---------------------------------------------------------------------------

def test_demo_loads_every_fixture_file():
    scenarios = load_demo_scenarios()
    # the seven analytical scenarios plus P6's five
    assert "low_risk" in scenarios
    for key in P6_KEYS:
        assert key in scenarios


def test_presentation_view_has_the_full_package_schema(app):
    view = run_and_present("low_risk", app=app)
    for field in ("route", "reasons", "evidence", "assumptions",
                  "policy_version", "trace", "disclaimer", "required_actions"):
        assert field in view
    assert view["route"] == "AUTO_RECOMMENDATION"
    assert view["final_approval"] is False
    assert view["trace"][0]["node"] == "validate_intake"
    assert view["trace"][-1]["node"] == "package_output"


@pytest.mark.parametrize("key,_title", list(SCRIPTED_DEMOS))
def test_scripted_demo_cases_run_end_to_end(app, key, _title):
    view = run_and_present(key, app=app)
    assert view["route"] in VALID_ROUTES
    assert view["route_matches_expectation"], (
        f"{key} did not reach its expected route {view['expected_route']}"
    )
    assert view["required_actions"]


def test_presentation_rejects_a_run_with_no_package(app, scenarios):
    """Guard: presentation must not silently paper over a missing package."""
    final = dict(run_scenario(scenarios["low_risk"], app=app))
    final["recommendation_package"] = None
    with pytest.raises(RuntimeError):
        presentation(final, None)
