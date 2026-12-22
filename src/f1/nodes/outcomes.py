"""
Vector F1 - Outcome nodes, packaging and the explainable output. (P6)
=====================================================================

OWNER: P6 (Outcomes, Packaging and Demo).

This module replaces the five P6 stubs in ``f1.nodes.stubs`` with the real
implementations. The graph topology does not change: ``f1.graph`` simply points
``DEFAULT_NODES`` at the functions here instead of at the stubs.

The four outcome nodes are the terminal branches of the router, one per route:

======================  =====================  ====================================
Route (set by P5)       Outcome node (P6)      Meaning
======================  =====================  ====================================
AUTO_RECOMMENDATION     auto_recommendation    LOW band; eligible for standard review
ADDITIONAL_CHECKS       additional_checks      MEDIUM band; list supporting checks
HUMAN_REVIEW            human_review           HIGH / failure; build a reviewer case
REQUEST_DOCUMENTS       request_documents      INCOMPLETE; list what is outstanding
======================  =====================  ====================================

``package_output`` is the single exit node. Every route converges on it, so it
must tolerate ``risk_band``, ``risk_score`` and ``route`` all being ``None``
(the invalid-intake path never scores). It assembles the explainable package:
route, decision reasons, evidence summary, the illustrative assumptions that
shaped the decision, the policy version, the node trace, and the disclaimer.

Contract every node here obeys (see ``docs/integration_guide.md``)
-----------------------------------------------------------------
* signature ``def node(state: LoanState) -> dict`` returning a PARTIAL update
* returns ONLY the keys it owns (``state.NODE_OWNED_KEYS``) plus the two audit
  keys from ``_common.audit``
* appends exactly one trace entry per execution
* never raises - a failure is reported as state, and every path still produces
  a valid package and a valid route
* honours ``injected_failure(state, node)`` so the failure-path tests keep
  working against the real code

>>> NOTHING HERE APPROVES OR REJECTS AN APPLICATION. <<<
Every outcome recommends a next step. ``final_approval`` is typed
``Literal[False]`` and the wording is checked against the words "approved",
"rejected" and "declined" by ``tests/test_outcomes.py``.
"""

from __future__ import annotations

from typing import Any, Optional

from f1.nodes._common import audit, injected_failure
from f1.policy import Policy, load_policy
from f1.state import LoanState, RecommendationPackage

# ---------------------------------------------------------------------------
# Wording per outcome. Deliberately non-committal: nothing approves or rejects.
# ``package_output`` reads this map, keyed on the outcome node that ran.
# ---------------------------------------------------------------------------

RECOMMENDATION_TEXT: dict[str, str] = {
    "auto_recommendation": "Eligible for standard underwriting review",
    "additional_checks": "Proceed to underwriting after the listed supporting checks",
    "human_review": "Refer to a human underwriter before any further step",
    "request_documents": "Cannot be assessed yet; outstanding information is required",
}

#: Fallback when the outcome node is somehow unknown: always refer to a person.
_SAFE_RECOMMENDATION = RECOMMENDATION_TEXT["human_review"]

#: A human always confirms. Appended to the lowest-risk outcome so the output
#: can never read as a standalone approval.
_HUMAN_CONFIRMS = (
    "A human underwriter confirms the final decision; this system never issues "
    "a binding approval or rejection"
)


# ===========================================================================
# Small, shared explainability helpers
# ===========================================================================

def _branch_status_label(state: LoanState, branch: str) -> Optional[str]:
    """Return the recorded health of one analysis branch, if any."""
    status = (state.get("branch_status") or {}).get(branch)
    return str(status) if status else None


def _unavailable_branches(state: LoanState) -> list[str]:
    """Branches the merger recorded as failed or missing, in a stable order."""
    evidence = state.get("evidence_summary")
    if evidence is None:
        return []
    seen: dict[str, None] = {}
    for branch in (*evidence.failed_branches, *evidence.missing_branches):
        seen.setdefault(branch, None)
    return list(seen)


def _case_summary_line(state: LoanState) -> str:
    """One-line underwriter header for the HIGH / failure path.

    Uses only classifications (band, score, branch statuses) - never a raw
    applicant figure - so it is safe to carry in the package and the trace.
    """
    band = state.get("risk_band") or "INCOMPLETE"
    score = state.get("risk_score")
    affordability = state.get("affordability")
    credit = state.get("credit_history")
    parts = [f"risk band {band}"]
    parts.append(f"score {score}" if score is not None else "score not computed")
    if affordability is not None:
        parts.append(f"affordability '{affordability.status}'")
    if credit is not None:
        parts.append(f"credit '{credit.status}'")
    return "Underwriter case summary: " + ", ".join(parts)


