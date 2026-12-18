"""Shared pytest fixtures for the Vector F1 test suite. OWNER: P1."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from f1.fixtures import Scenario, load_scenarios
from f1.graph import compile_graph, run_application
from f1.nodes import stubs
from f1.nodes.merge_evidence import merge_evidence
from f1.policy import load_policy
from f1.state import (
    AffordabilityResult,
    Applicant,
    CreditHistoryResult,
    CreditProfile,
    DocumentRef,
    LoanState,
    initial_state,
)


@pytest.fixture(scope="session")
def policy():
    return load_policy()


@pytest.fixture(scope="session")
def scenarios() -> dict[str, Scenario]:
    return load_scenarios()


@pytest.fixture(scope="session")
def app():
    """One compiled graph reused across the suite - compilation is not free."""
    return compile_graph()


@pytest.fixture(scope="session")
def runs(app, scenarios) -> dict[str, LoanState]:
    """Every scenario executed once, keyed by scenario name."""
    return {
        key: run_application(
            sc.applicant, sc.documents,
            failure_injection=sc.failure_injection, app=app,
        )
        for key, sc in scenarios.items()
    }


# ---------------------------------------------------------------------------
# Builders for unit-testing individual nodes
# ---------------------------------------------------------------------------

def make_applicant(**overrides: Any) -> Applicant:
    """A complete synthetic applicant; override any field per test."""
    base: dict[str, Any] = {
        "applicant_id": "APP-TEST",
        "full_name": "Synthetic Test Applicant",
        "declared_monthly_income": Decimal("85000"),
        "existing_monthly_debt": Decimal("8000"),
        "requested_amount": Decimal("500000"),
        "tenure_months": 36,
        "employment_type": "salaried",
        "credit_profile": CreditProfile(
            late_payments_12m=0, defaults_total=0,
            utilisation_pct=Decimal("20"), enquiries_6m=1,
            oldest_account_months=60,
        ),
    }
    base.update(overrides)
    return Applicant(**base)


def make_documents(bank_pages: int = 6, include: tuple[str, ...] | None = None) -> list[DocumentRef]:
    wanted = include or ("identity_proof", "income_proof", "bank_statement")
    pages = {"identity_proof": 1, "income_proof": 3, "bank_statement": bank_pages}
    return [
        DocumentRef(doc_id=f"DOC-{t}", doc_type=t, present=True, pages=pages[t])  # type: ignore[arg-type]
        for t in wanted
    ]


def state_for(
    applicant: Applicant | None = None,
    documents: list[DocumentRef] | None = None,
    **extra: Any,
) -> LoanState:
    """A fresh initial state with optional direct field overrides."""
    st = initial_state(
        applicant or make_applicant(),
        documents if documents is not None else make_documents(),
        run_id="run-test",
        policy_version="0.1.0-educational",
        failure_injection=list(extra.pop("failure_injection", []) or []),
    )
    st.update(extra)  # type: ignore[typeddict-item]
    return st


def advance(state: LoanState, *nodes: str) -> LoanState:
    """Apply the named stub nodes in order, merging each partial update.

    Reducer-backed keys are merged the way LangGraph would, so a state built
    here matches what a node receives inside a real run.
    """
    registry = {
        "validate_intake": stubs.validate_intake,
        "extract_documents": stubs.extract_documents,
        "affordability_analysis": stubs.affordability_analysis,
        "credit_history_analysis": stubs.credit_history_analysis,
        "merge_evidence": merge_evidence,
        "risk_scorer": stubs.risk_scorer,
        "risk_router": stubs.risk_router,
    }
    current: LoanState = dict(state)  # type: ignore[assignment]
    for name in nodes:
        update = registry[name](current)
        for key, value in update.items():
            if key in ("node_trace", "decision_reasons", "required_actions"):
                current[key] = list(current.get(key, [])) + list(value)  # type: ignore[literal-required]
            elif key in ("timestamps", "branch_status"):
                merged = dict(current.get(key, {}))  # type: ignore[literal-required]
                merged.update(value)
                current[key] = merged  # type: ignore[literal-required]
            else:
                current[key] = value  # type: ignore[literal-required]
    return current


def affordability(status: str = "pass", **kw: Any) -> AffordabilityResult:
    base: dict[str, Any] = {
        "status": status,
        "monthly_repayment": Decimal("16607.15"),
        "dti_ratio": Decimal("0.2895"),
        "disposable_income": Decimal("60392.85"),
        "reasons": ("synthetic affordability result",),
    }
    base.update(kw)
    return AffordabilityResult(**base)


def credit(status: str = "clean", **kw: Any) -> CreditHistoryResult:
    base: dict[str, Any] = {
        "status": status,
        "credit_points": 97,
        "flags": (),
        "reasons": ("synthetic credit result",),
    }
    base.update(kw)
    return CreditHistoryResult(**base)


@pytest.fixture
def builders():
    """Expose the builders to tests as one object."""
    return type("Builders", (), {
        "applicant": staticmethod(make_applicant),
        "documents": staticmethod(make_documents),
        "state": staticmethod(state_for),
        "advance": staticmethod(advance),
        "affordability": staticmethod(affordability),
        "credit": staticmethod(credit),
    })
