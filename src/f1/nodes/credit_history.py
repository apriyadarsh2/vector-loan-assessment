"""
Vector F1 - Credit-history analysis (P4, parallel branch B).
===========================================================

OWNER: P4.  Replaces ``f1.nodes.stubs.credit_history_analysis``.

Reads : ``applicant.credit_profile``  (nothing else)
Writes: ``credit_history``, ``branch_status['credit_history']``

What this node does
-------------------
Turns the synthetic ``CreditProfile`` attached to an application into:

* ``credit_points`` - an integer 0-100 where HIGHER means BETTER observed
  behaviour. The risk scorer uses ``100 - credit_points``, so inverting this
  scale silently inverts the risk model.
* ``status`` - ``clean`` / ``minor_adverse`` / ``adverse``, banded by the
  thresholds in ``policy.credit``.
* ``flags`` - stable machine-readable codes. Their meaning is documented in
  ``docs/credit_flags.md``.
* ``reasons`` - human-readable sentences that go into the output package.

Design constraints
------------------
* **Fairness invariance.** The result depends only on the credit profile. Name,
  identifiers, employment type, income, debt, requested amount and every other
  branch's output are deliberately not read. ``tests/test_credit.py`` checks
  this by changing those fields and asserting an identical result.
* **Behaviour-preserving port.** The point weights below are the same values
  the P1 stub used, so the synthetic scenarios route exactly as before. Changing
  any weight is a scoring change and must be reviewed as one.
* **Weights live here, bands live in policy.** The band cut-offs are lending-
  style thresholds and belong in ``policy/policy.yaml`` (owned by P5). The
  point weights are part of this module's scoring rule and stay with P4.
* **Never raises, never invents.** A missing profile is ``unavailable`` with a
  reason. A missing value is never replaced with zero.

>>> SYNTHETIC RULE SET. NOT A BUREAU SCORE. NOT A LENDING DECISION. <<<
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Final

from f1.nodes._common import audit, injected_failure
from f1.policy import load_policy
from f1.state import CreditHistoryResult, CreditProfile, CreditStatus, LoanState

BRANCH: Final = "credit_history"
NODE: Final = "credit_history_analysis"

# ---------------------------------------------------------------------------
# Scoring weights (points deducted from 100). EDUCATIONAL ASSUMPTIONS.
# ---------------------------------------------------------------------------

#: Points per late payment in the last 12 months.
LATE_PAYMENT_PENALTY: Final = Decimal(8)

#: Points per recorded default.
DEFAULT_PENALTY: Final = Decimal(30)

#: Revolving utilisation at or below this percentage costs nothing.
UTILISATION_FREE_PCT: Final = Decimal(30)

#: Points per percentage point of utilisation above ``UTILISATION_FREE_PCT``
#: is ``1 / UTILISATION_DIVISOR``.
UTILISATION_DIVISOR: Final = Decimal(2)

#: Points per credit enquiry in the last 6 months.
ENQUIRY_PENALTY: Final = Decimal(3)

# ---------------------------------------------------------------------------
# Flag thresholds (flags do not change the score unless a penalty is listed
# above). EDUCATIONAL ASSUMPTIONS.
# ---------------------------------------------------------------------------

#: Enquiry count at which ``frequent_enquiries`` is raised.
FREQUENT_ENQUIRY_THRESHOLD: Final = 3

#: Accounts younger than this many months raise ``thin_file``.
THIN_FILE_MONTHS: Final = 12

#: Every flag code this node can emit. Keep in sync with docs/credit_flags.md.
FLAG_CODES: Final = (
    "late_payments",
    "defaults",
    "high_utilisation",
    "frequent_enquiries",
    "thin_file",
)


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def score_profile(profile: CreditProfile) -> tuple[int, tuple[str, ...], tuple[str, ...]]:
    """Return ``(credit_points, flags, reasons)`` for one credit profile.

    Pure and deterministic: the same profile always gives the same output.
    """
    points = Decimal(100)
    flags: list[str] = []
    reasons: list[str] = []

    if profile.late_payments_12m:
        points -= LATE_PAYMENT_PENALTY * profile.late_payments_12m
        flags.append("late_payments")
        reasons.append(f"{profile.late_payments_12m} late payment(s) in the last 12 months")

    if profile.defaults_total:
        points -= DEFAULT_PENALTY * profile.defaults_total
        flags.append("defaults")
        reasons.append(f"{profile.defaults_total} recorded default(s)")

    if profile.utilisation_pct > UTILISATION_FREE_PCT:
        points -= (profile.utilisation_pct - UTILISATION_FREE_PCT) / UTILISATION_DIVISOR
        flags.append("high_utilisation")
        reasons.append(f"revolving utilisation is {profile.utilisation_pct}%")

    if profile.enquiries_6m:
        points -= ENQUIRY_PENALTY * profile.enquiries_6m
        if profile.enquiries_6m >= FREQUENT_ENQUIRY_THRESHOLD:
            flags.append("frequent_enquiries")
            reasons.append(f"{profile.enquiries_6m} credit enquiries in the last 6 months")

    if profile.oldest_account_months < THIN_FILE_MONTHS:
        flags.append("thin_file")
        reasons.append(f"credit file is shorter than {THIN_FILE_MONTHS} months")

    # Clamp, then truncate to an int. Truncation (not rounding) matches the
    # stub, so the synthetic scenarios keep their scores.
    score = int(max(Decimal(0), min(Decimal(100), points)))

    if not reasons:
        reasons.append("no adverse credit indicators found in the synthetic profile")

    return score, tuple(flags), tuple(reasons)


def band_status(score: int, clean_min: int, minor_adverse_min: int) -> CreditStatus:
    """Map a 0-100 credit score to a status. Boundaries are inclusive at the
    lower edge: a score equal to ``clean_min`` is ``clean``."""
    if score >= clean_min:
        return "clean"
    if score >= minor_adverse_min:
        return "minor_adverse"
    return "adverse"


# ---------------------------------------------------------------------------
# Node
# ---------------------------------------------------------------------------

def credit_history_analysis(state: LoanState) -> dict[str, Any]:
    """Derive credit flags, a 0-100 credit-points score and a status band.

    OWNER: P4.

    Returns only ``credit_history`` and ``branch_status['credit_history']``,
    plus the audit keys. Never raises: every outcome is written as state.
    """
    node = NODE

    failure = injected_failure(state, node)
    if failure:
        return {
            **audit(state, node, failure, "injected credit branch failure"),
            "credit_history": CreditHistoryResult(
                status="unavailable",
                reasons=(f"credit-history branch {failure} (injected for testing)",),
            ),
            "branch_status": {BRANCH: failure},
        }

    profile = state["applicant"].credit_profile
    if profile is None:
        return {
            **audit(state, node, "ok", "no credit profile supplied"),
            "credit_history": CreditHistoryResult(
                status="unavailable",
                reasons=("no credit profile was supplied with the application",),
            ),
            "branch_status": {BRANCH: "ok"},
        }

    policy = load_policy()
    score, flags, reasons = score_profile(profile)
    status = band_status(
        score,
        clean_min=policy.i("credit", "clean_min"),
        minor_adverse_min=policy.i("credit", "minor_adverse_min"),
    )

    return {
        **audit(state, node, "ok", f"status={status} points={score}"),
        "credit_history": CreditHistoryResult(
            status=status,
            credit_points=score,
            flags=flags,
            reasons=reasons,
        ),
        "branch_status": {BRANCH: "ok"},
    }


__all__ = [
    "FLAG_CODES",
    "band_status",
    "credit_history_analysis",
    "score_profile",
]