def _assumptions(policy: Policy) -> tuple[str, ...]:
    """The illustrative thresholds that shaped the decision, as plain text.

    Every value is an educational assumption read from ``policy.yaml``; none is
    real lending policy. Sourced from the policy so the package can never drift
    from the thresholds the scorer and router actually used.
    """
    lines = [
        f"Educational assumption: DTI at or below {policy.d('dti', 'pass_max')} "
        f"passes, at or below {policy.d('dti', 'marginal_max')} is marginal.",
        f"Educational assumption: risk score at or below {policy.i('risk_bands', 'low_max')} "
        f"is LOW, at or below {policy.i('risk_bands', 'medium_max')} is MEDIUM, "
        f"otherwise HIGH.",
        f"Educational assumption: extraction confidence below "
        f"{policy.d('extraction', 'min_confidence')} is treated as unreliable.",
        f"Educational assumption: risk weights are "
        f"{policy.d('scoring', 'dti_weight')} affordability and "
        f"{policy.d('scoring', 'credit_weight')} credit history.",
    ]
    disclaimer = policy.disclaimer
    if disclaimer:
        lines.append(disclaimer)
    return tuple(lines)


# ===========================================================================
# Outcome nodes - one per route
# ===========================================================================

def auto_recommendation(state: LoanState) -> dict[str, Any]:
    """LOW band outcome. Recommends standard underwriting review only.

    OWNER: P6.

    Reads : ``evidence_summary``, ``risk_band``, ``risk_score``
    Writes: ``outcome_node``, ``decision_reasons``, ``required_actions``

    This is the only outcome that can read as positive, so it is the one that
    most needs a non-committal frame: it recommends a review, never an approval,
    and always states that a human confirms the decision.
    """
    node = "auto_recommendation"
    failure = injected_failure(state, node)
    if failure:
        # Even a degraded lowest-risk outcome is referred to a person.
        return {
            **audit(state, node, failure, "injected outcome failure"),
            "outcome_node": node,
            "decision_reasons": [
                f"the low-risk outcome step {failure} (injected for testing); "
                "the application is referred for human confirmation"
            ],
            "required_actions": [
                "Refer the application to an underwriter for manual confirmation",
            ],
        }

    score = state.get("risk_score")
    band = state.get("risk_band") or "LOW"
    reasons = [
        "the evidence is complete and the assessed risk sits in the lowest band",
        (
            f"composite risk score {score} is within the {band} band"
            if score is not None
            else f"risk band {band} is the lowest routing band"
        ),
    ]
    return {
        **audit(state, node, "ok", f"band={band}"),
        "outcome_node": node,
        "decision_reasons": reasons,
        "required_actions": [
            "Proceed to standard underwriting review",
            _HUMAN_CONFIRMS,
        ],
    }


def additional_checks(state: LoanState) -> dict[str, Any]:
    """MEDIUM band outcome. Lists the further checks an analyst should run.

    OWNER: P6.

    Reads : ``affordability``, ``credit_history``, ``evidence_summary``
    Writes: ``outcome_node``, ``decision_reasons``, ``required_actions``

    The checks are derived from the actual signals in the evidence, so the list
    an analyst receives is specific to the application, not boilerplate.
    """
    node = "additional_checks"
    failure = injected_failure(state, node)
    if failure:
        return {
            **audit(state, node, failure, "injected outcome failure"),
            "outcome_node": node,
            "decision_reasons": [
                f"the additional-checks step {failure} (injected for testing); "
                "the application is referred for human assessment"
            ],
            "required_actions": [
                "Refer the application to an underwriter for manual assessment",
            ],
        }

    actions: list[str] = [
        "Verify declared income against an independent source",
        "Confirm the existing debt schedule with the applicant",
    ]

    affordability = state.get("affordability")
    if affordability is not None:
        if affordability.status == "marginal":
            actions.append(
                "Re-test affordability at a longer tenure or lower amount; the "
                "debt-to-income ratio is in the marginal band"
            )
        if (
            affordability.disposable_income is not None
            and affordability.disposable_income < 0
        ):
            actions.append(
                "Review estimated disposable income with the applicant; it is "
                "negative on the figures supplied"
            )

    credit = state.get("credit_history")
    if credit is not None:
        for flag in credit.flags:
            actions.append(
                f"Review the credit-history flag '{flag}' before underwriting"
            )

    reasons = [
        "assessed risk sits in the middle band, so supporting checks are "
        "required before the application proceeds",
    ]
    if credit is not None and credit.flags:
        reasons.append(
            "the credit history shows signals that warrant confirmation: "
            + ", ".join(credit.flags)
        )

    return {
        **audit(state, node, "ok", f"{len(actions)} check(s)"),
        "outcome_node": node,
        "decision_reasons": reasons,
        "required_actions": actions,
    }


