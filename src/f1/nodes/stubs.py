"""
Vector F1 - Temporary deterministic stub nodes for P2 to P6.
============================================================

OWNER: P1 (temporarily). Each function here is OWNED BY ANOTHER MODULE and
is scheduled for replacement - see the ``REPLACED BY`` note on each one and
``docs/integration_guide.md``.

Why these exist
---------------
P1 must be able to compile, execute and test the whole StateGraph before any
of the five analytical modules is delivered. Every stub is deterministic: the
same input always yields the same output, so routing tests are stable.

>>> NOT A CREDIT MODEL <<<
The numbers these stubs produce are synthetic test fixtures. They are not
credit analysis, not a risk model, and not a lending recommendation. They
exist only to give the graph something real-shaped to route on.

Contract every node obeys
-------------------------
* signature ``def node(state: LoanState) -> dict``
* reads only the fields it declares
* returns ONLY the keys it owns (see ``state.NODE_OWNED_KEYS``) plus the two
  audit keys from ``_common.audit``
* appends exactly one trace entry per execution
* never raises: failures are reported as state, not as exceptions
* never substitutes a missing financial value with zero
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Optional

from f1.nodes._common import audit, injected_failure
from f1.policy import load_policy
from f1.state import (
    MANDATORY_DOCUMENTS,
    AffordabilityResult,
    BankSummary,
    CreditHistoryResult,
    LoanState,
    RecommendationPackage,
)

CENT = Decimal("0.01")
RATIO = Decimal("0.0001")


# ===========================================================================
# Shared deterministic finance helpers
# ===========================================================================

def monthly_repayment(principal: Decimal, annual_rate: Decimal, months: int) -> Decimal:
    """Standard amortising instalment, computed entirely in ``Decimal``.

    ``annual_rate`` is a nominal annual rate as a decimal fraction
    (``Decimal("0.12")`` means 12%). Returns a value rounded to 2 places.

    REPLACED BY: P3, which will use the real product rate card.
    """
    if months <= 0:
        raise ValueError("months must be positive")
    r = annual_rate / Decimal(12)
    if r == 0:
        return (principal / Decimal(months)).quantize(CENT, rounding=ROUND_HALF_UP)
    growth = (Decimal(1) + r) ** months
    return (principal * r * growth / (growth - Decimal(1))).quantize(
        CENT, rounding=ROUND_HALF_UP
    )


# ===========================================================================
# P2 - Intake and Document Extraction
# ===========================================================================

def validate_intake(state: LoanState) -> dict[str, Any]:
    """Check mandatory applicant fields and mandatory documents.

    OWNER: P2.  REPLACED BY: ``f1.nodes.intake.validate_intake``.

    Reads : ``applicant``, ``documents``
    Writes: ``intake_valid``, ``missing_fields``, ``missing_documents``,
            ``intake_errors``
    """
    node = "validate_intake"
    failure = injected_failure(state, node)
    if failure:
        return {
            **audit(state, node, failure, "injected intake failure"),
            "intake_valid": False,
            "missing_fields": [],
            "missing_documents": [],
            "intake_errors": [f"intake validation {failure} (injected for testing)"],
        }

    applicant = state.get("applicant")
    if applicant is None:
        return {
            **audit(state, node, "failed", "no applicant on state"),
            "intake_valid": False,
            "missing_fields": ["applicant"],
            "missing_documents": list(MANDATORY_DOCUMENTS),
            "intake_errors": ["no applicant payload supplied to the graph"],
        }

    missing_fields: list[str] = []
    # A missing income is recorded, never defaulted to zero.
    if applicant.declared_monthly_income is None:
        missing_fields.append("declared_monthly_income")
    if applicant.existing_monthly_debt is None:
        missing_fields.append("existing_monthly_debt")
    if applicant.credit_profile is None:
        missing_fields.append("credit_profile")

    present_types = {d.doc_type for d in state.get("documents", []) if d.present}
    missing_documents = [d for d in MANDATORY_DOCUMENTS if d not in present_types]

    errors: list[str] = []
    if missing_fields:
        errors.append("mandatory application fields are missing: " + ", ".join(missing_fields))
    if missing_documents:
        errors.append("mandatory documents are missing: " + ", ".join(missing_documents))

    valid = not missing_fields and not missing_documents
    return {
        **audit(
            state, node, "ok",
            f"valid={valid} missing_fields={len(missing_fields)} "
            f"missing_documents={len(missing_documents)}",
        ),
        "intake_valid": valid,
        "missing_fields": missing_fields,
        "missing_documents": missing_documents,
        "intake_errors": errors,
    }


def extract_documents(state: LoanState) -> dict[str, Any]:
    """Derive normalised financials from the supporting documents.

    OWNER: P2.  REPLACED BY: ``f1.nodes.extraction.extract_documents``
    (pypdf / pdfplumber / pandas against synthetic PDFs).

    Reads : ``applicant``, ``documents``
    Writes: ``extracted_income``, ``income_confidence``, ``bank_summary``,
            ``extraction_status``

    Confidence model (synthetic): full confidence when every mandatory
    document is present and multi-page; reduced for thin or absent evidence.
    """
    node = "extract_documents"
    failure = injected_failure(state, node)
    if failure:
        return {
            **audit(state, node, failure, "injected extraction failure"),
            "extracted_income": None,
            "income_confidence": None,
            "bank_summary": None,
            "extraction_status": "failed",
        }

    policy = load_policy()
    min_conf = policy.d("extraction", "min_confidence")
    applicant = state["applicant"]
    documents = state.get("documents", [])

    income_docs = [d for d in documents if d.doc_type == "income_proof" and d.present]
    bank_docs = [d for d in documents if d.doc_type == "bank_statement" and d.present]

    # Deterministic confidence: 0.40 base, +0.30 for income proof,
    # +0.30 for a bank statement, -0.35 if the bank statement is thin
    # (< 3 pages). A thin statement therefore lands at 0.65, below the
    # assumed 0.70 minimum, which is what drives the low-confidence route.
    confidence = Decimal("0.40")
    if income_docs:
        confidence += Decimal("0.30")
    if bank_docs:
        confidence += Decimal("0.30")
        if max(d.pages for d in bank_docs) < 3:
            confidence -= Decimal("0.35")
    confidence = confidence.quantize(RATIO)

    # The stub does not invent an income. If the applicant declared none and
    # no income document is present, extracted income stays None.
    extracted_income: Optional[Decimal] = None
    if income_docs and applicant.declared_monthly_income is not None:
        extracted_income = applicant.declared_monthly_income.quantize(CENT)
    elif applicant.declared_monthly_income is not None:
        extracted_income = applicant.declared_monthly_income.quantize(CENT)

    bank_summary: Optional[BankSummary] = None
    if bank_docs:
        months = max(1, max(d.pages for d in bank_docs))
        avg_credit = extracted_income
        avg_debit = applicant.existing_monthly_debt
        bank_summary = BankSummary(
            months_covered=months,
            average_monthly_credit=avg_credit,
            average_monthly_debit=avg_debit,
            minimum_balance=None,
            bounced_payments=0,
        )

    if extracted_income is None:
        status = "failed"
    elif confidence < min_conf:
        status = "low_confidence"
    elif bank_summary is None:
        status = "partial"
    else:
        status = "complete"

    return {
        **audit(state, node, "ok", f"status={status} confidence={confidence}"),
        "extracted_income": extracted_income,
        "income_confidence": confidence,
        "bank_summary": bank_summary,
        "extraction_status": status,
    }


# ===========================================================================
# P3 - Affordability Analysis  (parallel branch A)
# ===========================================================================

def affordability_analysis(state: LoanState) -> dict[str, Any]:
    """Compute instalment, DTI and disposable income.

    OWNER: P3.  REPLACED BY: ``f1.nodes.affordability.affordability_analysis``.

    Reads : ``applicant``, ``extracted_income``
    Writes: ``affordability``, ``branch_status['affordability']``

    Runs concurrently with ``credit_history_analysis``. It writes only its own
    key inside ``branch_status``; the dict-merge reducer keeps both writes.
    """
    node = "affordability_analysis"
    branch = "affordability"

    failure = injected_failure(state, node)
    if failure:
        return {
            **audit(state, node, failure, "injected affordability branch failure"),
            "affordability": AffordabilityResult(
                status="unavailable",
                reasons=(f"affordability branch {failure} (injected for testing)",),
            ),
            "branch_status": {branch: failure},
        }

    policy = load_policy()
    applicant = state["applicant"]
    income = state.get("extracted_income") or applicant.declared_monthly_income
    existing_debt = applicant.existing_monthly_debt

    # Missing inputs are reported, never defaulted to zero.
    blocking: list[str] = []
    if income is None:
        blocking.append("no verified or declared monthly income available")
    if existing_debt is None:
        blocking.append("existing monthly debt not supplied")
    if income is not None and income <= 0:
        blocking.append("monthly income is not a positive amount")

    if blocking:
        return {
            **audit(state, node, "ok", "inputs insufficient"),
            "affordability": AffordabilityResult(
                status="unavailable", reasons=tuple(blocking)
            ),
            "branch_status": {branch: "ok"},
        }

    assert income is not None and existing_debt is not None  # narrowed above
    instalment = monthly_repayment(
        applicant.requested_amount,
        policy.d("pricing", "nominal_annual_rate"),
        applicant.tenure_months,
    )
    total_obligation = existing_debt + instalment
    dti = (total_obligation / income).quantize(RATIO, rounding=ROUND_HALF_UP)
    disposable = (income - total_obligation).quantize(CENT)

    pass_max = policy.d("dti", "pass_max")
    marginal_max = policy.d("dti", "marginal_max")
    if dti <= pass_max:
        status = "pass"
    elif dti <= marginal_max:
        status = "marginal"
    else:
        status = "fail"

    reasons = [
        f"debt-to-income ratio is {dti} against an assumed pass threshold of {pass_max}",
        f"estimated monthly instalment computed over {applicant.tenure_months} months",
    ]
    if disposable < 0:
        reasons.append("estimated disposable income after obligations is negative")

    return {
        **audit(state, node, "ok", f"status={status} dti={dti}"),
        "affordability": AffordabilityResult(
            status=status,  # type: ignore[arg-type]
            monthly_repayment=instalment,
            dti_ratio=dti,
            disposable_income=disposable,
            reasons=tuple(reasons),
        ),
        "branch_status": {branch: "ok"},
    }


# ===========================================================================
# P4 - Credit-History Analysis  (parallel branch B)
# ===========================================================================

def credit_history_analysis(state: LoanState) -> dict[str, Any]:
    """Derive credit flags and a 0-100 behaviour score.

    OWNER: P4.  REPLACED BY: ``f1.nodes.credit_history.credit_history_analysis``.

    Reads : ``applicant.credit_profile``
    Writes: ``credit_history``, ``branch_status['credit_history']``

    Higher ``credit_points`` means better observed behaviour. This is a
    synthetic rule set, not a bureau score.
    """
    node = "credit_history_analysis"
    branch = "credit_history"

    failure = injected_failure(state, node)
    if failure:
        return {
            **audit(state, node, failure, "injected credit branch failure"),
            "credit_history": CreditHistoryResult(
                status="unavailable",
                reasons=(f"credit-history branch {failure} (injected for testing)",),
            ),
            "branch_status": {branch: failure},
        }

    policy = load_policy()
    profile = state["applicant"].credit_profile
    if profile is None:
        return {
            **audit(state, node, "ok", "no credit profile supplied"),
            "credit_history": CreditHistoryResult(
                status="unavailable",
                reasons=("no credit profile was supplied with the application",),
            ),
            "branch_status": {branch: "ok"},
        }

    points = Decimal(100)
    flags: list[str] = []
    reasons: list[str] = []

    if profile.late_payments_12m:
        points -= Decimal(8) * profile.late_payments_12m
        flags.append("late_payments")
        reasons.append(f"{profile.late_payments_12m} late payment(s) in the last 12 months")
    if profile.defaults_total:
        points -= Decimal(30) * profile.defaults_total
        flags.append("defaults")
        reasons.append(f"{profile.defaults_total} recorded default(s)")
    if profile.utilisation_pct > Decimal(30):
        points -= (profile.utilisation_pct - Decimal(30)) / Decimal(2)
        flags.append("high_utilisation")
        reasons.append(f"revolving utilisation is {profile.utilisation_pct}%")
    if profile.enquiries_6m:
        points -= Decimal(3) * profile.enquiries_6m
        if profile.enquiries_6m >= 3:
            flags.append("frequent_enquiries")
            reasons.append(f"{profile.enquiries_6m} credit enquiries in the last 6 months")
    if profile.oldest_account_months < 12:
        flags.append("thin_file")
        reasons.append("credit file is shorter than 12 months")

    score = int(max(Decimal(0), min(Decimal(100), points)))

    if score >= policy.i("credit", "clean_min"):
        status = "clean"
    elif score >= policy.i("credit", "minor_adverse_min"):
        status = "minor_adverse"
    else:
        status = "adverse"

    if not reasons:
        reasons.append("no adverse credit indicators found in the synthetic profile")

    return {
        **audit(state, node, "ok", f"status={status} points={score}"),
        "credit_history": CreditHistoryResult(
            status=status,  # type: ignore[arg-type]
            credit_points=score,
            flags=tuple(flags),
            reasons=tuple(reasons),
        ),
        "branch_status": {branch: "ok"},
    }


# ===========================================================================
# P5 - Risk Scoring and Policy Router
# ===========================================================================

def risk_scorer(state: LoanState) -> dict[str, Any]:
    """Turn merged evidence into a 0-100 risk score and a band.

    OWNER: P5.  REPLACED BY: ``f1.nodes.risk.risk_scorer``.

    Reads : ``evidence_summary``, ``affordability``, ``credit_history``,
            ``income_confidence``, ``extraction_status``
    Writes: ``risk_score``, ``risk_band``, ``decision_reasons``, ``policy_version``

    Higher score means higher risk. When the evidence is incomplete the score
    stays ``None`` and the band is ``INCOMPLETE`` - a partial analysis is
    never scored as if it were whole.
    """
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

    evidence = state.get("evidence_summary")
    reasons: list[str] = []

    confidence = state.get("income_confidence")
    min_conf = policy.d("extraction", "min_confidence")
    low_confidence = confidence is None or confidence < min_conf
    if low_confidence:
        shown = confidence if confidence is not None else "unavailable"
        reasons.append(
            f"document extraction confidence {shown} is below the assumed "
            f"minimum of {min_conf}"
        )

    if evidence is None or not evidence.analysis_complete:
        if evidence is not None:
            for branch in evidence.failed_branches:
                reasons.append(f"the {branch} analysis did not complete")
            for branch in evidence.missing_branches:
                reasons.append(f"the {branch} analysis produced no usable output")
            reasons.extend(evidence.conflicts)
        else:
            reasons.append("no merged evidence was available to score")
        return {
            **audit(state, node, "ok", "band=INCOMPLETE (evidence not complete)"),
            "risk_score": None,
            "risk_band": "INCOMPLETE",
            "decision_reasons": reasons,
            "policy_version": policy.version,
        }

    if low_confidence:
        return {
            **audit(state, node, "ok", "band=INCOMPLETE (low extraction confidence)"),
            "risk_score": None,
            "risk_band": "INCOMPLETE",
            "decision_reasons": reasons,
            "policy_version": policy.version,
        }

    affordability = state.get("affordability")
    credit = state.get("credit_history")
    # merge_evidence guarantees both are present and usable when
    # analysis_complete is True, but the scorer re-checks rather than assume.
    if affordability is None or credit is None or affordability.dti_ratio is None \
            or credit.credit_points is None:
        reasons.append("scored inputs were incomplete at scoring time")
        return {
            **audit(state, node, "ok", "band=INCOMPLETE (inputs incomplete)"),
            "risk_score": None,
            "risk_band": "INCOMPLETE",
            "decision_reasons": reasons,
            "policy_version": policy.version,
        }

    dti_capped = min(affordability.dti_ratio, Decimal(1))
    dti_component = dti_capped * Decimal(100) * policy.d("scoring", "dti_weight")
    credit_component = (
        Decimal(100 - credit.credit_points) * policy.d("scoring", "credit_weight")
    )

    penalty = Decimal(0)
    if affordability.status == "fail":
        penalty += policy.i("scoring", "penalties", "affordability_fail")
    elif affordability.status == "marginal":
        penalty += policy.i("scoring", "penalties", "affordability_marginal")
    if credit.status == "adverse":
        penalty += policy.i("scoring", "penalties", "credit_adverse")
    elif credit.status == "minor_adverse":
        penalty += policy.i("scoring", "penalties", "credit_minor_adverse")

    raw = dti_component + credit_component + penalty
    score = int(max(Decimal(0), min(Decimal(100), raw.quantize(Decimal("1"), rounding=ROUND_HALF_UP))))

    low_max = policy.i("risk_bands", "low_max")
    medium_max = policy.i("risk_bands", "medium_max")
    band = "LOW" if score <= low_max else ("MEDIUM" if score <= medium_max else "HIGH")

    reasons.extend([
        f"affordability assessment returned '{affordability.status}'",
        f"credit-history assessment returned '{credit.status}'",
        f"composite risk score {score} falls in the {band} band under policy "
        f"{policy.version}",
    ])

    return {
        **audit(state, node, "ok", f"score={score} band={band}"),
        "risk_score": score,
        "risk_band": band,  # type: ignore[arg-type]
        "decision_reasons": reasons,
        "policy_version": policy.version,
    }


#: Router precedence, highest priority first. P5 may reorder these, but the
#: list must stay explicit so the routing decision is always explainable.
ROUTER_PRECEDENCE = (
    "conflicting_evidence",
    "both_branches_unavailable",
    "low_extraction_confidence",
    "single_branch_unavailable",
    "risk_band",
)


def risk_router(state: LoanState) -> dict[str, Any]:
    """Select exactly one processing route. Deterministic, no randomness.

    OWNER: P5.  REPLACED BY: ``f1.nodes.risk.risk_router``.

    Reads : ``evidence_summary``, ``risk_band``, ``income_confidence``
    Writes: ``route``, ``decision_reasons``

    The route is written to state here; ``f1.graph`` reads it in a separate
    edge function. Keeping the decision in a node and the edge dumb means the
    decision is traced and testable on its own.
    """
    node = "risk_router"
    policy = load_policy()
    bf = policy.get("branch_failure")

    failure = injected_failure(state, node)
    if failure:
        return {
            **audit(state, node, failure, "injected router failure"),
            "route": "HUMAN_REVIEW",
            "decision_reasons": [
                f"routing {failure} (injected for testing); referred for human review"
            ],
        }

    evidence = state.get("evidence_summary")
    unavailable = set()
    conflicts: tuple[str, ...] = ()
    if evidence is not None:
        unavailable = set(evidence.failed_branches) | set(evidence.missing_branches)
        conflicts = evidence.conflicts

    confidence = state.get("income_confidence")
    low_confidence = confidence is None or confidence < policy.d("extraction", "min_confidence")

    if conflicts:
        route, why = bf["on_conflicting_evidence"], (
            "the two analyses disagree, so the application is referred for review"
        )
    elif len(unavailable) >= 2:
        route, why = bf["on_both_branches_failed"], (
            "neither analysis branch produced usable evidence"
        )
    elif low_confidence:
        route, why = bf["on_low_extraction_confidence"], (
            "extracted document confidence is below the assumed minimum"
        )
    elif len(unavailable) == 1:
        route, why = bf["on_single_branch_failure"], (
            f"the {next(iter(unavailable))} analysis did not produce usable evidence"
        )
    else:
        band = state.get("risk_band") or "INCOMPLETE"
        route = policy.get("routes")[band]
        why = f"risk band {band} maps to route {route} under policy {policy.version}"

    return {
        **audit(state, node, "ok", f"route={route}"),
        "route": route,
        "decision_reasons": [why],
    }


# ===========================================================================
# P6 - Outcome nodes and packaging
# ===========================================================================

def auto_recommendation(state: LoanState) -> dict[str, Any]:
    """LOW band outcome. Recommends standard underwriting review only.

    OWNER: P6.  REPLACED BY: ``f1.nodes.outcomes.auto_recommendation``.
    Writes: ``outcome_node``, ``decision_reasons``, ``required_actions``
    """
    node = "auto_recommendation"
    return {
        **audit(state, node, "ok"),
        "outcome_node": node,
        "decision_reasons": [
            "evidence is complete and the assessed risk sits in the lowest band"
        ],
        "required_actions": ["Proceed to standard underwriting review"],
    }


def additional_checks(state: LoanState) -> dict[str, Any]:
    """MEDIUM band outcome. Lists the further checks an analyst should run.

    OWNER: P6.  REPLACED BY: ``f1.nodes.outcomes.additional_checks``.
    """
    node = "additional_checks"
    actions = [
        "Verify declared income against an additional source",
        "Confirm the existing debt schedule with the applicant",
    ]
    affordability = state.get("affordability")
    if affordability and affordability.status == "marginal":
        actions.append("Re-test affordability at a longer tenure")
    return {
        **audit(state, node, "ok"),
        "outcome_node": node,
        "decision_reasons": [
            "assessed risk sits in the middle band, so supporting checks are required"
        ],
        "required_actions": actions,
    }


def human_review(state: LoanState) -> dict[str, Any]:
    """HIGH band and failure outcome. Always refers to a person.

    OWNER: P6.  REPLACED BY: ``f1.nodes.outcomes.human_review``.
    """
    node = "human_review"
    actions = ["Refer the application to an underwriter for manual assessment"]
    evidence = state.get("evidence_summary")
    if evidence is not None:
        for branch in (*evidence.failed_branches, *evidence.missing_branches):
            actions.append(f"Re-run the {branch} analysis before the review")
        if evidence.conflicts:
            actions.append("Reconcile the conflicting analysis outputs")
    return {
        **audit(state, node, "ok"),
        "outcome_node": node,
        "decision_reasons": [
            "the application requires human judgement and is not suitable for an "
            "automated recommendation"
        ],
        "required_actions": actions,
    }


def request_documents(state: LoanState) -> dict[str, Any]:
    """INCOMPLETE outcome. Reached from invalid intake OR from the router.

    OWNER: P6 (wording) / P2 (the missing-item list).
    REPLACED BY: ``f1.nodes.outcomes.request_documents``.

    This node also WRITES ``route`` because it can be reached directly from
    ``validate_intake``, before the router has ever run. That is the only
    place in the graph where a non-P5 node sets the route, and it is declared
    in ``state.NODE_OWNED_KEYS``.
    """
    node = "request_documents"
    actions: list[str] = []
    for field in state.get("missing_fields", []) or []:
        actions.append(f"Obtain the missing application field: {field}")
    for doc in state.get("missing_documents", []) or []:
        actions.append(f"Request the missing document: {doc}")

    extraction_status = state.get("extraction_status")
    if extraction_status in {"low_confidence", "partial"}:
        actions.append(
            "Request clearer or more complete supporting documents; the supplied "
            "set could not be read with sufficient confidence"
        )
    elif extraction_status == "failed":
        actions.append("Re-submit the supporting documents; extraction did not complete")

    evidence = state.get("evidence_summary")
    if evidence is not None and len(set(evidence.failed_branches) | set(evidence.missing_branches)) >= 2:
        actions.append("Re-run the assessment once the supporting evidence is available")

    if not actions:
        actions.append("Confirm the outstanding information with the applicant")

    reasons = list(state.get("intake_errors", []) or [])
    if not reasons:
        reasons = ["the application cannot be assessed with the information supplied"]

    return {
        **audit(state, node, "ok", f"{len(actions)} outstanding item(s)"),
        "outcome_node": node,
        "route": "REQUEST_DOCUMENTS",
        "decision_reasons": reasons,
        "required_actions": actions,
    }


#: Wording per outcome. Deliberately non-committal: nothing here approves or
#: rejects an application.
_RECOMMENDATION_TEXT: dict[str, str] = {
    "auto_recommendation": "Eligible for standard underwriting review",
    "additional_checks": "Proceed to underwriting after the listed supporting checks",
    "human_review": "Refer to a human underwriter before any further step",
    "request_documents": "Cannot be assessed yet; outstanding information is required",
}


def package_output(state: LoanState) -> dict[str, Any]:
    """Assemble the explainable recommendation package. Single exit node.

    OWNER: P6.  REPLACED BY: ``f1.nodes.outcomes.package_output``.

    Reads : everything.   Writes: ``recommendation_package``.
    ``final_approval`` is always ``False``.
    """
    node = "package_output"
    policy = load_policy()
    outcome = state.get("outcome_node") or "request_documents"
    evidence = state.get("evidence_summary")

    package = RecommendationPackage(
        application_id=state.get("applicant_id", "unknown"),
        run_id=state.get("run_id", "unknown"),
        policy_version=state.get("policy_version") or policy.version,
        risk_band=state.get("risk_band"),
        risk_score=state.get("risk_score"),
        route=state.get("route"),
        recommendation=_RECOMMENDATION_TEXT.get(
            outcome, "Refer to a human underwriter before any further step"
        ),
        reasons=tuple(state.get("decision_reasons", []) or ()),
        required_actions=tuple(state.get("required_actions", []) or ()),
        evidence_complete=bool(evidence.analysis_complete) if evidence else False,
    )
    return {
        **audit(state, node, "ok", f"outcome={outcome}"),
        "recommendation_package": package,
    }


__all__ = [
    "ROUTER_PRECEDENCE", "additional_checks", "affordability_analysis",
    "auto_recommendation", "credit_history_analysis", "extract_documents",
    "human_review", "monthly_repayment", "package_output", "request_documents",
    "risk_router", "risk_scorer", "validate_intake",
]
