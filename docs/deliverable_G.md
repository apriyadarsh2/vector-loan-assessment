# Deliverable G — Failure and Exception Paths

**Project:** Vector · F1 — AI-Powered Loan Application Credit Assessment
**Author:** P6 — Outcomes, Packaging and Demo Owner
**Policy version at time of writing:** `0.1.0-educational`

> Educational prototype. Synthetic data only. The system never issues a binding loan approval or rejection; every path ends in a *recommended next step*.

---

## 1. Design principle: failures are state, not exceptions

No node in this workflow raises on a bad input. Each one detects the problem, records it as a field in the shared state with an explicit reason, and lets a downstream node route on it (architecture decision [ADR-005](decisions.md)). Three invariants hold on **every** path, including every failure path:

1. **Evidence quality outranks the risk band.** A failed branch, a conflict or unreliable extraction can never produce an automated recommendation ([ADR-007](decisions.md)).
2. **A partial analysis is never scored as a whole one.** `risk_score` stays `None` and the band is `INCOMPLETE` whenever the evidence is incomplete ([ADR-006](decisions.md)).
3. **Every run reaches `package_output` and `END`.** There is no dangling terminal node, so every scenario — valid, invalid or degraded — produces one explainable package with `final_approval = False`.

P6 owns the last link in that chain: the four outcome nodes and `package_output`. Their job is to turn whatever state arrives — however degraded — into a controlled terminal result that a reviewer can act on.

---

## 2. The failure-path catalogue

Each row is a distinct failure mode: the trigger, the state change it causes, where it is detected, the route it produces, and the test that pins it. All routes are one of the four valid routes; none is a dead end.

| # | Failure trigger | State change | Detected in | Route | Outcome node | Test |
|---|---|---|---|---|---|---|
| 1 | Mandatory field missing (e.g. no declared income) | `intake_valid=False`, `missing_fields=[…]` | `validate_intake` | `REQUEST_DOCUMENTS` | `request_documents` | `test_p6_scenario_reaches_its_preregistered_route[incomplete_missing_income]` |
| 2 | Mandatory document missing | `intake_valid=False`, `missing_documents=[…]` | `validate_intake` | `REQUEST_DOCUMENTS` | `request_documents` | `…[incomplete_missing_documents]` |
| 3 | Extraction fails outright | `extraction_status="failed"`, `extracted_income=None` | `extract_documents` | `REQUEST_DOCUMENTS` | `request_documents` | `test_routing.py::test_failed_extraction_requests_documents` |
| 4 | Extraction confidence below the assumed minimum | `extraction_status="low_confidence"`, score stays `None` | `risk_scorer` → band `INCOMPLETE` | `REQUEST_DOCUMENTS` | `request_documents` | `test_routing.py::test_low_extraction_confidence_requests_documents` |
| 5 | One analysis branch fails or times out | `branch_status[x] in {failed,timeout}`, `failed_branches=(x,)` | `merge_evidence` | `HUMAN_REVIEW` | `human_review` | `…[single_branch_timeout_referral]` |
| 6 | Both analysis branches down | both in `failed_branches`, `analysis_complete=False` | `merge_evidence` + `risk_router` | `REQUEST_DOCUMENTS` | `request_documents` | `…[both_branches_unavailable]` |
| 7 | A branch claims `ok` but returns nothing usable | moved to `missing_branches`, status downgraded to `failed` | `merge_evidence` | `HUMAN_REVIEW` | `human_review` | `test_merge.py::test_branch_claimed_ok_but_produced_nothing_is_downgraded` |
| 8 | The two branches disagree | `conflicts=(…)`, `analysis_complete=False` | `merge_evidence` | `HUMAN_REVIEW` | `human_review` | `test_routing.py::test_conflicting_evidence_goes_to_human_review` |
| 9 | Scorer step fails | `risk_band="INCOMPLETE"`, `risk_score=None` | `risk_scorer` | `REQUEST_DOCUMENTS` | `request_documents` | `test_routing.py::test_injected_scorer_failure_is_not_auto_recommended` |
| 10 | Router step fails | conservative `route="HUMAN_REVIEW"` | `risk_router` | `HUMAN_REVIEW` | `human_review` | `…[router_failure_referral]` |
| 11 | Route missing or unrecognised at the edge | — | `route_after_risk` edge | `HUMAN_REVIEW` | `human_review` | `test_graph.py::test_route_after_risk_falls_back_to_human_review` |
| 12 | **An outcome node itself fails** | status `failed` in trace, node still sets `outcome_node` + a conservative action | the outcome node (P6) | route unchanged, valid | same node | `test_injected_outcome_failure_through_the_graph_still_completes` |
| 13 | **`package_output` itself fails** | a conservative human-review package is still produced | `package_output` (P6) | — | — | `test_injected_package_failure_through_the_graph_still_completes` |

