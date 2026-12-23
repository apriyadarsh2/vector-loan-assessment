"""Unit and integration tests for the P3 affordability module. OWNER: P3.

Policy values are never hard-coded in the assertions that depend on them:
the policy-dependent tests write a temporary policy file and point
``F1_POLICY_PATH`` at it, so a change to ``policy/policy.yaml`` cannot make
these tests silently pass for the wrong reason.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from conftest import make_applicant, make_documents, state_for
from f1.graph import compile_graph, run_application
from f1.nodes import stubs
from f1.nodes.affordability import (
    RATE_SOURCE_NOTE,
    affordability_analysis,
    classify_dti,
    monthly_instalment,
)
from f1.policy import DEFAULT_POLICY_PATH, POLICY_PATH_ENV, clear_policy_cache
from f1.state import AffordabilityResult, NODE_OWNED_KEYS, UNIVERSAL_KEYS

NODE = "affordability_analysis"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

@pytest.fixture
def policy_with(tmp_path, monkeypatch):
    """Write a temporary policy with some values changed, and point P1's loader at it.

    Usage: ``policy_with({("pricing", "nominal_annual_rate"): "0"})``.
    The loader cache is cleared on entry and exit so no test leaks a policy.
    """

    def _make(changes: dict[tuple[str, ...], Any]) -> Path:
        raw = yaml.safe_load(DEFAULT_POLICY_PATH.read_text(encoding="utf-8"))
        for path, value in changes.items():
            node = raw
            for key in path[:-1]:
                node = node[key]
            node[path[-1]] = value
        target = tmp_path / "policy.yaml"
        target.write_text(yaml.safe_dump(raw), encoding="utf-8")
        monkeypatch.setenv(POLICY_PATH_ENV, str(target))
        clear_policy_cache()
        return target

    yield _make
    clear_policy_cache()


def _run(state) -> dict[str, Any]:
    return affordability_analysis(state)


def _aff(out: dict[str, Any]) -> AffordabilityResult:
    return out["affordability"]


def _with_applicant(state, **updates: Any):
    """Replace fields on the applicant without re-validating (for invalid-value tests)."""
    state = dict(state)
    state["applicant"] = state["applicant"].model_copy(update=updates)
    return state


# ---------------------------------------------------------------------------
# Core calculation
# ---------------------------------------------------------------------------

def test_fixture_applicant_matches_hand_computed_values():
    """500k over 36 months at 12% gives EMI 16607.15; DTI and disposable follow."""
    out = _run(state_for())
    aff = _aff(out)
    assert aff.status == "pass"
    assert aff.monthly_repayment == Decimal("16607.15")
    assert aff.dti_ratio == Decimal("0.2895")          # (8000 + 16607.15) / 85000
    assert aff.disposable_income == Decimal("60392.85")  # 85000 - 24607.15
    assert out["branch_status"] == {"affordability": "ok"}


@pytest.mark.parametrize("principal, months", [
    (Decimal("500000"), 36),
    (Decimal("120000"), 12),
    (Decimal("2500000"), 240),
    (Decimal("75000.50"), 360),
])
def test_instalment_agrees_with_the_independent_reference_formula(principal, months):
    """Cross-check against P1's reference implementation in stubs.py."""
    assert monthly_instalment(principal, Decimal("0.12"), months) == \
        stubs.monthly_repayment(principal, Decimal("0.12"), months)


def test_zero_rate_is_principal_divided_by_months(policy_with):
    policy_with({("pricing", "nominal_annual_rate"): "0"})
    assert monthly_instalment(Decimal("36000"), Decimal("0"), 36) == Decimal("1000.00")
    aff = _aff(_run(state_for(make_applicant(requested_amount=Decimal("36000"), tenure_months=36))))
    assert aff.monthly_repayment == Decimal("1000.00")


def test_single_month_loan_is_the_principal_plus_one_month_interest():
    # 1000 at 12% over 1 month: r = 0.01, EMI = 1000 * 0.01 * 1.01 / 0.01 = 1010.00
    assert monthly_instalment(Decimal("1000"), Decimal("0.12"), 1) == Decimal("1010.00")


def test_rate_is_read_from_policy_not_hard_coded(policy_with):
    """Changing the policy rate changes the instalment, through load_policy()."""
    baseline = _aff(_run(state_for())).monthly_repayment
    policy_with({("pricing", "nominal_annual_rate"): "0.24"})
    higher = _aff(_run(state_for())).monthly_repayment
    assert higher > baseline
    assert higher == stubs.monthly_repayment(Decimal("500000"), Decimal("0.24"), 36)


