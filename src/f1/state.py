"""
Vector F1 - Shared state contract.
==================================

OWNER: P1 (Graph Architect and Integration Lead)

This module is the single integration contract between all six modules.
Changing a field name or its reducer is a breaking change for the whole
team, so every edit must go through a P1 review.

Two layers are used deliberately:

1. ``LoanState`` - a ``TypedDict`` consumed by LangGraph. LangGraph merges
   partial updates returned by nodes into this dict. Fields written by more
   than one node in the SAME superstep (the parallel branches) carry an
   ``Annotated[..., reducer]`` so concurrent writes merge instead of raising
   ``InvalidUpdateError``.

2. Pydantic v2 models - used to validate the domain objects that travel
   inside the state (applicant, branch results, recommendation package).
   This gives real validation without forcing LangGraph to serialise
   a Pydantic root model on every superstep.

MONEY RULE
    Every monetary value is ``decimal.Decimal``. Float arithmetic is banned
    anywhere in this project.

MISSING DATA RULE
    A missing financial value is ``None``. It is never silently replaced
    with ``Decimal("0")``. Nodes that cannot compute must report a status
    of ``unavailable`` and an explicit reason.

EDUCATIONAL PROTOTYPE
    Nothing in this system issues a binding loan approval or rejection.
    ``final_approval`` is always ``False``.
"""

from __future__ import annotations

import operator
from decimal import Decimal
from typing import Annotated, Any, Literal, Optional, TypedDict

from pydantic import BaseModel, ConfigDict, Field, field_validator

# ---------------------------------------------------------------------------
# Controlled vocabularies
# ---------------------------------------------------------------------------

#: Health of one analysis branch. ``pending`` is the initial value.
BranchState = Literal["pending", "ok", "failed", "timeout", "skipped"]

#: Outcome of the affordability branch (owned by P3).
AffordabilityStatus = Literal["pass", "marginal", "fail", "unavailable"]

#: Outcome of the credit-history branch (owned by P4).
CreditStatus = Literal["clean", "minor_adverse", "adverse", "unavailable"]

#: Extraction outcome (owned by P2).
ExtractionStatus = Literal["complete", "partial", "low_confidence", "failed"]

#: Risk classification (owned by P5).
RiskBand = Literal["LOW", "MEDIUM", "HIGH", "INCOMPLETE"]

#: Processing route (owned by P5). One route per outcome node.
Route = Literal[
    "AUTO_RECOMMENDATION",
    "ADDITIONAL_CHECKS",
    "HUMAN_REVIEW",
    "REQUEST_DOCUMENTS",
]

#: Node execution status recorded in the trace.
NodeStatus = Literal["ok", "failed", "timeout", "skipped"]

#: Document types the intake validator knows about (owned by P2).
DocumentType = Literal[
    "identity_proof",
    "income_proof",
    "bank_statement",
    "address_proof",
    "employment_proof",
]

#: Documents that must be present for intake to be considered valid.
#: P2 owns this list; P1 keeps it here only so the stub and the real
#: validator agree on the contract.
MANDATORY_DOCUMENTS: tuple[DocumentType, ...] = (
    "identity_proof",
    "income_proof",
    "bank_statement",
)


# ---------------------------------------------------------------------------
# Pydantic v2 domain models
# ---------------------------------------------------------------------------