Rows 1–11 are owned by P2–P5 and the merger; P6 verifies the **terminal** behaviour for all of them. Rows 12–13 are new in the P6 layer: even if the very last steps of the graph are made to fail, the run still ends in a valid route and a valid, non-committal package. That closes the last gap — there is no input, and no injected fault, for which the system produces no output or an uncontrolled one.

> **The five required failure-path scenarios** are shipped as `data/synthetic/p6_failure_cases.json` (`incomplete_missing_income`, `incomplete_missing_documents`, `both_branches_unavailable`, `single_branch_timeout_referral`, `router_failure_referral`) and asserted by `tests/test_outcomes.py::test_p6_failure_scenario_ends_in_a_valid_route_and_package`. Each label was fixed **before** any threshold tuning.

---

## 3. How P6's outcome nodes handle a degraded state

| Outcome node | Reached when | What it does with a degraded state |
|---|---|---|
| `auto_recommendation` | LOW band, evidence complete | Only reachable on a clean run, so it rarely sees a degraded state. If its own step is injected to fail, it degrades to a human-referral action rather than a standalone recommendation. Always states a human confirms. |
| `additional_checks` | MEDIUM band | Derives its check-list from the actual signals (marginal affordability, each credit flag), so an analyst receives application-specific actions, not boilerplate. |
| `human_review` | HIGH band **or** any single-branch failure, conflict, or unrecognised route | Builds a one-line underwriter case summary (band, score, branch statuses — never a raw financial figure) and lists the specific remediation each failure needs: re-run the named failed branch, reconcile the conflict. |
| `request_documents` | Invalid intake **or** both-branches-down / low-confidence / scorer-incomplete | Reachable from **two** entry points. The invalid-intake entry has **no** `evidence_summary` at all, so every read is guarded. Lists the exact missing fields and documents, and writes `route="REQUEST_DOCUMENTS"` itself because it can run before the router ever does. |

`package_output` then assembles the package and runs a defence-in-depth guard (`_assert_no_binding_language`) that rejects the words *approved*, *rejected* and *declined* in the recommendation line — so even a future wording edit cannot slip a binding statement through.

---

## 4. Controlled failure injection

Every failure above is tested without monkey-patching, through `state["failure_injection"]` ([ADR-010](decisions.md)). Entries are shaped `"<node>"` or `"<node>:timeout"`, and every node — including the P6 outcome and packaging nodes — honours the hook:

```python
run_application(applicant, documents,
                failure_injection=["credit_history_analysis:timeout"])   # → HUMAN_REVIEW
run_application(applicant, documents,
                failure_injection=["package_output"])                    # → still a valid package
```

The list is empty on every production run.

---

## 5. Measurable outcomes (P6)

| Target | Evidence |
|---|---|
| 100% of packages contain route, decision reasons, assumptions, policy version, node trace and disclaimer | `test_package_contains_every_mandatory_field` |
| A text search of all outputs finds zero approve / reject / decline statements | `test_no_demo_scenario_output_contains_binding_language` |
| At least 5 failure-path tests pass, each ending in a valid route | `test_p6_failure_scenario_ends_in_a_valid_route_and_package` (5 cases) + rows 12–13 |
| All 3 scripted demos run end to end with no manual steps | `test_scripted_demo_cases_run_end_to_end` + `python scripts/scripted_demo.py` |
| Every run produces a package (no unhandled exception) | `test_graph.py::test_every_scenario_produces_a_package` |

---

## 6. Summary

The design has one job at the edges: no matter what goes wrong upstream — a missing document, a failed branch, a conflict, a low-confidence read, or a fault injected into the last node of the graph — the application lands in exactly one of four controlled outcomes, with a reason, a required next action, and an output package that a person can act on. It never silently passes a broken case, and it never issues a decision. That is the whole point of putting the four outcomes and the single packaging node behind the router: they are the controlled terminal state that makes every failure mode safe.
