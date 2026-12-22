"""
P4 credit-history tests. OWNER: P4.

Covers: the node contract, each flag, every status boundary, clamping and
truncation, the missing-profile path, the failure hook, fairness invariance,
parity with the P1 stub on the synthetic fixtures, and the graph run with this
node swapped in via ``compile_graph`` overrides.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from f1.graph import compile_graph, run_application
from f1.nodes import stubs
from f1.nodes.credit_history import (
    FLAG_CODES,
    band_status,
    credit_history_analysis,
    score_profile,
)
from f1.state import NODE_OWNED_KEYS, UNIVERSAL_KEYS, CreditProfile

from conftest import make_applicant, state_for

NODE = "credit_history_analysis"


def profile(**overrides) -> CreditProfile:
    """A clean synthetic profile; override any field per test."""
    base = dict(
        late_payments_12m=0,
        defaults_total=0,
        utilisation_pct=Decimal("20"),
        enquiries_6m=0,
        oldest_account_months=60,
    )
    base.update(overrides)
    return CreditProfile(**base)


def run_node(credit_profile: CreditProfile | None, **extra):
    applicant = make_applicant(credit_profile=credit_profile)
    return credit_history_analysis(state_for(applicant, **extra))


# ---------------------------------------------------------------------------
# Node contract
# ---------------------------------------------------------------------------

def test_returns_only_owned_keys():
    update = run_node(profile())
    allowed = NODE_OWNED_KEYS[NODE] | UNIVERSAL_KEYS
    assert set(update) <= allowed, sorted(set(update) - allowed)


def test_writes_its_own_branch_status_only():
    update = run_node(profile())
    assert update["branch_status"] == {"credit_history": "ok"}


def test_appends_exactly_one_trace_entry():
    update = run_node(profile())
    assert len(update["node_trace"]) == 1
    assert update["node_trace"][0].node == NODE


def test_points_are_an_int_within_range():
    result = run_node(profile(late_payments_12m=2))["credit_history"]
    assert isinstance(result.credit_points, int)
    assert 0 <= result.credit_points <= 100


# ---------------------------------------------------------------------------
# Clean profile and flags
# ---------------------------------------------------------------------------

def test_clean_profile_scores_full_marks_with_no_flags():
    result = run_node(profile())["credit_history"]
    assert result.status == "clean"
    assert result.credit_points == 100
    assert result.flags == ()
    assert result.reasons == (
        "no adverse credit indicators found in the synthetic profile",
    )


@pytest.mark.parametrize("kwargs, expected_points, expected_flag", [
    ({"late_payments_12m": 2}, 84, "late_payments"),
    ({"defaults_total": 1}, 70, "defaults"),
    ({"utilisation_pct": Decimal("50")}, 90, "high_utilisation"),
    ({"enquiries_6m": 3}, 91, "frequent_enquiries"),
])
def test_each_indicator_deducts_points_and_raises_its_flag(kwargs, expected_points, expected_flag):
    result = run_node(profile(**kwargs))["credit_history"]
    assert result.credit_points == expected_points
    assert expected_flag in result.flags


def test_thin_file_is_flagged_without_a_point_penalty():
    result = run_node(profile(oldest_account_months=6))["credit_history"]
    assert "thin_file" in result.flags
    assert result.credit_points == 100


def test_two_enquiries_are_penalised_but_not_flagged_as_frequent():
    result = run_node(profile(enquiries_6m=2))["credit_history"]
    assert result.credit_points == 94
    assert "frequent_enquiries" not in result.flags


def test_utilisation_at_threshold_is_not_flagged():
    result = run_node(profile(utilisation_pct=Decimal("30")))["credit_history"]
    assert "high_utilisation" not in result.flags
    assert result.credit_points == 100


def test_fractional_utilisation_truncates_not_rounds():
    # 31% -> 0.5 deduction -> 99.5 -> 99 (truncation, matching the P1 stub).
    result = run_node(profile(utilisation_pct=Decimal("31")))["credit_history"]
    assert result.credit_points == 99


def test_every_flag_code_is_documented_in_the_catalogue():
    from pathlib import Path

    doc = (Path(__file__).resolve().parents[1] / "docs" / "credit_flags.md").read_text(encoding="utf-8")
    for code in FLAG_CODES:
        assert f"`{code}`" in doc, f"{code} missing from docs/credit_flags.md"


def test_only_catalogued_flags_are_emitted():
    worst = profile(
        late_payments_12m=3, defaults_total=2, utilisation_pct=Decimal("95"),
        enquiries_6m=5, oldest_account_months=1,
    )
    result = run_node(worst)["credit_history"]
    assert set(result.flags) <= set(FLAG_CODES)
    assert set(result.flags) == set(FLAG_CODES)


def test_reasons_are_emitted_for_every_flag():
    worst = profile(
        late_payments_12m=1, defaults_total=1, utilisation_pct=Decimal("60"),
        enquiries_6m=3, oldest_account_months=2,
    )
    result = run_node(worst)["credit_history"]
    assert len(result.reasons) == len(result.flags) == 5


# ---------------------------------------------------------------------------
# Status bands and boundaries
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("kwargs, points, status", [
    ({"utilisation_pct": Decimal("70")}, 80, "clean"),          # exactly clean_min
    ({"utilisation_pct": Decimal("72")}, 79, "minor_adverse"),  # one below clean_min
    ({"late_payments_12m": 5}, 60, "minor_adverse"),            # exactly minor_adverse_min
    ({"utilisation_pct": Decimal("100"), "enquiries_6m": 2}, 59, "adverse"),  # one below
])
def test_status_boundaries(kwargs, points, status):
    result = run_node(profile(**kwargs))["credit_history"]
    assert result.credit_points == points
    assert result.status == status


def test_band_status_is_inclusive_at_the_lower_edge():
    assert band_status(80, 80, 60) == "clean"
    assert band_status(79, 80, 60) == "minor_adverse"
    assert band_status(60, 80, 60) == "minor_adverse"
    assert band_status(59, 80, 60) == "adverse"


def test_points_never_go_negative():
    result = run_node(profile(defaults_total=5, late_payments_12m=10))["credit_history"]
    assert result.credit_points == 0
    assert result.status == "adverse"


# ---------------------------------------------------------------------------
# Missing and failed inputs
# ---------------------------------------------------------------------------

def test_missing_profile_is_unavailable_not_zero():
    update = run_node(None)
    result = update["credit_history"]
    assert result.status == "unavailable"
    assert result.credit_points is None
    assert result.reasons == ("no credit profile was supplied with the application",)
    assert update["branch_status"] == {"credit_history": "ok"}


@pytest.mark.parametrize("mode", ["failed", "timeout"])
def test_injected_failure_is_reported_as_state(mode):
    state = state_for(
        failure_injection=[f"{NODE}:{mode}" if mode == "timeout" else NODE],
    )
    update = credit_history_analysis(state)
    assert update["credit_history"].status == "unavailable"
    assert update["credit_history"].credit_points is None
    assert update["branch_status"] == {"credit_history": mode}


# ---------------------------------------------------------------------------
# Fairness invariance: the result depends only on the credit profile
# ---------------------------------------------------------------------------

def test_name_identifiers_income_and_employment_do_not_change_the_result():
    cp = profile(late_payments_12m=1, utilisation_pct=Decimal("45"))
    a = make_applicant(credit_profile=cp, applicant_id="APP-A",
                       full_name="Synthetic Alpha", employment_type="salaried",
                       declared_monthly_income=Decimal("85000"))
    b = make_applicant(credit_profile=cp, applicant_id="APP-B",
                       full_name="Synthetic Beta", employment_type="contract",
                       declared_monthly_income=Decimal("20000"))
    ra = credit_history_analysis(state_for(a))["credit_history"]
    rb = credit_history_analysis(state_for(b))["credit_history"]
    assert ra == rb


def test_other_branch_outputs_do_not_change_the_result():
    cp = profile(late_payments_12m=2)
    baseline = run_node(cp)["credit_history"]

    state = state_for(make_applicant(credit_profile=cp))
    state.update({  # type: ignore[typeddict-item]
        "extracted_income": Decimal("1"),
        "income_confidence": Decimal("0.01"),
        "extraction_status": "failed",
    })
    assert credit_history_analysis(state)["credit_history"] == baseline


def test_scoring_helper_takes_only_a_credit_profile():
    """The pure helper cannot see applicant-level data by construction."""
    import inspect

    params = list(inspect.signature(score_profile).parameters)
    assert params == ["profile"]


# ---------------------------------------------------------------------------
# Parity with the P1 stub on every synthetic scenario
# ---------------------------------------------------------------------------

def test_matches_the_p1_stub_on_every_fixture(scenarios):
    """Behaviour-preserving port: the synthetic routes must not change.

    Delete this test together with ``stubs.credit_history_analysis``.
    """
    for key, sc in scenarios.items():
        state = state_for(sc.applicant, sc.documents)
        mine = credit_history_analysis(state)["credit_history"]
        theirs = stubs.credit_history_analysis(state)["credit_history"]
        assert mine == theirs, f"{key} differs from the stub"


# ---------------------------------------------------------------------------
# Graph integration: this node swapped in via the override seam
# ---------------------------------------------------------------------------

def test_graph_routes_match_fixtures_with_this_node_installed(scenarios):
    app = compile_graph({NODE: credit_history_analysis})
    for key, sc in scenarios.items():
        if not sc.expected_route:
            continue
        final = run_application(sc.applicant, sc.documents,
                                failure_injection=sc.failure_injection, app=app)
        assert final["route"] == sc.expected_route, key
