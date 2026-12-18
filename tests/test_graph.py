"""
Graph-level integration tests. OWNER: P1.

Covers: compilation, topology, parallel execution, fan-in exactly once,
trace completeness, state ownership, determinism, logging privacy and the
guarantee that no scenario raises an unhandled exception.
"""

from __future__ import annotations

import logging
from decimal import Decimal

import pytest

from f1.graph import (
    DEFAULT_NODES,
    OUTCOME_NODES,
    ROUTE_TO_NODE,
    build_graph,
    compile_graph,
    export_mermaid,
    route_after_intake,
    route_after_risk,
)
from f1.nodes import stubs
from f1.nodes.merge_evidence import merge_evidence
from f1.state import NODE_OWNED_KEYS, UNIVERSAL_KEYS

from conftest import advance, make_applicant, make_documents, state_for

ALL_NODES = tuple(DEFAULT_NODES)


# ---------------------------------------------------------------------------
# Compilation and topology
# ---------------------------------------------------------------------------

def test_graph_compiles(app):
    assert app is not None


def test_every_declared_node_is_in_the_graph(app):
    present = set(app.get_graph().nodes)
    for name in ALL_NODES:
        assert name in present, f"{name} missing from the compiled graph"


def test_no_unreachable_nodes(app):
    """Every node must have at least one inbound edge from another node."""
    graph = app.get_graph()
    targets = {e.target for e in graph.edges}
    for name in ALL_NODES:
        assert name in targets, f"{name} is unreachable"


def test_every_outcome_converges_on_package_output(app):
    edges = {(e.source, e.target) for e in app.get_graph().edges}
    for outcome in OUTCOME_NODES:
        assert (outcome, "package_output") in edges


def test_package_output_reaches_end(app):
    edges = {(e.source, e.target) for e in app.get_graph().edges}
    assert ("package_output", "__end__") in edges


def test_both_branches_fan_in_to_merge(app):
    edges = {(e.source, e.target) for e in app.get_graph().edges}
    assert ("extract_documents", "affordability_analysis") in edges
    assert ("extract_documents", "credit_history_analysis") in edges
    assert ("affordability_analysis", "merge_evidence") in edges
    assert ("credit_history_analysis", "merge_evidence") in edges


def test_unknown_node_override_is_rejected():
    with pytest.raises(KeyError):
        build_graph({"not_a_real_node": lambda s: {}})


def test_override_is_actually_used(app, scenarios):
    """The integration seam works: a replacement node runs instead of the stub."""
    calls: list[str] = []

    def fake_affordability(state):
        calls.append("called")
        return {
            **stubs.affordability_analysis(state),
        }

    custom = compile_graph({"affordability_analysis": fake_affordability})
    sc = scenarios["low_risk"]
    from f1.graph import run_application
    run_application(sc.applicant, sc.documents, app=custom)
    assert calls, "the overridden node was never executed"


def test_mermaid_is_generated_from_the_compiled_graph(app):
    mermaid = export_mermaid(app)
    assert "graph TD" in mermaid
    for name in ALL_NODES:
        assert name in mermaid


# ---------------------------------------------------------------------------
# Execution: every scenario completes
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", [
    "low_risk", "medium_risk", "high_risk", "missing_document",
    "affordability_branch_failure", "credit_branch_failure",
    "low_extraction_confidence",
])
def test_scenario_runs_without_unhandled_exception(runs, key):
    assert runs[key] is not None


@pytest.mark.parametrize("key", [
    "low_risk", "medium_risk", "high_risk", "missing_document",
    "affordability_branch_failure", "credit_branch_failure",
    "low_extraction_confidence",
])
def test_every_scenario_produces_a_package(runs, key):
    package = runs[key].get("recommendation_package")
    assert package is not None, f"{key} produced no recommendation package"
    assert package.application_id == runs[key]["applicant_id"]
    assert package.run_id == runs[key]["run_id"]


@pytest.mark.parametrize("key", [
    "low_risk", "medium_risk", "high_risk", "missing_document",
    "affordability_branch_failure", "credit_branch_failure",
    "low_extraction_confidence",
])
def test_no_scenario_ever_approves_or_rejects(runs, key):
    """The prototype must never issue a binding lending decision."""
    package = runs[key]["recommendation_package"]
    assert package.final_approval is False
    text = package.recommendation.lower()
    assert "approved" not in text
    assert "rejected" not in text
    assert "declined" not in text


# ---------------------------------------------------------------------------
# Parallel execution and fan-in
# ---------------------------------------------------------------------------

def _trace(state) -> list[str]:
    return [e.node for e in state["node_trace"]]