def human_review(state: LoanState) -> dict[str, Any]:
    """HIGH band and failure outcome. Always refers to a person.

    OWNER: P6.

    Reads : ``evidence_summary``, ``risk_band``, ``risk_score``,
            ``affordability``, ``credit_history``
    Writes: ``outcome_node``, ``decision_reasons``, ``required_actions``

    This node is reached both for genuinely high-risk applications and for any
    run whose evidence is degraded (a failed branch, a conflict). It builds a
    short case summary so the underwriter starts with context, and lists the
    specific remediation each failure mode needs.
    """
    node = "human_review"
    failure = injected_failure(state, node)
    if failure:
        return {
            **audit(state, node, failure, "injected outcome failure"),
            "outcome_node": node,
            "decision_reasons": [
                f"the human-review step {failure} (injected for testing); the "
                "application remains with a human underwriter"
            ],
            "required_actions": [
                "Refer the application to an underwriter for manual assessment",
            ],
        }

    actions: list[str] = [
        "Refer the application to an underwriter for manual assessment",
        _case_summary_line(state),
    ]

    evidence = state.get("evidence_summary")
    for branch in _unavailable_branches(state):
        actions.append(f"Re-run the {branch} analysis before the review")
    if evidence is not None and evidence.conflicts:
        actions.append(
            "Reconcile the conflicting analysis outputs before deciding"
        )

    reasons = [
        "the application requires human judgement and is not suitable for an "
        "automated recommendation",
    ]
    if evidence is not None:
        if evidence.conflicts:
            reasons.append(
                "the two analyses disagree, which must be resolved by a person"
            )
        elif _unavailable_branches(state):
            reasons.append(
                "part of the analysis did not complete, so the risk picture is "
                "incomplete and cannot be auto-recommended"
            )

    return {
        **audit(state, node, "ok", f"band={state.get('risk_band')}"),
        "outcome_node": node,
        "decision_reasons": reasons,
        "required_actions": actions,
    }


def request_documents(state: LoanState) -> dict[str, Any]:
    """INCOMPLETE outcome. Reached from invalid intake OR from the router.

    OWNER: P6 (wording) / P2 (the missing-item list).

    Reads : ``missing_fields``, ``missing_documents``, ``extraction_status``,
            ``intake_errors``, ``evidence_summary``
    Writes: ``outcome_node``, ``route``, ``decision_reasons``, ``required_actions``

    This node also WRITES ``route`` because it can be reached directly from
    ``validate_intake``, before the router has ever run. That is the only place
    in the graph where a non-P5 node sets the route, and it is declared in
    ``state.NODE_OWNED_KEYS``. In the invalid-intake case there is no
    ``evidence_summary`` at all, which is why every read below is guarded.
    """
    node = "request_documents"
    failure = injected_failure(state, node)
    if failure:
        return {
            **audit(state, node, failure, "injected outcome failure"),
            "outcome_node": node,
            "route": "REQUEST_DOCUMENTS",
            "decision_reasons": [
                f"the request-documents step {failure} (injected for testing); "
                "the application still needs outstanding information"
            ],
            "required_actions": [
                "Confirm the outstanding information with the applicant",
            ],
        }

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
        actions.append(
            "Re-submit the supporting documents; extraction did not complete"
        )

    if len(_unavailable_branches(state)) >= 2:
        actions.append(
            "Re-run the assessment once the supporting evidence is available; "
            "neither analysis branch produced usable output"
        )

    if not actions:
        actions.append("Confirm the outstanding information with the applicant")

    reasons = list(state.get("intake_errors", []) or [])
    if not reasons:
        reasons = [
            "the application cannot be assessed with the information supplied"
        ]

    return {
        **audit(state, node, "ok", f"{len(actions)} outstanding item(s)"),
        "outcome_node": node,
        "route": "REQUEST_DOCUMENTS",
        "decision_reasons": reasons,
        "required_actions": actions,
    }