class _Base(BaseModel):
    """Shared config. Strict-ish: unknown keys are rejected so an integration
    mistake surfaces at the boundary rather than three nodes later."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        arbitrary_types_allowed=False,
        validate_assignment=True,
    )


class DocumentRef(_Base):
    """A reference to a synthetic supporting document.

    OWNER: P2. No document bytes ever enter the state - only references.
    """

    doc_id: str = Field(min_length=1)
    doc_type: DocumentType
    present: bool = True
    pages: int = Field(default=1, ge=0)


class CreditProfile(_Base):
    """Synthetic credit-bureau-like signals attached to an application.

    OWNER: P4 consumes this. In the real system P4 would fetch it from a
    bureau adapter; for the prototype it is supplied with the fixture.
    """

    late_payments_12m: int = Field(default=0, ge=0)
    defaults_total: int = Field(default=0, ge=0)
    utilisation_pct: Decimal = Field(default=Decimal("0"), ge=0, le=100)
    enquiries_6m: int = Field(default=0, ge=0)
    oldest_account_months: int = Field(default=0, ge=0)


class Applicant(_Base):
    """Synthetic loan applicant.

    OWNER: P2 (produced by intake). Read by P3, P4, P5.

    ``declared_monthly_income`` is Optional on purpose: an application may
    arrive without it, and the system must not substitute zero.
    """

    applicant_id: str = Field(min_length=1)
    full_name: Optional[str] = None
    declared_monthly_income: Optional[Decimal] = Field(default=None, ge=0)
    existing_monthly_debt: Optional[Decimal] = Field(default=None, ge=0)
    requested_amount: Decimal = Field(gt=0)
    tenure_months: int = Field(gt=0, le=360)
    employment_type: Literal["salaried", "self_employed", "contract", "unknown"] = "unknown"
    credit_profile: Optional[CreditProfile] = None

    @field_validator("declared_monthly_income", "existing_monthly_debt", "requested_amount", mode="before")
    @classmethod
    def _coerce_money(cls, v: Any) -> Any:
        """Accept str/int from JSON fixtures, never float."""
        if v is None or isinstance(v, Decimal):
            return v
        if isinstance(v, float):
            raise ValueError(
                "float is not permitted for monetary values; pass a string or Decimal"
            )
        return Decimal(str(v))


class BankSummary(_Base):
    """Normalised bank-statement summary.

    OWNER: P2 (extraction). Read by P3.
    """

    months_covered: int = Field(ge=0)
    average_monthly_credit: Optional[Decimal] = None
    average_monthly_debit: Optional[Decimal] = None
    minimum_balance: Optional[Decimal] = None
    bounced_payments: int = Field(default=0, ge=0)


class AffordabilityResult(_Base):
    """Output of the affordability branch.

    OWNER: P3.
    """

    status: AffordabilityStatus
    monthly_repayment: Optional[Decimal] = None
    dti_ratio: Optional[Decimal] = None
    disposable_income: Optional[Decimal] = None
    reasons: tuple[str, ...] = ()


class CreditHistoryResult(_Base):
    """Output of the credit-history branch.

    OWNER: P4.
    """

    status: CreditStatus
    credit_points: Optional[int] = Field(default=None, ge=0, le=100)
    flags: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()


class EvidenceSummary(_Base):
    """Merged view of both analysis branches.

    OWNER: P1 (merge_evidence). Read by P5.

    ``analysis_complete`` is True only when BOTH branches reported ``ok``
    AND both produced a usable payload. A failed branch is never rendered
    as a successful one.
    """

    analysis_complete: bool
    affordability: Optional[dict[str, Any]] = None
    credit_history: Optional[dict[str, Any]] = None
    failed_branches: tuple[str, ...] = ()
    missing_branches: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


class NodeTraceEntry(_Base):
    """One line of the execution trace.

    OWNER: every node appends exactly one entry per execution.
    Contains no applicant financial data - see the logging policy.
    """

    node: str
    status: NodeStatus
    run_id: str
    applicant_id: str
    timestamp: str
    detail: Optional[str] = None


class RecommendationPackage(_Base):
    """Final explainable output.

    OWNER: P6 (package_output).

    ``final_approval`` is hard-wired to False. This prototype never issues a
    binding lending decision.

    The last three fields (``assumptions``, ``evidence``, ``trace``) complete
    the package schema P6 is responsible for (route, decision_reasons,
    evidence_summary, assumptions, policy_version, node_trace, disclaimer).
    They are additive and defaulted, so every existing construction of this
    model stays valid. See ``docs/decisions.md`` ADR-013.
    """

    application_id: str
    run_id: str
    policy_version: str
    risk_band: Optional[RiskBand] = None
    risk_score: Optional[int] = None
    route: Optional[Route] = None
    recommendation: str
    reasons: tuple[str, ...] = ()
    required_actions: tuple[str, ...] = ()
    evidence_complete: bool = False
    final_approval: Literal[False] = False
    disclaimer: str = (
        "Educational prototype output. Not a lending decision and not "
        "derived from real applicant, bank or credit bureau data."
    )
    #: Each illustrative threshold that shaped this decision, as plain text.
    assumptions: tuple[str, ...] = ()
    #: Projection of the merged ``evidence_summary`` (Decimals already strings).
    #: ``None`` when no analysis ran (for example an invalid-intake run).
    evidence: Optional[dict[str, Any]] = None
    #: The ordered node names that executed, lifted from ``node_trace``.
    trace: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# Reducers
#
# A reducer is only needed where TWO OR MORE nodes can write the same key in
# the SAME LangGraph superstep. In this graph that is exactly the fan-out
# pair (affordability_analysis, credit_history_analysis).
# ---------------------------------------------------------------------------

def merge_branch_status(
    left: Optional[dict[str, BranchState]],
    right: Optional[dict[str, BranchState]],
) -> dict[str, BranchState]:
    """Shallow-merge branch health maps written concurrently.

    Each branch only ever writes its own key, so a shallow merge is lossless.
    """
    merged: dict[str, BranchState] = dict(left or {})
    merged.update(right or {})
    return merged


def merge_timestamps(
    left: Optional[dict[str, str]],
    right: Optional[dict[str, str]],
) -> dict[str, str]:
    """Shallow-merge ``{node_name: iso8601}`` maps written concurrently."""
    merged: dict[str, str] = dict(left or {})
    merged.update(right or {})
    return merged


def keep_last(left: Any, right: Any) -> Any:
    """Last non-None write wins.

    Used for scalar fields that a *re-entrant* node may rewrite (for example
    ``route``, which request_documents can be reached by twice). Never used
    for the parallel branch fields.
    """
    return left if right is None else right


# ---------------------------------------------------------------------------
# LangGraph state
# ---------------------------------------------------------------------------

class LoanState(TypedDict, total=False):
    """The shared state passed between every node in the StateGraph.

    OWNERSHIP TABLE
    ---------------
    Every node MUST return only the keys it owns. Returning a key you do not
    own is an integration bug and ``tests/test_graph.py::test_state_ownership``
    will fail the build.

    ======================  ========  ==========================  ===========
    Field                   Owner     Written by                  Reducer
    ======================  ========  ==========================  ===========
    applicant               caller    graph input                 -
    documents               caller    graph input                 -
    applicant_id            caller    graph input                 -
    failure_injection       caller    graph input (test only)     -
    ----------------------  --------  --------------------------  -----------
    intake_valid            P2        validate_intake             -
    missing_fields          P2        validate_intake             -
    missing_documents       P2        validate_intake             -
    intake_errors           P2        validate_intake             -
    ----------------------  --------  --------------------------  -----------
    extracted_income        P2        extract_documents           -
    income_confidence       P2        extract_documents           -
    bank_summary            P2        extract_documents           -
    extraction_status       P2        extract_documents           -
    ----------------------  --------  --------------------------  -----------
    affordability           P3        affordability_analysis      -
    ----------------------  --------  --------------------------  -----------
    credit_history          P4        credit_history_analysis     -
    ----------------------  --------  --------------------------  -----------
    branch_status           P3+P4     BOTH parallel branches      merge dict
    ----------------------  --------  --------------------------  -----------
    evidence_summary        P1        merge_evidence              -
    ----------------------  --------  --------------------------  -----------
    risk_score              P5        risk_scorer                 -
    risk_band               P5        risk_scorer                 -
    route                   P5        risk_router                 -
    decision_reasons        P5+P6     risk_scorer, outcome nodes  list concat
    ----------------------  --------  --------------------------  -----------
    outcome_node            P6        the four outcome nodes      -
    required_actions        P2/P6     request_documents, outcomes list concat
    recommendation_package  P6        package_output              -
    ----------------------  --------  --------------------------  -----------
    policy_version          P1        graph input / risk_scorer   -
    run_id                  P1        graph input                 -
    node_trace              ALL       every node                  list concat
    timestamps              ALL       every node                  merge dict
    ======================  ========  ==========================  ===========
    """

    # --- Raw inputs (supplied by the caller) --------------------------------
    applicant: Applicant
    documents: list[DocumentRef]
    applicant_id: str
    #: Test-only hook. Entries are ``"<node_name>"`` or ``"<node_name>:timeout"``.
    #: Production runs leave this empty.
    failure_injection: list[str]

    # --- Intake validation (P2) ---------------------------------------------
    intake_valid: Optional[bool]
    missing_fields: list[str]
    missing_documents: list[str]
    intake_errors: list[str]

    # --- Document extraction (P2) -------------------------------------------
    extracted_income: Optional[Decimal]
    income_confidence: Optional[Decimal]
    bank_summary: Optional[BankSummary]
    extraction_status: Optional[ExtractionStatus]

    # --- Affordability branch (P3) ------------------------------------------
    affordability: Optional[AffordabilityResult]

    # --- Credit-history branch (P4) -----------------------------------------
    credit_history: Optional[CreditHistoryResult]

    # --- Branch health, written concurrently by P3 and P4 -------------------
    branch_status: Annotated[dict[str, BranchState], merge_branch_status]

    # --- Merged evidence (P1) -----------------------------------------------
    evidence_summary: Optional[EvidenceSummary]

    # --- Risk decision (P5) --------------------------------------------------
    risk_score: Optional[int]
    risk_band: Optional[RiskBand]
    route: Optional[Route]
    decision_reasons: Annotated[list[str], operator.add]

    # --- Outcome and final output (P6) --------------------------------------
    outcome_node: Optional[str]
    required_actions: Annotated[list[str], operator.add]
    recommendation_package: Optional[RecommendationPackage]

    # --- Audit (P1) ----------------------------------------------------------
    policy_version: str
    run_id: str
    node_trace: Annotated[list[NodeTraceEntry], operator.add]
    timestamps: Annotated[dict[str, str], merge_timestamps]


# ---------------------------------------------------------------------------
# State construction helper
# ---------------------------------------------------------------------------

def initial_state(
    applicant: Applicant,
    documents: list[DocumentRef] | None = None,
    *,
    run_id: str | None = None,
    policy_version: str = "unset",
    failure_injection: list[str] | None = None,
) -> LoanState:
    """Build a fully-initialised ``LoanState``.

    Every reduced key is seeded with an empty container. LangGraph applies a
    reducer against the *current* value, so seeding here removes a whole class
    of first-write edge cases.

    Always use this helper (or ``f1.graph.run_application``) to start a run.
    """
    import uuid

    return LoanState(
        applicant=applicant,
        documents=list(documents or []),
        applicant_id=applicant.applicant_id,
        failure_injection=list(failure_injection or []),
        intake_valid=None,
        missing_fields=[],
        missing_documents=[],
        intake_errors=[],
        extracted_income=None,
        income_confidence=None,
        bank_summary=None,
        extraction_status=None,
        affordability=None,
        credit_history=None,
        branch_status={"affordability": "pending", "credit_history": "pending"},
        evidence_summary=None,
        risk_score=None,
        risk_band=None,
        route=None,
        decision_reasons=[],
        outcome_node=None,
        required_actions=[],
        recommendation_package=None,
        policy_version=policy_version,
        run_id=run_id or str(uuid.uuid4()),
        node_trace=[],
        timestamps={},
    )


#: Keys each node is permitted to return. Enforced by tests so that a module
#: owner cannot accidentally clobber another module's field.
NODE_OWNED_KEYS: dict[str, set[str]] = {
    "validate_intake": {
        "intake_valid", "missing_fields", "missing_documents", "intake_errors",
    },
    "extract_documents": {
        "extracted_income", "income_confidence", "bank_summary", "extraction_status",
    },
    "affordability_analysis": {"affordability", "branch_status"},
    "credit_history_analysis": {"credit_history", "branch_status"},
    "merge_evidence": {"evidence_summary", "branch_status"},
    "risk_scorer": {"risk_score", "risk_band", "decision_reasons", "policy_version"},
    "risk_router": {"route", "decision_reasons"},
    "auto_recommendation": {"outcome_node", "decision_reasons", "required_actions"},
    "additional_checks": {"outcome_node", "decision_reasons", "required_actions"},
    "human_review": {"outcome_node", "decision_reasons", "required_actions"},
    "request_documents": {"outcome_node", "decision_reasons", "required_actions", "route"},
    "package_output": {"recommendation_package"},
}

#: Keys every node may always return (audit fields).
UNIVERSAL_KEYS: set[str] = {"node_trace", "timestamps"}

__all__ = [
    "Applicant", "AffordabilityResult", "BankSummary", "BranchState",
    "CreditHistoryResult", "CreditProfile", "DocumentRef", "DocumentType",
    "EvidenceSummary", "ExtractionStatus", "LoanState", "MANDATORY_DOCUMENTS",
    "NODE_OWNED_KEYS", "NodeStatus", "NodeTraceEntry", "RecommendationPackage",
    "RiskBand", "Route", "UNIVERSAL_KEYS", "AffordabilityStatus", "CreditStatus",
    "initial_state", "keep_last", "merge_branch_status", "merge_timestamps",
]
