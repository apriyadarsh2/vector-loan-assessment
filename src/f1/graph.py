"""
Vector F1 - LangGraph orchestration.
====================================

OWNER: P1. This is the integration surface for the whole team.

Topology
--------
::

    START
      |
      v
    validate_intake
      |-- invalid ------------------------------+
      v                                         |
    extract_documents                           |
      |                                         |
      +--> affordability_analysis --+           |
      |                             |           |
      +--> credit_history_analysis -+           |
                                    v           |
                            merge_evidence      |
                                    |           |
                              risk_scorer       |
                                    |           |
                              risk_router       |
             +----------+-----------+--------+  |
             v          v           v        v  v
          auto_    additional_   human_   request_
       recommendation  checks    review   documents
             |          |           |        |
             +----------+-----------+--------+
                             |
                        package_output
                             |
                            END

Design decisions worth knowing before you change this file
----------------------------------------------------------
1. **The router decides, the edge does not.** ``risk_router`` is a real node
   that writes ``state["route"]`` and a reason. The conditional edge is a
   two-line function that only reads that value. The decision is therefore
   traced, logged and unit-testable without running the graph.

2. **Fan-in is structural.** Both branch nodes have a plain edge into
   ``merge_evidence``; LangGraph runs it once, after both have settled.
   ``defer=True`` is set so the behaviour still holds when P3 or P4 later
   expand a branch into several nodes of unequal length.

3. **Concurrent writes are reduced, not overwritten.** The parallel branches
   both write ``branch_status``, ``node_trace`` and ``timestamps``. Those keys
   carry reducers in ``f1.state``, which is what keeps LangGraph from raising
   ``InvalidUpdateError``. Every other key is written by exactly one node.

4. **Invalid intake never reaches financial analysis.** The conditional edge
   out of ``validate_intake`` sends an invalid application straight to
   ``request_documents``, bypassing extraction and both branches entirely.

5. **Every path ends at ``package_output`` then ``END``.** There is no
   dangling terminal node, so every scenario produces an output package.
"""

from __future__ import annotations

from typing import Any, Callable, Mapping, Optional

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from f1.logging_config import configure_logging
from f1.nodes.merge_evidence import merge_evidence

# P6 outcome and packaging nodes - the real implementations replace the stubs.
from f1.nodes.outcomes import (
    additional_checks,
    auto_recommendation,
    human_review,
    package_output,
    request_documents,
)
from f1.nodes.stubs import (
    affordability_analysis,
    credit_history_analysis,
    extract_documents,
    risk_router,
    risk_scorer,
    validate_intake,
)
from f1.policy import load_policy
from f1.state import Applicant, DocumentRef, LoanState, initial_state

NodeFn = Callable[[LoanState], dict[str, Any]]

# ---------------------------------------------------------------------------
# Node registry - THE integration seam
# ---------------------------------------------------------------------------
# To integrate a real module, pass an override instead of editing this file:
#
#     from f1.graph import compile_graph
#     from f1.nodes.affordability import affordability_analysis as real_impl
#     app = compile_graph({"affordability_analysis": real_impl})
#
# Once a module is merged, swap its entry in DEFAULT_NODES in a single-line
# pull request. The graph topology never changes.
# ---------------------------------------------------------------------------

DEFAULT_NODES: dict[str, NodeFn] = {
    "validate_intake": validate_intake,              # P2
    "extract_documents": extract_documents,          # P2
    "affordability_analysis": affordability_analysis,  # P3
    "credit_history_analysis": credit_history_analysis,  # P4
    "merge_evidence": merge_evidence,                # P1 - not replaced
    "risk_scorer": risk_scorer,                      # P5
    "risk_router": risk_router,                      # P5
    "auto_recommendation": auto_recommendation,      # P6 - f1.nodes.outcomes
    "additional_checks": additional_checks,          # P6 - f1.nodes.outcomes
    "human_review": human_review,                    # P6 - f1.nodes.outcomes
    "request_documents": request_documents,          # P6 - f1.nodes.outcomes
    "package_output": package_output,                # P6 - f1.nodes.outcomes
}

#: The four terminal outcome nodes. Each is reached by exactly one route.
OUTCOME_NODES: tuple[str, ...] = (
    "auto_recommendation",
    "additional_checks",
    "human_review",
    "request_documents",
)

#: route value -> outcome node name.
ROUTE_TO_NODE: dict[str, str] = {
    "AUTO_RECOMMENDATION": "auto_recommendation",
    "ADDITIONAL_CHECKS": "additional_checks",
    "HUMAN_REVIEW": "human_review",
    "REQUEST_DOCUMENTS": "request_documents",
}


# ---------------------------------------------------------------------------
# Conditional edge functions
#
# These read state and return a node name. They contain no policy: the policy
# decision was already made and recorded by the preceding node.
# ---------------------------------------------------------------------------

