"""
Unit tests for the evidence-merging node. OWNER: P1.

merge_evidence is the one node P1 keeps after integration, so it is tested
in isolation rather than only through the graph.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from f1.nodes.merge_evidence import BRANCHES, merge_evidence

from conftest import affordability, credit, state_for


def _merge(**state_overrides):
    """Run merge_evidence against a state and return the summary."""
    state = state_for(**state_overrides)
    return merge_evidence(state)["evidence_summary"]


def _ok_both(**over):
    base = {
        "affordability": affordability("pass"),
        "credit_history": credit("clean"),
        "branch_status": {"affordability": "ok", "credit_history": "ok"},
    }
    base.update(over)
    return base


# ---------------------------------------------------------------------------
# Case 1: both branches successful
# ---------------------------------------------------------------------------

def test_both_branches_successful():
    summary = _merge(**_ok_both())
    assert summary.analysis_complete is True
    assert summary.failed_branches == ()
    assert summary.missing_branches == ()
    assert summary.conflicts == ()
    assert summary.affordability["status"] == "pass"
    assert summary.credit_history["status"] == "clean"


def test_successful_merge_keeps_decimals_as_strings():
    """Monetary values leave the merger as strings so nothing downstream can
    accidentally coerce them into floats during serialisation."""
    summary = _merge(**_ok_both())
    assert summary.affordability["dti_ratio"] == "0.2895"
    assert summary.affordability["monthly_repayment"] == "16607.15"
    assert isinstance(summary.affordability["dti_ratio"], str)


# ---------------------------------------------------------------------------
# Case 2 and 3: one branch failed
# ---------------------------------------------------------------------------

def test_affordability_failed():
    summary = _merge(
        affordability=affordability("unavailable", monthly_repayment=None,
                                    dti_ratio=None, disposable_income=None,
                                    reasons=("branch failed",)),
        credit_history=credit("clean"),
        branch_status={"affordability": "failed", "credit_history": "ok"},
    )
    assert summary.analysis_complete is False
    assert "affordability" in summary.failed_branches
    assert "credit_history" not in summary.failed_branches
    assert summary.affordability is None, "a failed branch must contribute nothing"
    assert summary.credit_history is not None, "the healthy branch must be kept"


def test_credit_history_failed():
    summary = _merge(
        affordability=affordability("pass"),
        credit_history=credit("unavailable", credit_points=None,
                              reasons=("branch failed",)),
        branch_status={"affordability": "ok", "credit_history": "failed"},
    )
    assert summary.analysis_complete is False
    assert "credit_history" in summary.failed_branches
    assert summary.credit_history is None
    assert summary.affordability is not None


# ---------------------------------------------------------------------------
# Case 4: both branches failed
# ---------------------------------------------------------------------------

def test_both_branches_failed():
    summary = _merge(
        affordability=affordability("unavailable", dti_ratio=None),
        credit_history=credit("unavailable", credit_points=None),
        branch_status={"affordability": "failed", "credit_history": "failed"},
    )
    assert summary.analysis_complete is False
    assert set(summary.failed_branches) == set(BRANCHES)
    assert summary.affordability is None
    assert summary.credit_history is None


# ---------------------------------------------------------------------------
# Case 5: missing branch output
# ---------------------------------------------------------------------------

def test_branch_claimed_ok_but_produced_nothing_is_downgraded():
    """The dangerous case: a branch reports ok but returns no payload."""
    state = state_for(
        affordability=None,
        credit_history=credit("clean"),
        branch_status={"affordability": "ok", "credit_history": "ok"},
    )
    result = merge_evidence(state)
    summary = result["evidence_summary"]
    assert summary.analysis_complete is False
    assert "affordability" in summary.missing_branches
    assert result["branch_status"]["affordability"] == "failed", (
        "a branch that delivered nothing must be downgraded, never left as ok"
    )


def test_branch_with_unusable_payload_is_treated_as_missing():
    """status ok, object present, but the figure the scorer needs is None."""
    summary = _merge(
        affordability=affordability("pass", dti_ratio=None),
        credit_history=credit("clean"),
        branch_status={"affordability": "ok", "credit_history": "ok"},
    )
    assert summary.analysis_complete is False
    assert "affordability" in summary.missing_branches


def test_branch_that_never_reported_status_is_not_assumed_ok():
    summary = _merge(
        affordability=affordability("pass"),
        credit_history=credit("clean"),
        branch_status={"affordability": "ok"},  # credit_history absent entirely
    )
    assert summary.analysis_complete is False
    assert "credit_history" in summary.missing_branches


def test_pending_branch_is_not_assumed_ok():
    summary = _merge(
        affordability=affordability("pass"),
        credit_history=credit("clean"),
        branch_status={"affordability": "ok", "credit_history": "pending"},
    )
    assert summary.analysis_complete is False
    assert "credit_history" in summary.missing_branches


# ---------------------------------------------------------------------------
# Case 6: branch timeout
# ---------------------------------------------------------------------------

def test_branch_timeout_is_recorded_distinctly():
    summary = _merge(
        affordability=affordability("unavailable", dti_ratio=None),
        credit_history=credit("clean"),
        branch_status={"affordability": "timeout", "credit_history": "ok"},
    )
    assert summary.analysis_complete is False
    assert "affordability" in summary.failed_branches
    assert any("timed out" in note for note in summary.notes)


def test_skipped_branch_is_treated_as_not_delivered():
    summary = _merge(
        affordability=affordability("pass"),
        credit_history=credit("clean"),
        branch_status={"affordability": "ok", "credit_history": "skipped"},
    )
    assert summary.analysis_complete is False
    assert "credit_history" in summary.failed_branches


# ---------------------------------------------------------------------------
# Case 7: conflicting evidence
# ---------------------------------------------------------------------------

def test_affordability_pass_with_adverse_credit_is_a_conflict():
    summary = _merge(**_ok_both(
        affordability=affordability("pass"),
        credit_history=credit("adverse", credit_points=20),
    ))
    assert summary.conflicts, "the disagreement must be surfaced"
    assert summary.analysis_complete is False, (
        "a conflict must not be reported as a complete analysis"
    )


def test_affordability_fail_with_clean_credit_is_a_conflict():
    summary = _merge(**_ok_both(
        affordability=affordability("fail", dti_ratio=Decimal("0.80")),
        credit_history=credit("clean"),
    ))
    assert summary.conflicts
    assert summary.analysis_complete is False


def test_pass_with_negative_disposable_income_is_a_conflict():
    summary = _merge(**_ok_both(
        affordability=affordability("pass", disposable_income=Decimal("-1200.00")),
    ))
    assert summary.conflicts
    assert summary.analysis_complete is False


def test_consistent_results_produce_no_conflict():
    for aff, cred in (("pass", "clean"), ("marginal", "minor_adverse"),
                      ("fail", "adverse"), ("marginal", "clean")):
        summary = _merge(**_ok_both(
            affordability=affordability(aff),
            credit_history=credit(cred, credit_points=50 if cred == "adverse" else 85),
        ))
        assert summary.conflicts == (), f"{aff}/{cred} should not conflict"


# ---------------------------------------------------------------------------
# General guarantees
# ---------------------------------------------------------------------------

def test_merger_never_invents_a_value():
    summary = _merge(
        affordability=affordability("unavailable", monthly_repayment=None,
                                    dti_ratio=None, disposable_income=None),
        credit_history=credit("unavailable", credit_points=None),
        branch_status={"affordability": "failed", "credit_history": "failed"},
    )
    assert summary.affordability is None
    assert summary.credit_history is None
    assert summary.analysis_complete is False


def test_merger_never_upgrades_a_failed_branch():
    state = state_for(
        affordability=affordability("pass"),
        credit_history=credit("clean"),
        branch_status={"affordability": "failed", "credit_history": "ok"},
    )
    result = merge_evidence(state)
    assert result["evidence_summary"].analysis_complete is False
    assert "affordability" in result["evidence_summary"].failed_branches
    # branch_status is only ever written to downgrade, never to upgrade.
    assert result.get("branch_status", {}).get("affordability") != "ok"


def test_merger_appends_exactly_one_trace_entry():
    result = merge_evidence(state_for(**_ok_both()))
    assert len(result["node_trace"]) == 1
    assert result["node_trace"][0].node == "merge_evidence"
    assert "merge_evidence" in result["timestamps"]


def test_injected_merge_failure_is_controlled():
    state = state_for(failure_injection=["merge_evidence"], **_ok_both())
    result = merge_evidence(state)
    summary = result["evidence_summary"]
    assert summary.analysis_complete is False
    assert set(summary.failed_branches) == set(BRANCHES)
    assert result["node_trace"][0].status == "failed"


def test_merge_returns_only_owned_keys():
    from f1.state import NODE_OWNED_KEYS, UNIVERSAL_KEYS
    returned = set(merge_evidence(state_for(**_ok_both())))
    assert returned <= NODE_OWNED_KEYS["merge_evidence"] | UNIVERSAL_KEYS
