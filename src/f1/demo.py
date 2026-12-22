"""
Vector F1 - Demo core. (P6)
===========================

OWNER: P6 (Outcomes, Packaging and Demo).

Streamlit-free logic shared by the Streamlit app (``app/streamlit_demo.py``)
and the scripted CLI demo (``scripts/scripted_demo.py``). Keeping the runtime
here, importable as ``f1.demo``, means:

* the demo logic is unit-testable without a browser or Streamlit installed
  (``tests/test_outcomes.py`` exercises it headlessly);
* the Streamlit UI is a thin presentation layer with no business logic, so it
  cannot drift from what the CLI shows;
* a reviewer can trace every decision in the demo back to the node trace, which
  is exactly what this module projects out of the final state.

SYNTHETIC DATA ONLY. Nothing here is a lending decision.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from f1.fixtures import Scenario, load_scenarios
from f1.graph import compile_graph, run_application
from f1.state import LoanState

_ROOT = Path(__file__).resolve().parents[2]

#: The analytical fixture set (P1 + branch owners) and P6's failure/incomplete
#: cases, loaded together so the demo offers every synthetic applicant.
SCENARIO_FILES: tuple[Path, ...] = (
    _ROOT / "data" / "synthetic" / "applications.json",
    _ROOT / "data" / "synthetic" / "p6_failure_cases.json",
)

#: The three scripted demo cases, in presentation order. Each is one of the
#: synthetic scenarios above. Required by the brief: low risk, incomplete with
#: a failed branch, and high risk referred to human review.
SCRIPTED_DEMOS: tuple[tuple[str, str], ...] = (
    ("low_risk", "Low risk -> automated recommendation"),
    ("both_branches_unavailable", "Incomplete with a failed branch -> request documents"),
    ("high_risk", "High risk -> human review"),
)


def load_demo_scenarios() -> dict[str, Scenario]:
    """Return ``{key: Scenario}`` across every demo fixture file.

    Keys are unique across the files; if a future edit introduces a clash it
    is reported rather than silently overwritten.
    """
    merged: dict[str, Scenario] = {}
    for path in SCENARIO_FILES:
        if not path.is_file():
            continue
        for key, scenario in load_scenarios(path).items():
            if key in merged:
                raise ValueError(
                    f"duplicate scenario key {key!r} across demo fixture files"
                )
            merged[key] = scenario
    if not merged:
        raise FileNotFoundError("no demo scenario files were found")
    return merged


def run_scenario(scenario: Scenario, app: Any = None) -> LoanState:
    """Execute one synthetic scenario through the compiled graph."""
    return run_application(
        scenario.applicant,
        scenario.documents,
        failure_injection=scenario.failure_injection,
        app=app or compile_graph(),
    )


def _trace_rows(final: LoanState) -> list[dict[str, Any]]:
    """Project the node trace into display rows - no applicant financials."""
    return [
        {
            "step": i + 1,
            "node": entry.node,
            "status": entry.status,
            "timestamp": entry.timestamp,
            "detail": entry.detail or "",
        }
        for i, entry in enumerate(final.get("node_trace", []) or ())
    ]


def presentation(final: LoanState, scenario: Optional[Scenario] = None) -> dict[str, Any]:
    """Build the presentation view of one completed run.

    Everything the demo shows comes from here: the route and why, the required
    actions, the merged evidence, the illustrative assumptions, the full node
    trace, the policy version and the disclaimer. The expected label is carried
    through only so the demo can show that the system reached the pre-registered
    route; it is never an input to the decision.
    """
    package = final.get("recommendation_package")
    if package is None:  # defensive: every path should produce one
        raise RuntimeError("run produced no recommendation package")

    actual_route = final.get("route")
    expected_route = scenario.expected_route if scenario else None
    return {
        "scenario_key": scenario.key if scenario else None,
        "description": scenario.description if scenario else None,
        "expected_route": expected_route,
        "expected_band": scenario.expected_band if scenario else None,
        "route_matches_expectation": (
            expected_route is None or actual_route == expected_route
        ),
        "application_id": package.application_id,
        "run_id": package.run_id,
        "route": actual_route,
        "risk_band": package.risk_band,
        "risk_score": package.risk_score,
        "recommendation": package.recommendation,
        "final_approval": package.final_approval,
        "evidence_complete": package.evidence_complete,
        "reasons": list(package.reasons),
        "required_actions": list(package.required_actions),
        "assumptions": list(package.assumptions),
        "evidence": package.evidence,
        "trace": _trace_rows(final),
        "policy_version": package.policy_version,
        "disclaimer": package.disclaimer,
    }


def run_and_present(key: str, app: Any = None) -> dict[str, Any]:
    """Convenience: look a scenario up, run it, and present it."""
    scenarios = load_demo_scenarios()
    if key not in scenarios:
        raise KeyError(f"unknown scenario {key!r}; available: {sorted(scenarios)}")
    scenario = scenarios[key]
    final = run_scenario(scenario, app=app)
    return presentation(final, scenario)


BANNER = (
    "Vector F1 - synthetic loan assessment (educational prototype).\n"
    "No real applicant, bank or credit bureau data. No binding decision is issued."
)


__all__ = [
    "BANNER", "SCENARIO_FILES", "SCRIPTED_DEMOS", "load_demo_scenarios",
    "presentation", "run_and_present", "run_scenario",
]
