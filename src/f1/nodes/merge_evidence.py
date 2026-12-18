"""
Vector F1 - Evidence merging (fan-in node).
===========================================

OWNER: P1. This node is NOT replaced during integration. P3 and P4 change
what flows into it; the merge contract itself stays owned by P1.

Position in the graph
---------------------
``affordability_analysis`` and ``credit_history_analysis`` run concurrently.
Both have an unconditional edge into this node, so LangGraph executes it
exactly once, in the superstep after BOTH branches have settled. There is no
polling, no barrier node and no manual join: the fan-in is structural.

What it guarantees
------------------
1. A failed branch is never presented as a successful one.
2. No value is invented. A branch that produced nothing contributes nothing.
3. ``analysis_complete`` is True only when both branches reported ``ok`` AND
   both returned a payload that is actually usable downstream.
4. Disagreement between the two branches is surfaced as a ``conflict`` rather
   than silently resolved.

Cases handled
-------------
======================  ==================================================
Case                    Behaviour
======================  ==================================================
both branches ok        merged summary, ``analysis_complete=True``
affordability failed    listed in ``failed_branches``, complete=False
credit history failed   listed in ``failed_branches``, complete=False
both failed             both listed, complete=False
missing branch output   listed in ``missing_branches``, complete=False
branch timeout          listed in ``failed_branches`` with a timeout note
conflicting evidence    listed in ``conflicts``, complete=False
======================  ==================================================
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Optional

from f1.nodes._common import audit, injected_failure
from f1.policy import load_policy
from f1.state import (
    AffordabilityResult,
    CreditHistoryResult,
    EvidenceSummary,
    LoanState,
)

#: Branch keys as they appear in ``state["branch_status"]``.
BRANCH_AFFORDABILITY = "affordability"
BRANCH_CREDIT = "credit_history"
BRANCHES = (BRANCH_AFFORDABILITY, BRANCH_CREDIT)

#: Branch states that mean "this branch did not deliver".
_NOT_DELIVERED = {"failed", "timeout", "skipped"}


def _affordability_payload(result: AffordabilityResult) -> dict[str, Any]:
    """Project the affordability result into the summary. Decimals become
    strings so the summary serialises cleanly into the output package without
    ever passing through a float."""
    return {
        "status": result.status,
        "dti_ratio": str(result.dti_ratio) if result.dti_ratio is not None else None,
        "monthly_repayment": (
            str(result.monthly_repayment) if result.monthly_repayment is not None else None
        ),
        "disposable_income": (
            str(result.disposable_income) if result.disposable_income is not None else None
        ),
        "reasons": list(result.reasons),
    }


def _credit_payload(result: CreditHistoryResult) -> dict[str, Any]:
    return {
        "status": result.status,
        "credit_points": result.credit_points,
        "flags": list(result.flags),
        "reasons": list(result.reasons),
    }


def _detect_conflicts(
    affordability: AffordabilityResult,
    credit: CreditHistoryResult,
) -> list[str]:
    """Surface disagreements the router must not resolve automatically.

    A conflict is a combination where the two branches point in opposite
    directions strongly enough that an automated recommendation would be
    misleading. These are assumptions, not lending policy.
    """
    conflicts: list[str] = []

    if affordability.status == "pass" and credit.status == "adverse":
        conflicts.append(
            "affordability passed while credit history is adverse; the two "
            "analyses disagree and the application needs review"
        )
    if affordability.status == "fail" and credit.status == "clean":
        conflicts.append(
            "credit history is clean while affordability failed; the two "
            "analyses disagree and the application needs review"
        )
    if (
        affordability.disposable_income is not None
        and affordability.disposable_income < Decimal(0)
        and affordability.status == "pass"
    ):
        conflicts.append(
            "affordability was reported as 'pass' but estimated disposable "
            "income is negative"
        )
    return conflicts


def merge_evidence(state: LoanState) -> dict[str, Any]:
    """Combine the two analysis branches into one explainable summary.

    OWNER: P1.

    Reads : ``affordability``, ``credit_history``, ``branch_status``
    Writes: ``evidence_summary``, ``branch_status``

    ``branch_status`` is rewritten here only to downgrade a branch that
    claimed ``ok`` but delivered nothing usable. It never upgrades a branch.
    """
    node = "merge_evidence"
    load_policy()  # fail fast if the policy file is unreadable

    failure = injected_failure(state, node)
    if failure:
        return {
            **audit(state, node, failure, "injected merge failure"),
            "evidence_summary": EvidenceSummary(
                analysis_complete=False,
                failed_branches=BRANCHES,
                notes=(f"evidence merge {failure} (injected for testing)",),
            ),
            "branch_status": {b: "failed" for b in BRANCHES},
        }

    branch_status: dict[str, str] = dict(state.get("branch_status") or {})
    affordability: Optional[AffordabilityResult] = state.get("affordability")
    credit: Optional[CreditHistoryResult] = state.get("credit_history")

    failed: list[str] = []
    missing: list[str] = []
    notes: list[str] = []
    downgrades: dict[str, str] = {}

    # --- 1. Branches that reported a failure or a timeout -------------------
    for branch in BRANCHES:
        reported = branch_status.get(branch, "pending")
        if reported == "timeout":
            failed.append(branch)
            notes.append(f"the {branch} analysis timed out and returned no result")
        elif reported in _NOT_DELIVERED:
            failed.append(branch)
            notes.append(f"the {branch} analysis reported '{reported}'")
        elif reported == "pending":
            # The branch never wrote its status. Treat as missing, never as ok.
            missing.append(branch)
            notes.append(f"the {branch} analysis did not report a status")
            downgrades[branch] = "failed"

    # --- 2. Branches that claimed ok but delivered nothing usable -----------
    affordability_usable = (
        affordability is not None
        and affordability.status != "unavailable"
        and affordability.dti_ratio is not None
    )
    credit_usable = (
        credit is not None
        and credit.status != "unavailable"
        and credit.credit_points is not None
    )

    if BRANCH_AFFORDABILITY not in failed and BRANCH_AFFORDABILITY not in missing:
        if not affordability_usable:
            missing.append(BRANCH_AFFORDABILITY)
            downgrades[BRANCH_AFFORDABILITY] = "failed"
            if affordability is None:
                notes.append("the affordability analysis produced no output at all")
            else:
                notes.extend(affordability.reasons or
                             ("the affordability analysis produced no usable figures",))

    if BRANCH_CREDIT not in failed and BRANCH_CREDIT not in missing:
        if not credit_usable:
            missing.append(BRANCH_CREDIT)
            downgrades[BRANCH_CREDIT] = "failed"
            if credit is None:
                notes.append("the credit-history analysis produced no output at all")
            else:
                notes.extend(credit.reasons or
                             ("the credit-history analysis produced no usable figures",))

    # --- 3. Conflicts, only meaningful when both sides delivered ------------
    conflicts: list[str] = []
    if affordability_usable and credit_usable and not failed and not missing:
        assert affordability is not None and credit is not None
        conflicts = _detect_conflicts(affordability, credit)

    # --- 4. Assemble. Nothing is invented: a branch that did not deliver
    #        contributes None, not a default. -------------------------------
    summary = EvidenceSummary(
        analysis_complete=(not failed and not missing and not conflicts),
        affordability=_affordability_payload(affordability) if affordability_usable else None,
        credit_history=_credit_payload(credit) if credit_usable else None,
        failed_branches=tuple(dict.fromkeys(failed)),
        missing_branches=tuple(dict.fromkeys(missing)),
        conflicts=tuple(conflicts),
        notes=tuple(dict.fromkeys(notes)),
    )

    detail = (
        f"complete={summary.analysis_complete} "
        f"failed={list(summary.failed_branches)} "
        f"missing={list(summary.missing_branches)} "
        f"conflicts={len(summary.conflicts)}"
    )

    result: dict[str, Any] = {
        **audit(state, node, "ok", detail),
        "evidence_summary": summary,
    }
    if downgrades:
        result["branch_status"] = downgrades
    return result


__all__ = ["BRANCHES", "BRANCH_AFFORDABILITY", "BRANCH_CREDIT", "merge_evidence"]
