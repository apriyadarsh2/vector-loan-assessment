#!/usr/bin/env python3
"""
Vector F1 - P6 scripted demo (CLI).
===================================

OWNER: P6.

Runs the three scripted demo cases end to end and prints, for each, the
node-by-node trace and the full recommendation package. This is both the
scripted-demo deliverable and the CLI fallback for the Streamlit app, so a
reviewer can see every outcome path without a browser.

Usage::

    python scripts/scripted_demo.py                 # the three scripted cases
    python scripts/scripted_demo.py --all           # every synthetic scenario
    python scripts/scripted_demo.py --scenario high_risk
    python scripts/scripted_demo.py --json          # machine-readable

SYNTHETIC DATA ONLY. The outputs are not lending decisions.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from f1.demo import (  # noqa: E402
    BANNER,
    SCRIPTED_DEMOS,
    load_demo_scenarios,
    presentation,
    run_scenario,
)
from f1.graph import compile_graph  # noqa: E402
from f1.logging_config import configure_logging  # noqa: E402

_RULE = "=" * 78


def _print_case(title: str, view: dict) -> None:
    print("\n" + _RULE)
    print(title)
    print(_RULE)
    tick = "matches expected route" if view["route_matches_expectation"] else "ROUTE MISMATCH"
    print(f"Applicant      : {view['application_id']}")
    print(f"Route          : {view['route']}  ({tick})")
    print(f"Risk band      : {view['risk_band']}    score: {view['risk_score']}")
    print(f"Recommendation : {view['recommendation']}")
    print(f"Final approval : {view['final_approval']}  (always False by design)")
    print(f"Policy version : {view['policy_version']}")

    print("\nNode trace (each decision is here):")
    for row in view["trace"]:
        detail = f"  {row['detail']}" if row["detail"] else ""
        print(f"  {row['step']:>2}. {row['node']:<24} {row['status']:<8}{detail}")

    print("\nWhy (decision reasons):")
    for reason in view["reasons"]:
        print(f"  - {reason}")

    print("\nRequired next actions:")
    for action in view["required_actions"]:
        print(f"  - {action}")

    if view["evidence"]:
        print("\nEvidence summary:")
        print(f"  analysis_complete : {view['evidence'].get('analysis_complete')}")
        for branch in ("failed_branches", "missing_branches", "conflicts"):
            vals = view["evidence"].get(branch) or ()
            if vals:
                print(f"  {branch:<18}: {list(vals)}")

    print("\nIllustrative assumptions (educational, not lending policy):")
    for line in view["assumptions"]:
        print(f"  - {line}")

    print(f"\nDisclaimer: {view['disclaimer']}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--all", action="store_true",
                       help="run every synthetic scenario, not just the scripted three")
    group.add_argument("--scenario", help="run one scenario by key")
    parser.add_argument("--json", action="store_true", help="emit JSON only")
    args = parser.parse_args()

    configure_logging()
    import logging
    logging.getLogger("f1").setLevel(logging.WARNING)

    scenarios = load_demo_scenarios()
    app = compile_graph()

    if args.scenario:
        if args.scenario not in scenarios:
            print(f"unknown scenario {args.scenario!r}; available: "
                  f"{sorted(scenarios)}", file=sys.stderr)
            return 2
        plan = [(args.scenario, scenarios[args.scenario].description)]
    elif args.all:
        plan = [(k, sc.description) for k, sc in scenarios.items()]
    else:
        plan = list(SCRIPTED_DEMOS)

    views = []
    for key, title in plan:
        scenario = scenarios[key]
        final = run_scenario(scenario, app=app)
        views.append((title, presentation(final, scenario)))

    if args.json:
        print(json.dumps([v for _, v in views], indent=2, default=str))
        return 0

    print(BANNER)
    for title, view in views:
        _print_case(title, view)

    mismatches = [v["scenario_key"] for _, v in views
                  if not v["route_matches_expectation"]]
    print("\n" + _RULE)
    if mismatches:
        print(f"ROUTE MISMATCH in: {mismatches}")
        return 1
    print(f"All {len(views)} scripted case(s) reached their pre-registered route.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
