"""
Vector F1 - Risk Scoring and Policy Router (Module P5).
=======================================================

OWNER: P5 (Risk Scoring and Policy Router).

Implements:
- ``risk_scorer``: Deterministic Decimal-based risk scoring (0-100) and
  banding (LOW / MEDIUM / HIGH / INCOMPLETE).
- ``risk_router``: Precedence-ordered deterministic policy routing that
  ensures incomplete, failed, or conflicting evidence is never auto-recommended.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from f1.nodes._common import audit, injected_failure
from f1.policy import load_policy
from f1.state import AffordabilityResult, CreditHistoryResult, LoanState, RiskBand, Route

ROUTER_PRECEDENCE: tuple[str, ...] = (
    "conflicting_evidence",
    "both_branches_unavailable",
    "low_extraction_confidence",
    "single_branch_unavailable",
    "risk_band",
)


def _calculate_score(
    affordability: AffordabilityResult,
    credit: CreditHistoryResult,
    policy: Any,
) -> int:
    """Compute a bounded 0-100 risk score using Decimal arithmetic only."""
    assert affordability.dti_ratio is not None
    assert credit.credit_points is not None

    capped_dti = min(affordability.dti_ratio, Decimal("1"))
    dti_pts = capped_dti * Decimal("100") * policy.d("scoring", "dti_weight")
    credit_pts = Decimal(100 - credit.credit_points) * policy.d("scoring", "credit_weight")

    penalty = Decimal("0")
    if affordability.status == "fail":
        penalty += Decimal(policy.i("scoring", "penalties", "affordability_fail"))
    elif affordability.status == "marginal":
        penalty += Decimal(policy.i("scoring", "penalties", "affordability_marginal"))

    if credit.status == "adverse":
        penalty += Decimal(policy.i("scoring", "penalties", "credit_adverse"))
    elif credit.status == "minor_adverse":
        penalty += Decimal(policy.i("scoring", "penalties", "credit_minor_adverse"))

    total = (dti_pts + credit_pts + penalty).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return int(max(Decimal("0"), min(Decimal("100"), total)))


def _assign_band(score: int, policy: Any) -> RiskBand:
    """Map an integer risk score to LOW, MEDIUM, or HIGH."""
    if score <= policy.i("risk_bands", "low_max"):
        return "LOW"
    if score <= policy.i("risk_bands", "medium_max"):
        return "MEDIUM"
    return "HIGH"


def risk_scorer(state: LoanState) -> dict[str, Any]:
    """Evaluate merged analytical evidence into a 0-100 score and risk band."""
    node = "risk_scorer"
    policy = load_policy()

    failure = injected_failure(state, node)
    if failure:
        return {
            **audit(state, node, failure, "injected scorer failure"),
            "risk_score": None,
            "risk_band": "INCOMPLETE",
            "decision_reasons": [f"risk scoring {failure} (injected for testing)"],
            "policy_version": policy.version,
        }

    try:
        evidence = state.get("evidence_summary")
        reasons: list[str] = []

        confidence = state.get("income_confidence")
        min_conf = policy.d("extraction", "min_confidence")
        low_conf = confidence is None or confidence < min_conf
        if low_conf:
            disp = confidence if confidence is not None else "unavailable"
            reasons.append(
                f"extraction confidence ({disp}) is below minimum threshold ({min_conf})"
            )

        if evidence is None or not evidence.analysis_complete:
            if evidence is not None:
                for b in evidence.failed_branches:
                    reasons.append(f"branch '{b}' failed during execution")
                for b in evidence.missing_branches:
                    reasons.append(f"branch '{b}' returned no usable output")
                reasons.extend(evidence.conflicts)
            else:
                reasons.append("merged evidence summary is absent")
            return {
                **audit(state, node, "ok", "band=INCOMPLETE (incomplete evidence)"),
                "risk_score": None,
                "risk_band": "INCOMPLETE",
                "decision_reasons": reasons,
                "policy_version": policy.version,
            }

        if low_conf:
            return {
                **audit(state, node, "ok", "band=INCOMPLETE (low extraction confidence)"),
                "risk_score": None,
                "risk_band": "INCOMPLETE",
                "decision_reasons": reasons,
                "policy_version": policy.version,
            }

        affordability = state.get("affordability")
        credit = state.get("credit_history")
        if (
            affordability is None
            or credit is None
            or affordability.dti_ratio is None
            or credit.credit_points is None
        ):
            reasons.append("required financial or credit metrics are missing")
            return {
                **audit(state, node, "ok", "band=INCOMPLETE (missing metrics)"),
                "risk_score": None,
                "risk_band": "INCOMPLETE",
                "decision_reasons": reasons,
                "policy_version": policy.version,
            }

        score = _calculate_score(affordability, credit, policy)
        band = _assign_band(score, policy)

        reasons.extend([
            f"affordability status evaluated as '{affordability.status}' (DTI={affordability.dti_ratio})",
            f"credit history status evaluated as '{credit.status}' (points={credit.credit_points})",
            f"composite risk score {score} classified as {band} under policy {policy.version}",
        ])

        return {
            **audit(state, node, "ok", f"score={score} band={band}"),
            "risk_score": score,
            "risk_band": band,
            "decision_reasons": reasons,
            "policy_version": policy.version,
        }
    except Exception as exc:  # pragma: no cover
        return {
            **audit(state, node, "failed", f"unexpected scorer error: {type(exc).__name__}"),
            "risk_score": None,
            "risk_band": "INCOMPLETE",
            "decision_reasons": ["risk scoring encountered an internal error; marked INCOMPLETE"],
            "policy_version": policy.version,
        }


def risk_router(state: LoanState) -> dict[str, Any]:
    """Deterministically route the application using strict safety precedence."""
    node = "risk_router"
    policy = load_policy()
    bf = policy.get("branch_failure")

    failure = injected_failure(state, node)
    if failure:
        return {
            **audit(state, node, failure, "injected router failure"),
            "route": "HUMAN_REVIEW",
            "decision_reasons": [
                f"routing {failure} (injected for testing); escalated to human review"
            ],
        }

    try:
        evidence = state.get("evidence_summary")
        unavailable: set[str] = set()
        conflicts: tuple[str, ...] = ()
        if evidence is not None:
            unavailable = set(evidence.failed_branches) | set(evidence.missing_branches)
            conflicts = evidence.conflicts

        confidence = state.get("income_confidence")
        low_conf = confidence is None or confidence < policy.d("extraction", "min_confidence")

        route: Route
        if conflicts:
            route = bf["on_conflicting_evidence"]
            reason = "conflicting signals detected across analysis branches; escalated to human review"
        elif len(unavailable) >= 2:
            route = bf["on_both_branches_failed"]
            reason = "both analysis branches failed or returned missing outputs; requesting documents"
        elif low_conf:
            route = bf["on_low_extraction_confidence"]
            reason = "document extraction confidence is below policy minimum; requesting documents"
        elif len(unavailable) == 1:
            missing_name = next(iter(unavailable))
            route = bf["on_single_branch_failure"]
            reason = f"single analysis branch ('{missing_name}') unavailable; escalated to human review"
        else:
            band = state.get("risk_band") or "INCOMPLETE"
            route = policy.get("routes")[band]
            reason = f"risk band '{band}' routed to '{route}' under policy {policy.version}"

        return {
            **audit(state, node, "ok", f"route={route}"),
            "route": route,
            "decision_reasons": [reason],
        }
    except Exception as exc:  # pragma: no cover
        return {
            **audit(state, node, "failed", f"unexpected router error: {type(exc).__name__}"),
            "route": "HUMAN_REVIEW",
            "decision_reasons": ["routing encountered an internal error; defaulted to human review"],
        }


__all__ = ["ROUTER_PRECEDENCE", "risk_router", "risk_scorer"]