def test_rate_source_is_disclosed_in_the_reasons():
    """The placeholder rate must never be presented as a product rate."""
    assert RATE_SOURCE_NOTE in _aff(_run(state_for())).reasons


def test_disposable_income_is_negative_when_obligations_exceed_income():
    applicant = make_applicant(declared_monthly_income=Decimal("20000"))
    aff = _aff(_run(state_for(applicant)))
    assert aff.disposable_income < 0
    assert aff.status == "fail"
    assert any("negative" in r for r in aff.reasons)


# ---------------------------------------------------------------------------
# Classification and thresholds
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("dti, expected", [
    (Decimal("0.1000"), "pass"),
    (Decimal("0.3500"), "pass"),       # boundary is inclusive
    (Decimal("0.3501"), "marginal"),
    (Decimal("0.4500"), "marginal"),   # boundary is inclusive
    (Decimal("0.4501"), "fail"),
    (Decimal("1.2000"), "fail"),
])
def test_classify_dti_uses_inclusive_boundaries(dti, expected):
    assert classify_dti(dti, Decimal("0.35"), Decimal("0.45")) == expected


@pytest.mark.parametrize("existing_debt, expected_dti, expected_status", [
    ("2500", "0.3500", "pass"),
    ("2501", "0.3501", "marginal"),
    ("3500", "0.4500", "marginal"),
    ("3501", "0.4501", "fail"),
])
def test_end_to_end_boundaries_with_a_round_instalment(
    policy_with, existing_debt, expected_dti, expected_status,
):
    """Rate 0 over 36 months on 36000 gives EMI exactly 1000.00, so DTI is exact."""
    policy_with({("pricing", "nominal_annual_rate"): "0"})
    applicant = make_applicant(
        requested_amount=Decimal("36000"), tenure_months=36,
        declared_monthly_income=Decimal("10000"),
        existing_monthly_debt=Decimal(existing_debt),
    )
    aff = _aff(_run(state_for(applicant)))
    assert aff.monthly_repayment == Decimal("1000.00")
    assert aff.dti_ratio == Decimal(expected_dti)
    assert aff.status == expected_status


def test_thresholds_are_read_from_policy_not_hard_coded(policy_with):
    """The fixture's DTI of 0.2895 is a pass by default; a stricter policy makes it marginal."""
    assert _aff(_run(state_for())).status == "pass"
    policy_with({("dti", "pass_max"): "0.20"})
    assert _aff(_run(state_for())).status == "marginal"


# ---------------------------------------------------------------------------
# Income selection
# ---------------------------------------------------------------------------

def test_verified_income_takes_precedence_over_declared():
    state = state_for(extracted_income=Decimal("50000.00"))
    out = _run(state)
    # (8000 + 16607.15) / 50000 = 0.492143 -> 0.4921, so the verified figure was used
    assert _aff(out).dti_ratio == Decimal("0.4921")
    assert any("verified" in r for r in _aff(out).reasons)


def test_declared_income_is_used_when_no_verified_income():
    out = _run(state_for(extracted_income=None))
    assert _aff(out).status == "pass"
    assert any("declared" in r for r in _aff(out).reasons)


def test_zero_verified_income_does_not_fall_back_to_declared():
    """A verified income of 0 is a real value that must block, not be skipped.

    The stub used ``extracted or declared``, which would silently fall back here.
    """
    out = _run(state_for(extracted_income=Decimal("0")))
    aff = _aff(out)
    assert aff.status == "unavailable"
    assert aff.monthly_repayment is None
    assert any("positive" in r for r in aff.reasons)


def test_negative_verified_income_is_unavailable():
    aff = _aff(_run(state_for(extracted_income=Decimal("-100"))))
    assert aff.status == "unavailable"


# ---------------------------------------------------------------------------
# Missing and invalid inputs: reported, never defaulted, never raised
# ---------------------------------------------------------------------------

def test_missing_income_is_unavailable_and_never_zero():
    applicant = make_applicant(declared_monthly_income=None)
    out = _run(state_for(applicant, extracted_income=None))
    aff = _aff(out)
    assert aff.status == "unavailable"
    assert aff.dti_ratio is None and aff.monthly_repayment is None
    assert any("no verified or declared monthly income" in r for r in aff.reasons)
    assert out["branch_status"] == {"affordability": "ok"}


def test_missing_existing_debt_is_unavailable():
    aff = _aff(_run(state_for(make_applicant(existing_monthly_debt=None))))
    assert aff.status == "unavailable"
    assert any("existing monthly debt not supplied" in r for r in aff.reasons)


