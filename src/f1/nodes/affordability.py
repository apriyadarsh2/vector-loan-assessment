"""
Vector F1 - P3 Affordability Analysis.
======================================

OWNER: P3. REPLACES: ``f1.nodes.stubs.affordability_analysis``.

Runs concurrently with ``credit_history_analysis`` (parallel branch A).

Reads : ``applicant`` (requested_amount, tenure_months, existing_monthly_debt,
        declared_monthly_income), ``extracted_income``, ``failure_injection``
Writes: ``affordability``, ``branch_status['affordability']``, audit keys

The formulas are documented in ``docs/formulas.md``. Every threshold and the
interest rate are read from ``policy/policy.yaml`` through ``load_policy()``;
none is hard-coded here.

Contract
--------
* Never raises. Every failure is reported as state.
* A missing, non-positive or non-Decimal financial input is reported as
  ``unavailable`` with an explicit reason. It is never replaced with zero.
* Money is ``Decimal``. A ``float`` in state is treated as invalid input, not
  converted.
* Writes only its own key inside ``branch_status``. Writing the whole dict
  would clobber the concurrent write from P4.
* Trace detail carries the status and the income-source label only, never
  applicant figures or ratios.

Branch status semantics
-----------------------
* ``ok``      - the node ran. Its result may still be ``unavailable`` when the
                inputs were insufficient; ``merge_evidence`` then downgrades it.
* ``failed``  - the node could not run correctly (policy unreadable or an
                internal error). Also used for injected ``failed`` faults.
* ``timeout`` - injected timeout fault only.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, localcontext
from typing import Any, Optional

from f1.nodes._common import audit, injected_failure
from f1.policy import Policy, load_policy
from f1.state import AffordabilityResult, LoanState

NODE = "affordability_analysis"
BRANCH = "affordability"

CENT = Decimal("0.01")
RATIO = Decimal("0.0001")
ONE = Decimal(1)
TWELVE = Decimal(12)

#: Working precision for intermediate arithmetic. Well above the 2-place
#: output precision, so the amortisation power does not lose digits.
_WORKING_PRECISION = 50

#: Reason attached whenever the instalment is computed. The rate is not an
#: approved product rate; it is reported so the dependency is never hidden.
RATE_SOURCE_NOTE = (
    "instalment uses the interest rate in policy.pricing, an illustrative "
    "placeholder until the product rate card is supplied"
)


@dataclass(frozen=True)
class AffordabilitySettings:
    """Policy values this node needs, validated once per run."""

    annual_rate: Decimal
    pass_max: Decimal
    marginal_max: Decimal


# ===========================================================================
# Pure calculation helpers
# ===========================================================================

def monthly_instalment(principal: Decimal, annual_rate: Decimal, months: int) -> Decimal:
    """Level monthly instalment of an amortising loan, rounded to cents.

    ``annual_rate`` is a nominal annual rate as a fraction (``0.12`` = 12%).
    The monthly rate is ``annual_rate / 12``. Assumes ``months > 0`` and
    ``principal > 0``; the caller validates both.
    """
    r = annual_rate / TWELVE
    if r == 0:
        return (principal / Decimal(months)).quantize(CENT, rounding=ROUND_HALF_UP)
    growth = (ONE + r) ** months
    return (principal * r * growth / (growth - ONE)).quantize(CENT, rounding=ROUND_HALF_UP)


def classify_dti(dti: Decimal, pass_max: Decimal, marginal_max: Decimal) -> str:
    """Map a DTI ratio to ``pass`` / ``marginal`` / ``fail``. Boundaries are inclusive."""
    if dti <= pass_max:
        return "pass"
    if dti <= marginal_max:
        return "marginal"
    return "fail"


# ===========================================================================
# Input validation
# ===========================================================================

def _check_money(
    label: str,
    value: Any,
    *,
    positive: bool,
    missing: str | None = None,
) -> tuple[Optional[Decimal], Optional[str]]:
    """Return ``(value, None)`` when usable, else ``(None, reason)``.

    Reasons are fixed wording with no figures, so they are safe in the trace.
    """
    if value is None:
        return None, missing or f"{label} was not supplied"
    if isinstance(value, bool) or not isinstance(value, Decimal):
        return None, f"{label} is not a Decimal amount"
    if not value.is_finite():
        return None, f"{label} is not a finite amount"
    if positive and value <= 0:
        return None, f"{label} must be a positive amount"
    if not positive and value < 0:
        return None, f"{label} cannot be negative"
    return value, None


def _read_settings(policy: Policy) -> AffordabilitySettings:
    """Read and sanity-check the policy values. Raises on a broken policy."""
    annual_rate = policy.d("pricing", "nominal_annual_rate")
    pass_max = policy.d("dti", "pass_max")
    marginal_max = policy.d("dti", "marginal_max")

    if not annual_rate.is_finite() or not (Decimal(0) <= annual_rate < ONE):
        raise ValueError("pricing.nominal_annual_rate must be a fraction in [0, 1)")
    if not pass_max.is_finite() or not marginal_max.is_finite() or not (
        Decimal(0) <= pass_max <= marginal_max
    ):
        raise ValueError("dti thresholds must satisfy 0 <= pass_max <= marginal_max")
    return AffordabilitySettings(annual_rate, pass_max, marginal_max)


# ===========================================================================
# Core assessment
# ===========================================================================

def _unavailable(*reasons: str) -> AffordabilityResult:
    return AffordabilityResult(status="unavailable", reasons=tuple(reasons))


def _assess(state: LoanState, settings: AffordabilitySettings) -> tuple[AffordabilityResult, str]:
    """Compute the affordability result.

    Returns ``(result, income_source)``. Missing or invalid inputs come back as
    an ``unavailable`` result, never as an exception.
    """
    applicant = state.get("applicant")
    if applicant is None:
        return _unavailable("no applicant payload supplied to the graph"), "none"

    blocking: list[str] = []

    requested, problem = _check_money(
        "requested loan amount", getattr(applicant, "requested_amount", None), positive=True,
    )
    if problem:
        blocking.append(problem)

    tenure = getattr(applicant, "tenure_months", None)
    if isinstance(tenure, bool) or not isinstance(tenure, int) or tenure <= 0:
        blocking.append("tenure in months must be a positive whole number")
        tenure = None

    # Verified income (P2) takes precedence. Declared income is the fallback
    # only when extraction produced nothing, which matches the stub's contract.
    extracted = state.get("extracted_income")
    if extracted is not None:
        income, problem = _check_money("monthly income", extracted, positive=True)
        income_source = "verified"
    else:
        income, problem = _check_money(
            "monthly income",
            getattr(applicant, "declared_monthly_income", None),
            positive=True,
            missing="no verified or declared monthly income available",
        )
        income_source = "declared"
    if problem:
        blocking.append(problem)

    debt, problem = _check_money(
        "existing monthly debt",
        getattr(applicant, "existing_monthly_debt", None),
        positive=False,
        missing="existing monthly debt not supplied",
    )
    if problem:
        blocking.append(problem)

    if blocking:
        return _unavailable(*blocking), "none"

    assert requested is not None and tenure is not None
    assert income is not None and debt is not None  # narrowed by the checks above

    instalment = monthly_instalment(requested, settings.annual_rate, tenure)
    total_obligation = debt + instalment
    dti = (total_obligation / income).quantize(RATIO, rounding=ROUND_HALF_UP)
    disposable = (income - total_obligation).quantize(CENT, rounding=ROUND_HALF_UP)

    status = classify_dti(dti, settings.pass_max, settings.marginal_max)

    reasons = [
        f"debt-to-income ratio is {dti}; pass up to {settings.pass_max}, "
        f"marginal up to {settings.marginal_max}, fail above",
        f"estimated monthly instalment computed over {tenure} months",
        f"monthly income used is the {income_source} figure",
        RATE_SOURCE_NOTE,
    ]
    if disposable < 0:
        reasons.append("estimated disposable income after obligations is negative")

    result = AffordabilityResult(
        status=status,  # type: ignore[arg-type]
        monthly_repayment=instalment,
        dti_ratio=dti,
        disposable_income=disposable,
        reasons=tuple(reasons),
    )
    return result, income_source


# ===========================================================================
# Node
# ===========================================================================

def affordability_analysis(state: LoanState) -> dict[str, Any]:
    """Compute the monthly instalment, DTI and disposable income, then classify.

    OWNER: P3.

    Reads : ``applicant``, ``extracted_income``
    Writes: ``affordability``, ``branch_status['affordability']``
    """
    node = NODE

    failure = injected_failure(state, node)
    if failure:
        return {
            **audit(state, node, failure, "injected affordability branch failure"),
            "affordability": _unavailable(
                f"affordability branch {failure} (injected for testing)"
            ),
            "branch_status": {BRANCH: failure},
        }

    # Policy problems are a system fault, not an input problem, so they set
    # branch status "failed" rather than "ok".
    try:
        settings = _read_settings(load_policy())
    except Exception as exc:  # noqa: BLE001 - the node must never raise
        return {
            **audit(state, node, "failed", f"policy unreadable: {type(exc).__name__}"),
            "affordability": _unavailable(
                "affordability could not run because the policy thresholds could not be read"
            ),
            "branch_status": {BRANCH: "failed"},
        }

    try:
        with localcontext() as ctx:
            ctx.prec = _WORKING_PRECISION
            result, income_source = _assess(state, settings)
    except Exception as exc:  # noqa: BLE001 - the node must never raise
        return {
            **audit(state, node, "failed", f"internal error: {type(exc).__name__}"),
            "affordability": _unavailable(
                "affordability could not be computed because of an internal error"
            ),
            "branch_status": {BRANCH: "failed"},
        }

    if result.status == "unavailable":
        return {
            **audit(state, node, "ok", "inputs insufficient"),
            "affordability": result,
            "branch_status": {BRANCH: "ok"},
        }

    return {
        **audit(state, node, "ok", f"status={result.status} income_source={income_source}"),
        "affordability": result,
        "branch_status": {BRANCH: "ok"},
    }


__all__ = [
    "AffordabilitySettings", "NODE", "RATE_SOURCE_NOTE", "affordability_analysis",
    "classify_dti", "monthly_instalment",
]
