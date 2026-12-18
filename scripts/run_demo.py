#!/usr/bin/env python3
"""
Run synthetic loan applications through the compiled graph.

OWNER: P1. Used by the team, by CI, and by the Colab notebook.

Usage::

    python scripts/run_demo.py                     # all seven scenarios
    python scripts/run_demo.py --scenario low_risk # one scenario, full detail
    python scripts/run_demo.py --json              # machine-readable output

SYNTHETIC DATA ONLY. The outputs are not lending decisions.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from f1.fixtures import load_scenarios  # noqa: E402
from f1.graph import compile_graph, run_application  # noqa: E402
from f1.logging_config import configure_logging  # noqa: E402

BANNER = (
    "Vector F1 - synthetic loan assessment (educational prototype).\n"
    "No real applicant, bank or credit bureau data. No binding decision."
)


def summarise(key: str, final) -> dict:
    package = final["recommendation_package"]
    return {
        "scenario": key,
        "application_id": package.application_id,
        "risk_band": package.risk_band,
        "risk_score": package.risk_score,
        "route": package.route,
        "outcome_node": final["outcome_node"],
        "recommendation": package.recommendation,
        "evidence_complete": package.evidence_complete,
        "final_approval": package.final_approval,
        "reasons": list(package.reasons),
        "required_actions": list(package.required_actions),
        "trace": [e.node for e in final["node_trace"]],
        "policy_version": package.policy_version,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", help="run one scenario by key")
    parser.add_argument("--json", action="store_true", help="emit JSON only")
    parser.add_argument("--quiet", action="store_true", help="suppress node logs")
    args = parser.parse_args()

    if args.quiet or args.json:
        import logging
        configure_logging()
        logging.getLogger("f1").setLevel(logging.WARNING)

    scenarios = load_scenarios()
    if args.scenario:
        if args.scenario not in scenarios:
            print(f"unknown scenario {args.scenario!r}; "
                  f"available: {sorted(scenarios)}", file=sys.stderr)
            return 2
        selected = {args.scenario: scenarios[args.scenario]}
    else:
        selected = scenarios

    app = compile_graph()
    results = []
    for key, sc in selected.items():
        final = run_application(
            sc.applicant, sc.documents,
            failure_injection=sc.failure_injection, app=app,
        )
        results.append(summarise(key, final))

    if args.json:
        print(json.dumps(results, indent=2))
        return 0

    print(BANNER)
    print()
    print(f"{'scenario':<30} {'band':<11} {'score':<6} {'route':<20} outcome")
    print("-" * 95)
    for row in results:
        print(f"{row['scenario']:<30} {str(row['risk_band']):<11} "
              f"{str(row['risk_score']):<6} {str(row['route']):<20} {row['outcome_node']}")

    if len(results) == 1:
        row = results[0]
        print("\n" + "=" * 95)
        print(f"Recommendation : {row['recommendation']}")
        print(f"Final approval : {row['final_approval']}  (always False by design)")
        print(f"Policy version : {row['policy_version']}")
        print(f"Trace          : {' -> '.join(row['trace'])}")
        print("\nReasons:")
        for reason in row["reasons"]:
            print(f"  - {reason}")
        print("\nRequired actions:")
        for action in row["required_actions"]:
            print(f"  - {action}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