def test_zero_existing_debt_is_a_real_value_and_is_accepted():
    aff = _aff(_run(state_for(make_applicant(existing_monthly_debt=Decimal("0")))))
    assert aff.status == "pass"
    assert aff.dti_ratio == Decimal("0.1954")  # instalment only: 16607.15 / 85000 = 0.195378


def test_negative_existing_debt_is_unavailable():
    # Applicant rejects this at construction, so inject it past validation as a
    # defence-in-depth check on the node itself.
    aff = _aff(_run(_with_applicant(state_for(), existing_monthly_debt=Decimal("-1"))))
    assert aff.status == "unavailable"
    assert any("cannot be negative" in r for r in aff.reasons)


def test_missing_applicant_is_unavailable_not_an_exception():
    out = _run({"run_id": "r", "applicant_id": "x", "node_trace": []})
    assert _aff(out).status == "unavailable"
    assert out["branch_status"] == {"affordability": "ok"}


@pytest.mark.parametrize("bad_value", [
    85000.50,                # float money is rejected
    "85000",                 # strings are not Decimal amounts
    True,                    # bool is not an amount
    Decimal("NaN"),
    Decimal("Infinity"),
])
def test_invalid_verified_income_types_are_unavailable(bad_value):
    aff = _aff(_run(state_for(extracted_income=bad_value)))
    assert aff.status == "unavailable"
    assert aff.monthly_repayment is None


def test_float_requested_amount_is_unavailable():
    state = _with_applicant(state_for(), requested_amount=500000.0)
    aff = _aff(_run(state))
    assert aff.status == "unavailable"
    assert any("not a Decimal" in r for r in aff.reasons)


@pytest.mark.parametrize("tenure", [0, -12, True, "36", 36.0])
def test_invalid_tenure_is_unavailable(tenure):
    state = _with_applicant(state_for(), tenure_months=tenure)
    aff = _aff(_run(state))
    assert aff.status == "unavailable"
    assert any("tenure" in r for r in aff.reasons)


def test_non_positive_requested_amount_is_unavailable():
    state = _with_applicant(state_for(), requested_amount=Decimal("0"))
    assert _aff(_run(state)).status == "unavailable"


def test_all_blocking_problems_are_reported_together():
    state = _with_applicant(
        state_for(make_applicant(existing_monthly_debt=None), extracted_income=Decimal("0")),
        tenure_months=0,
    )
    aff = _aff(_run(state))
    assert aff.status == "unavailable"
    assert len(aff.reasons) >= 3


# ---------------------------------------------------------------------------
# Injected failures
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("injection, branch_value, audit_status", [
    ([NODE], "failed", "failed"),
    ([f"{NODE}:timeout"], "timeout", "timeout"),
])
def test_injected_failure_is_reported_as_state(injection, branch_value, audit_status):
    out = _run(state_for(failure_injection=injection))
    assert out["branch_status"] == {"affordability": branch_value}
    assert _aff(out).status == "unavailable"
    assert "injected" in _aff(out).reasons[0]
    assert out["node_trace"][0].status == audit_status


def test_unreadable_policy_is_reported_as_failed_not_raised(tmp_path, monkeypatch):
    monkeypatch.setenv(POLICY_PATH_ENV, str(tmp_path / "does-not-exist.yaml"))
    clear_policy_cache()
    out = _run(state_for())
    assert out["branch_status"] == {"affordability": "failed"}
    assert _aff(out).status == "unavailable"
    assert out["node_trace"][0].status == "failed"


@pytest.mark.parametrize("changes", [
    {("pricing", "nominal_annual_rate"): "1.5"},          # rate must be < 1
    {("pricing", "nominal_annual_rate"): "-0.01"},        # rate must be >= 0
    {("dti", "pass_max"): "0.50", ("dti", "marginal_max"): "0.40"},  # inverted thresholds
    {("dti", "pass_max"): "not-a-number"},
])
def test_broken_policy_values_are_reported_as_failed(policy_with, changes):
    policy_with(changes)
    out = _run(state_for())
    assert out["branch_status"] == {"affordability": "failed"}
    assert _aff(out).status == "unavailable"


def test_float_in_policy_is_reported_as_failed(policy_with):
    """Policy floats are rejected by Policy.d(); the node must still not raise."""
    path = policy_with({})
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    raw["pricing"]["nominal_annual_rate"] = 0.12  # bare float, not a string
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    clear_policy_cache()
    assert _run(state_for())["branch_status"] == {"affordability": "failed"}