@pytest.mark.parametrize("key", ["low_risk", "medium_risk", "high_risk"])
def test_both_branches_execute(runs, key):
    trace = _trace(runs[key])
    assert "affordability_analysis" in trace
    assert "credit_history_analysis" in trace


@pytest.mark.parametrize("key", [
    "low_risk", "medium_risk", "high_risk",
    "affordability_branch_failure", "credit_branch_failure",
    "low_extraction_confidence",
])
def test_merge_runs_exactly_once(runs, key):
    """Guards against the classic fan-in bug of merging twice."""
    assert _trace(runs[key]).count("merge_evidence") == 1


@pytest.mark.parametrize("key", ["low_risk", "medium_risk", "high_risk"])
def test_merge_runs_after_both_branches(runs, key):
    trace = _trace(runs[key])
    merge_at = trace.index("merge_evidence")
    assert trace.index("affordability_analysis") < merge_at
    assert trace.index("credit_history_analysis") < merge_at


@pytest.mark.parametrize("key", ["low_risk", "medium_risk", "high_risk"])
def test_both_branch_statuses_survive_the_concurrent_write(runs, key):
    """If the reducer were missing, one branch's write would clobber the other."""
    status = runs[key]["branch_status"]
    assert set(status) == {"affordability", "credit_history"}
    assert all(v != "pending" for v in status.values())


def test_trace_entries_from_both_branches_are_both_kept(runs):
    """The list-concat reducer on node_trace must not drop a concurrent write."""
    trace = _trace(runs["low_risk"])
    assert trace.count("affordability_analysis") == 1
    assert trace.count("credit_history_analysis") == 1


# ---------------------------------------------------------------------------
# Invalid intake must bypass financial analysis
# ---------------------------------------------------------------------------

def test_invalid_intake_skips_extraction_and_analysis(runs):
    trace = _trace(runs["missing_document"])
    assert trace == ["validate_intake", "request_documents", "package_output"]
    for forbidden in (
        "extract_documents", "affordability_analysis",
        "credit_history_analysis", "merge_evidence", "risk_scorer", "risk_router",
    ):
        assert forbidden not in trace


def test_invalid_intake_leaves_financial_fields_unset(runs):
    final = runs["missing_document"]
    assert final["extracted_income"] is None
    assert final["affordability"] is None
    assert final["credit_history"] is None
    assert final["risk_score"] is None


def test_route_after_intake_fails_closed():
    """A missing or None intake_valid must not be treated as valid."""
    assert route_after_intake({}) == "request_documents"             # type: ignore[arg-type]
    assert route_after_intake({"intake_valid": None}) == "request_documents"  # type: ignore[arg-type]
    assert route_after_intake({"intake_valid": False}) == "request_documents"  # type: ignore[arg-type]
    assert route_after_intake({"intake_valid": True}) == "extract_documents"   # type: ignore[arg-type]


def test_route_after_risk_falls_back_to_human_review():
    assert route_after_risk({}) == "human_review"                     # type: ignore[arg-type]
    assert route_after_risk({"route": "NONSENSE"}) == "human_review"  # type: ignore[arg-type]
    for route, node in ROUTE_TO_NODE.items():
        assert route_after_risk({"route": route}) == node             # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Trace completeness
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("key", [
    "low_risk", "medium_risk", "high_risk", "missing_document",
    "affordability_branch_failure", "credit_branch_failure",
    "low_extraction_confidence",
])
def test_trace_is_complete_and_well_formed(runs, key):
    final = runs[key]
    trace = final["node_trace"]
    assert trace, "no trace recorded"
    assert trace[0].node == "validate_intake"
    assert trace[-1].node == "package_output"
    for entry in trace:
        assert entry.run_id == final["run_id"]
        assert entry.applicant_id == final["applicant_id"]
        assert entry.timestamp
        assert entry.status in {"ok", "failed", "timeout", "skipped"}
    # Every executed node also recorded a timestamp.
    assert {e.node for e in trace} <= set(final["timestamps"])


# ---------------------------------------------------------------------------
# State ownership - no node may write another module's field
# ---------------------------------------------------------------------------

def _node_callables():
    reg = dict(DEFAULT_NODES)
    reg["merge_evidence"] = merge_evidence
    return reg


