#!/usr/bin/env python3
"""
Vector F1 - Streamlit demo. (P6)
================================

OWNER: P6 (Outcomes, Packaging and Demo).

A thin presentation layer over ``f1.demo``. It contains no business logic: it
selects a synthetic applicant, runs it through the compiled graph, and renders
the presentation view (route, reasons, required actions, evidence, assumptions
and the full node trace). Everything shown is traceable back to ``node_trace``.

Run it::

    pip install -r requirements.txt     # includes streamlit
    streamlit run app/streamlit_demo.py

If Streamlit is not installed, use the CLI fallback instead::

    python scripts/scripted_demo.py

SYNTHETIC DATA ONLY. Nothing here is a lending decision.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

try:
    import streamlit as st
except ModuleNotFoundError:  # pragma: no cover - exercised only without streamlit
    sys.stderr.write(
        "Streamlit is not installed. Install it with `pip install -r "
        "requirements.txt`, or use the CLI fallback: "
        "`python scripts/scripted_demo.py`.\n"
    )
    raise SystemExit(1)

from f1.demo import SCRIPTED_DEMOS, load_demo_scenarios, presentation, run_scenario
from f1.graph import compile_graph
from f1.logging_config import configure_logging

# One banner colour per route, so the outcome is readable at a glance.
_ROUTE_STYLE = {
    "AUTO_RECOMMENDATION": ("#1b5e20", "Automated recommendation (lowest band)"),
    "ADDITIONAL_CHECKS": ("#8d6e00", "Additional checks required (middle band)"),
    "HUMAN_REVIEW": ("#8e2b00", "Referred to a human underwriter"),
    "REQUEST_DOCUMENTS": ("#37474f", "Outstanding information required"),
}


@st.cache_resource
def _app():
    configure_logging()
    import logging
    logging.getLogger("f1").setLevel(logging.WARNING)
    return compile_graph()


@st.cache_resource
def _scenarios():
    # cache_resource (not cache_data) because the scenarios hold Pydantic
    # objects and are read-only - no per-call serialisation needed.
    return load_demo_scenarios()


def main() -> None:
    st.set_page_config(page_title="Vector F1 - Loan Assessment Demo", page_icon="🧭",
                       layout="wide")

    st.title("Vector F1 - Loan Application Credit Assessment")
    st.warning(
        "**Educational prototype - synthetic data only.** No real applicant, "
        "bank or credit bureau data. All thresholds are illustrative "
        "assumptions. The system **never** issues a binding approval or "
        "rejection; it recommends a next step and a human confirms every decision.",
        icon="⚠️",
    )

    scenarios = _scenarios()
    app = _app()

    with st.sidebar:
        st.header("Choose an applicant")
        scripted = {key: title for key, title in SCRIPTED_DEMOS}
        st.caption("Scripted demo cases")
        for key, title in SCRIPTED_DEMOS:
            st.markdown(f"- `{key}` - {title}")
        keys = list(scenarios)
        selected = st.selectbox(
            "Synthetic applicant",
            keys,
            index=keys.index("low_risk") if "low_risk" in keys else 0,
            format_func=lambda k: (
                f"{'[scripted] ' if k in scripted else ''}{k} ({scenarios[k].applicant.applicant_id})"
            ),
        )
        st.caption(scenarios[selected].description)

    scenario = scenarios[selected]
    final = run_scenario(scenario, app=app)
    view = presentation(final, scenario)

    # --- Headline route ----------------------------------------------------
    colour, label = _ROUTE_STYLE.get(view["route"], ("#37474f", "Outcome"))
    st.markdown(
        f"<div style='background:{colour};color:white;padding:14px 18px;"
        f"border-radius:10px;font-size:1.1rem'>"
        f"<b>Route:</b> {view['route']} &nbsp;&middot;&nbsp; {label}</div>",
        unsafe_allow_html=True,
    )

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Risk band", str(view["risk_band"]))
    c2.metric("Risk score", "-" if view["risk_score"] is None else str(view["risk_score"]))
    c3.metric("Evidence complete", "yes" if view["evidence_complete"] else "no")
    c4.metric("Final approval", str(view["final_approval"]))

    if view["expected_route"]:
        if view["route_matches_expectation"]:
            st.success(f"Reached the pre-registered route for this case "
                       f"({view['expected_route']}). Label was fixed before any tuning.")
        else:
            st.error(f"Route mismatch: expected {view['expected_route']}, "
                     f"got {view['route']}.")

    st.subheader("Recommendation")
    st.info(view["recommendation"])

    left, right = st.columns(2)
    with left:
        st.subheader("Why (decision reasons)")
        for reason in view["reasons"]:
            st.markdown(f"- {reason}")
    with right:
        st.subheader("Required next actions")
        for action in view["required_actions"]:
            st.markdown(f"- {action}")

    st.subheader("Node-by-node trace")
    st.caption("Every decision above can be traced to a node here.")
    st.dataframe(view["trace"], use_container_width=True, hide_index=True)

    if view["evidence"]:
        with st.expander("Merged evidence summary"):
            st.json(view["evidence"])

    with st.expander("Illustrative assumptions (educational, not lending policy)"):
        for line in view["assumptions"]:
            st.markdown(f"- {line}")

    with st.expander("Full recommendation package (JSON)"):
        st.json({
            "application_id": view["application_id"],
            "run_id": view["run_id"],
            "policy_version": view["policy_version"],
            "route": view["route"],
            "risk_band": view["risk_band"],
            "risk_score": view["risk_score"],
            "recommendation": view["recommendation"],
            "final_approval": view["final_approval"],
            "reasons": view["reasons"],
            "required_actions": view["required_actions"],
            "trace": [row["node"] for row in view["trace"]],
            "disclaimer": view["disclaimer"],
        })

    st.caption(view["disclaimer"])


# `streamlit run app/streamlit_demo.py` executes this module as __main__, so
# this is the single entry point. Importing the module (for example in a test)
# has no side effect.
if __name__ == "__main__":
    main()