# ===========================================================================
# package_output - the single exit node
# ===========================================================================

def _evidence_projection(state: LoanState) -> Optional[dict[str, Any]]:
    """The merged evidence as a plain dict for the package, or ``None``.

    ``model_dump`` keeps the Decimal-as-string projection the merger already
    produced, so no float ever enters the package.
    """
    evidence = state.get("evidence_summary")
    return evidence.model_dump() if evidence is not None else None


def _assert_no_binding_language(package: RecommendationPackage) -> None:
    """Defence in depth: the package must never read as a binding decision.

    The wording map is controlled, but this guard means a future edit to it
    cannot slip an approval or rejection through. It inspects only the fields a
    reader treats as the verdict - not the reasons, which may legitimately
    quote an applicant's own words such as 'the loan was declined elsewhere'.
    """
    banned = ("approved", "rejected", "declined")
    verdict = package.recommendation.lower()
    for word in banned:
        if word in verdict:
            raise AssertionError(
                f"package recommendation contains binding language {word!r}: "
                f"{package.recommendation!r}"
            )
    assert package.final_approval is False


def package_output(state: LoanState) -> dict[str, Any]:
    """Assemble the explainable recommendation package. Single exit node.

    OWNER: P6.

    Reads : everything.   Writes: ``recommendation_package``.

    Guarantees:
      * every mandatory field is populated (application id, run id, policy
        version, recommendation, disclaimer);
      * ``final_approval`` is always ``False`` and the recommendation never
        reads as a binding decision;
      * the package is produced on every path, including a run where this node
        itself was asked to fail - it then degrades to a conservative
        human-review package rather than producing nothing.
    """
    node = "package_output"
    policy = load_policy()
    outcome = state.get("outcome_node") or "request_documents"
    evidence = state.get("evidence_summary")
    trace = tuple(e.node for e in state.get("node_trace", []) or ())

    failure = injected_failure(state, node)
    if failure:
        # The exit node must still emit a valid package, or the run has no
        # output at all. Degrade to a conservative human-review recommendation.
        package = RecommendationPackage(
            application_id=state.get("applicant_id", "unknown"),
            run_id=state.get("run_id", "unknown"),
            policy_version=state.get("policy_version") or policy.version,
            risk_band=state.get("risk_band"),
            risk_score=state.get("risk_score"),
            route=state.get("route"),
            recommendation=_SAFE_RECOMMENDATION,
            reasons=(
                f"packaging {failure} (injected for testing); a conservative "
                "human-review package was produced so the run still has output",
            ),
            required_actions=(
                "Refer the application to an underwriter for manual assessment",
            ),
            evidence_complete=bool(evidence.analysis_complete) if evidence else False,
            assumptions=_assumptions(policy),
            evidence=_evidence_projection(state),
            trace=trace,
        )
        _assert_no_binding_language(package)
        return {
            **audit(state, node, failure, "injected packaging failure"),
            "recommendation_package": package,
        }

    package = RecommendationPackage(
        application_id=state.get("applicant_id", "unknown"),
        run_id=state.get("run_id", "unknown"),
        policy_version=state.get("policy_version") or policy.version,
        risk_band=state.get("risk_band"),
        risk_score=state.get("risk_score"),
        route=state.get("route"),
        recommendation=RECOMMENDATION_TEXT.get(outcome, _SAFE_RECOMMENDATION),
        reasons=tuple(state.get("decision_reasons", []) or ()),
        required_actions=tuple(state.get("required_actions", []) or ()),
        evidence_complete=bool(evidence.analysis_complete) if evidence else False,
        assumptions=_assumptions(policy),
        evidence=_evidence_projection(state),
        trace=trace,
    )
    _assert_no_binding_language(package)

    return {
        **audit(state, node, "ok", f"outcome={outcome}"),
        "recommendation_package": package,
    }


__all__ = [
    "RECOMMENDATION_TEXT",
    "additional_checks",
    "auto_recommendation",
    "human_review",
    "package_output",
    "request_documents",
]