def route_after_intake(state: LoanState) -> str:
    """Valid intake proceeds to extraction; anything else requests documents.

    ``intake_valid is True`` is required explicitly, so a missing or ``None``
    value fails closed rather than slipping through to financial analysis.
    """
    return "extract_documents" if state.get("intake_valid") is True else "request_documents"


def route_after_risk(state: LoanState) -> str:
    """Dispatch on the route that ``risk_router`` already wrote to state.

    Falls back to ``human_review`` if the route is missing or unrecognised:
    an unexpected state is referred to a person, never auto-recommended.
    """
    return ROUTE_TO_NODE.get(state.get("route") or "", "human_review")


# ---------------------------------------------------------------------------
# Graph construction
# ---------------------------------------------------------------------------

def build_graph(overrides: Optional[Mapping[str, NodeFn]] = None) -> StateGraph:
    """Assemble the uncompiled ``StateGraph``.

    Parameters
    ----------
    overrides:
        ``{node_name: callable}`` replacing a default implementation. Unknown
        node names raise ``KeyError`` so a typo during integration fails loudly
        instead of silently leaving the stub in place.
    """
    nodes = dict(DEFAULT_NODES)
    for name, fn in (overrides or {}).items():
        if name not in nodes:
            raise KeyError(
                f"unknown node {name!r}; valid nodes are {sorted(nodes)}"
            )
        nodes[name] = fn

    builder: StateGraph = StateGraph(LoanState)

    for name, fn in nodes.items():
        if name == "merge_evidence":
            # defer=True makes the fan-in hold until every pending branch task
            # has finished, which keeps the join correct if P3 or P4 later
            # split their branch into several nodes.
            builder.add_node(name, fn, defer=True)
        else:
            builder.add_node(name, fn)

    # --- Sequential stage ---------------------------------------------------
    builder.add_edge(START, "validate_intake")
    builder.add_conditional_edges(
        "validate_intake",
        route_after_intake,
        {
            "extract_documents": "extract_documents",
            "request_documents": "request_documents",
        },
    )

    # --- Parallel stage: fan out, then fan in -------------------------------
    builder.add_edge("extract_documents", "affordability_analysis")
    builder.add_edge("extract_documents", "credit_history_analysis")
    builder.add_edge("affordability_analysis", "merge_evidence")
    builder.add_edge("credit_history_analysis", "merge_evidence")

    # --- Scoring and routing stage ------------------------------------------
    builder.add_edge("merge_evidence", "risk_scorer")
    builder.add_edge("risk_scorer", "risk_router")
    builder.add_conditional_edges(
        "risk_router",
        route_after_risk,
        {name: name for name in OUTCOME_NODES},
    )

    # --- Convergence ---------------------------------------------------------
    for outcome in OUTCOME_NODES:
        builder.add_edge(outcome, "package_output")
    builder.add_edge("package_output", END)

    return builder


def compile_graph(
    overrides: Optional[Mapping[str, NodeFn]] = None,
    **compile_kwargs: Any,
) -> CompiledStateGraph:
    """Build and compile the graph. This is what callers should use."""
    configure_logging()
    return build_graph(overrides).compile(name="vector_f1", **compile_kwargs)


# ---------------------------------------------------------------------------
# Convenience runner
# ---------------------------------------------------------------------------

def run_application(
    applicant: Applicant,
    documents: Optional[list[DocumentRef]] = None,
    *,
    run_id: Optional[str] = None,
    failure_injection: Optional[list[str]] = None,
    overrides: Optional[Mapping[str, NodeFn]] = None,
    app: Optional[CompiledStateGraph] = None,
) -> LoanState:
    """Execute one synthetic application end to end and return final state.

    This is the single entry point used by the tests, the CLI demo and the
    Colab notebook, so they can never drift from each other.
    """
    policy = load_policy()
    compiled = app or compile_graph(overrides)
    state = initial_state(
        applicant,
        documents,
        run_id=run_id,
        policy_version=policy.version,
        failure_injection=failure_injection,
    )
    # recursion_limit is generous: the longest path is 7 supersteps.
    return compiled.invoke(state, config={"recursion_limit": 50})


# ---------------------------------------------------------------------------
# Diagram export
# ---------------------------------------------------------------------------

def export_mermaid(app: Optional[CompiledStateGraph] = None) -> str:
    """Return the Mermaid source generated FROM the compiled graph.

    The diagram in ``docs/`` is produced by this function, never hand-drawn,
    so it cannot drift from the implementation.
    """
    compiled = app or compile_graph()
    return compiled.get_graph().draw_mermaid()


__all__ = [
    "DEFAULT_NODES", "NodeFn", "OUTCOME_NODES", "ROUTE_TO_NODE", "build_graph",
    "compile_graph", "export_mermaid", "route_after_intake", "route_after_risk",
    "run_application",
]