@pytest.mark.parametrize("node_name", list(NODE_OWNED_KEYS))
def test_node_returns_only_owned_keys(node_name):
    """A node returning a field it does not own is an integration bug."""
    stage_before = {
        "validate_intake": (),
        "extract_documents": ("validate_intake",),
        "affordability_analysis": ("validate_intake", "extract_documents"),
        "credit_history_analysis": ("validate_intake", "extract_documents"),
        "merge_evidence": ("validate_intake", "extract_documents",
                           "affordability_analysis", "credit_history_analysis"),
        "risk_scorer": ("validate_intake", "extract_documents",
                        "affordability_analysis", "credit_history_analysis",
                        "merge_evidence"),
        "risk_router": ("validate_intake", "extract_documents",
                        "affordability_analysis", "credit_history_analysis",
                        "merge_evidence", "risk_scorer"),
    }
    prior = stage_before.get(node_name, (
        "validate_intake", "extract_documents", "affordability_analysis",
        "credit_history_analysis", "merge_evidence", "risk_scorer", "risk_router",
    ))
    state = advance(state_for(), *prior)
    returned = set(_node_callables()[node_name](state))
    allowed = NODE_OWNED_KEYS[node_name] | UNIVERSAL_KEYS
    assert returned <= allowed, (
        f"{node_name} returned unowned key(s): {sorted(returned - allowed)}"
    )


def test_ownership_table_covers_every_graph_node():
    assert set(NODE_OWNED_KEYS) == set(ALL_NODES)


# ---------------------------------------------------------------------------
# Determinism
# ---------------------------------------------------------------------------

VOLATILE = {"run_id", "node_trace", "timestamps", "recommendation_package"}


@pytest.mark.parametrize("key", ["low_risk", "medium_risk", "high_risk"])
def test_repeated_runs_are_identical(app, scenarios, key):
    """Same input, same decisions. Only run_id and timestamps may differ."""
    from f1.graph import run_application
    sc = scenarios[key]
    results = [
        run_application(sc.applicant, sc.documents,
                        failure_injection=sc.failure_injection, app=app)
        for _ in range(3)
    ]
    first = results[0]
    for other in results[1:]:
        for field in ("risk_score", "risk_band", "route", "outcome_node",
                      "extracted_income", "income_confidence", "branch_status",
                      "decision_reasons", "required_actions"):
            assert other[field] == first[field], f"{field} was not deterministic"
        assert other["affordability"] == first["affordability"]
        assert other["credit_history"] == first["credit_history"]
        assert other["evidence_summary"] == first["evidence_summary"]
        assert [e.node for e in other["node_trace"]] == [e.node for e in first["node_trace"]]


def test_run_ids_differ_between_runs(app, scenarios):
    from f1.graph import run_application
    sc = scenarios["low_risk"]
    a = run_application(sc.applicant, sc.documents, app=app)
    b = run_application(sc.applicant, sc.documents, app=app)
    assert a["run_id"] != b["run_id"]


# ---------------------------------------------------------------------------
# Money handling
# ---------------------------------------------------------------------------

def test_no_float_anywhere_in_monetary_state(runs):
    final = runs["low_risk"]
    for field in ("extracted_income", "income_confidence"):
        assert not isinstance(final[field], float)
        assert isinstance(final[field], Decimal)
    aff = final["affordability"]
    for value in (aff.monthly_repayment, aff.dti_ratio, aff.disposable_income):
        assert isinstance(value, Decimal)


def test_float_money_is_rejected_at_the_boundary():
    import pydantic
    with pytest.raises(pydantic.ValidationError):
        make_applicant(declared_monthly_income=85000.50)


def test_missing_income_is_never_replaced_with_zero(app):
    """The single most dangerous silent default in a credit system."""
    from f1.graph import run_application
    applicant = make_applicant(declared_monthly_income=None)
    final = run_application(applicant, make_documents(), app=app)
    assert final["extracted_income"] != Decimal("0")
    assert final["intake_valid"] is False
    assert "declared_monthly_income" in final["missing_fields"]
    assert final["route"] == "REQUEST_DOCUMENTS"


# ---------------------------------------------------------------------------
# Logging privacy
# ---------------------------------------------------------------------------

def test_logs_contain_no_financial_values(app, scenarios, caplog):
    """Structured logs carry control data only - never applicant figures."""
    from f1.graph import run_application
    sc = scenarios["low_risk"]
    with caplog.at_level(logging.INFO, logger="f1"):
        run_application(sc.applicant, sc.documents, app=app)
    blob = " ".join(r.getMessage() + str(getattr(r, "detail", "")) for r in caplog.records)
    for forbidden in ("85000", "8000", "500000", "60392.85", "16607.15",
                      "Synthetic Applicant 001"):
        assert forbidden not in blob, f"{forbidden!r} leaked into the logs"


def test_logs_carry_the_required_fields(app, scenarios, caplog):
    from f1.graph import run_application
    sc = scenarios["low_risk"]
    with caplog.at_level(logging.INFO, logger="f1"):
        final = run_application(sc.applicant, sc.documents, app=app)
    records = [r for r in caplog.records if getattr(r, "node", None)]
    assert records
    for record in records:
        assert record.applicant_id == final["applicant_id"]
        assert record.run_id == final["run_id"]
        assert record.status
        assert getattr(record, "f1_timestamp", None)
