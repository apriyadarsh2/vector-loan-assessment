"""
Vector F1 - Node plumbing shared by every node.
===============================================

OWNER: P1.

P2-P6 should import ``audit``, ``injected_failure`` and ``FailureMode`` from
here so that every node records its trace entry the same way. This is the
only part of the node contract that is not module-specific.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from f1.logging_config import log_node, utc_now_iso
from f1.state import LoanState, NodeTraceEntry

#: How a node was made to fail. ``None`` means "run normally".
FailureMode = Optional[Literal["failed", "timeout"]]


def injected_failure(state: LoanState, node: str) -> FailureMode:
    """Return the failure mode requested for ``node``, if any.

    The caller seeds ``state["failure_injection"]`` with entries shaped as
    ``"<node>"`` (generic failure) or ``"<node>:timeout"``. This exists so the
    failure paths are exercised by tests without monkey-patching, and it is
    empty on every production run.
    """
    for entry in state.get("failure_injection") or []:
        name, _, mode = str(entry).partition(":")
        if name == node:
            return "timeout" if mode == "timeout" else "failed"
    return None


def audit(
    state: LoanState,
    node: str,
    status: str,
    detail: Optional[str] = None,
) -> dict[str, Any]:
    """Build the universal part of a node's return value.

    Every node must merge this into whatever it returns::

        return {**audit(state, "my_node", "ok"), "my_field": value}

    Returns the two audit keys only: ``node_trace`` (list-concat reducer) and
    ``timestamps`` (dict-merge reducer). Both reducers are parallel-safe.
    """
    ts = utc_now_iso()
    run_id = state.get("run_id", "unknown")
    applicant_id = state.get("applicant_id", "unknown")

    log_node(node, status, run_id, applicant_id, timestamp=ts, detail=detail)

    entry = NodeTraceEntry(
        node=node,
        status=status,  # type: ignore[arg-type]
        run_id=run_id,
        applicant_id=applicant_id,
        timestamp=ts,
        detail=detail,
    )
    return {"node_trace": [entry], "timestamps": {node: ts}}


def trace_nodes(state: LoanState) -> list[str]:
    """Convenience: the ordered list of node names that executed."""
    return [e.node for e in state.get("node_trace", [])]


__all__ = ["FailureMode", "audit", "injected_failure", "trace_nodes"]