@pytest.mark.parametrize("hostile_state", [
    {},
    {"applicant": None},
    {"applicant": "not-an-applicant"},
    {"applicant": 42, "extracted_income": "x"},
    {"applicant": make_applicant(), "extracted_income": object()},
    {"applicant": make_applicant(), "failure_injection": None},
])
def test_never_raises_on_malformed_state(hostile_state):
    out = _run(hostile_state)
    assert isinstance(_aff(out), AffordabilityResult)
    assert out["branch_status"]["affordability"] in {"ok", "failed"}
    assert len(out["node_trace"]) == 1


# ---------------------------------------------------------------------------
# Contract: ownership, types, audit, privacy
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("state_factory", [
    lambda: state_for(),
    lambda: state_for(extracted_income=None, applicant=make_applicant(declared_monthly_income=None)),
    lambda: state_for(failure_injection=[NODE]),
    lambda: state_for(failure_injection=[f"{NODE}:timeout"]),
])
def test_returns_only_owned_keys(state_factory):
    out = _run(state_factory())
    assert set(out) <= NODE_OWNED_KEYS[NODE] | UNIVERSAL_KEYS
    assert set(out["branch_status"]) == {"affordability"}  # never the whole dict


def test_outputs_are_decimal_never_float():
    aff = _aff(_run(state_for()))
    for value in (aff.monthly_repayment, aff.dti_ratio, aff.disposable_income):
        assert isinstance(value, Decimal)


def test_exactly_one_trace_entry_per_execution():
    out = _run(state_for())
    assert [e.node for e in out["node_trace"]] == [NODE]
    assert out["node_trace"][0].status == "ok"


def test_trace_detail_carries_no_applicant_figures(caplog):
    with caplog.at_level(logging.INFO, logger="f1"):
        _run(state_for())
    blob = " ".join(r.getMessage() + str(getattr(r, "detail", "")) for r in caplog.records)
    for forbidden in ("85000", "8000", "500000", "60392.85", "16607.15", "0.2895"):
        assert forbidden not in blob, f"{forbidden!r} leaked into the logs"


# ---------------------------------------------------------------------------
# Integration: compile_graph() with the node override
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def p3_app():
    return compile_graph({NODE: affordability_analysis})


def test_override_compiles_and_is_the_node_that_runs(p3_app, scenarios):
    sc = scenarios["low_risk"]
    final = run_application(sc.applicant, sc.documents, app=p3_app,
                            failure_injection=sc.failure_injection)
    assert [e.node for e in final["node_trace"]].count(NODE) == 1


def test_every_scenario_runs_with_the_override(p3_app, scenarios):
    for key, sc in scenarios.items():
        final = run_application(sc.applicant, sc.documents, app=p3_app,
                                failure_injection=sc.failure_injection)
        assert final["recommendation_package"] is not None, key
        assert final["route"] is not None or final["outcome_node"], key


def test_override_matches_the_stub_outcome_for_every_scenario(p3_app, scenarios, runs):
    """Same arithmetic as the stub, so routing must not change when P3 is swapped in."""
    for key, sc in scenarios.items():
        final = run_application(sc.applicant, sc.documents, app=p3_app,
                                failure_injection=sc.failure_injection)
        baseline = runs[key]
        assert final["route"] == baseline["route"], key
        assert final["risk_band"] == baseline["risk_band"], key
        assert final["risk_score"] == baseline["risk_score"], key
        # Invalid-intake runs never reach affordability, so both sides may be None.
        ours, theirs = final["affordability"], baseline["affordability"]
        assert (ours is None) == (theirs is None), key
        if ours is not None:
            assert ours.status == theirs.status, key
            assert ours.dti_ratio == theirs.dti_ratio, key
            assert ours.monthly_repayment == theirs.monthly_repayment, key
            assert ours.disposable_income == theirs.disposable_income, key


def test_override_writes_both_branch_statuses(p3_app, scenarios):
    sc = scenarios["low_risk"]
    final = run_application(sc.applicant, sc.documents, app=p3_app)
    assert set(final["branch_status"]) == {"affordability", "credit_history"}


def test_injected_failure_through_the_graph_goes_to_human_review(p3_app):
    final = run_application(
        make_applicant(), make_documents(), app=p3_app,
        failure_injection=[NODE],
    )
    assert final["affordability"].status == "unavailable"
    assert final["route"] == "HUMAN_REVIEW"
    assert final["branch_status"]["affordability"] == "failed"


def test_missing_verified_income_through_the_graph_is_never_auto_recommended(p3_app):
    """Income absent everywhere: intake rejects, and no auto recommendation is ever made."""
    final = run_application(
        make_applicant(declared_monthly_income=None), make_documents(), app=p3_app,
    )
    assert final["route"] == "REQUEST_DOCUMENTS"
    assert final["extracted_income"] != Decimal("0")
