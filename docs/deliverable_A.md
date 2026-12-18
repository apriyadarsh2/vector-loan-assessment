# Deliverable A — Workflow Pattern Selection

**Project:** Vector · F1 — AI-Powered Loan Application Credit Assessment
**Author:** P1 — Graph Architect and Integration Lead
**Policy version at time of writing:** `0.1.0-educational`

> Educational prototype. All thresholds are illustrative assumptions. The system never issues a binding loan approval or rejection.

---

## 1. Selected pattern: **Hybrid**

The workflow combines three patterns, each used where it is actually the right tool:

| Stage | Pattern | Nodes |
|---|---|---|
| Intake | Sequential + conditional | `validate_intake` → `extract_documents` |
| Analysis | Parallel fan-out / fan-in | `affordability_analysis` ∥ `credit_history_analysis` → `merge_evidence` |
| Decision | Router | `risk_scorer` → `risk_router` → one of four outcomes |
| Output | Sequential convergence | four outcomes → `package_output` → END |

**Primary pattern: Router.**

---

## 2. Sequential stage — why it must be sequential

`extract_documents` has a hard data dependency on `validate_intake`: there is no point parsing a bank statement that was never supplied, and no safe way to extract an income figure from an application missing mandatory fields.

The dependency is also a **safety control**, not just an efficiency one. The conditional edge out of `validate_intake` sends an invalid application directly to `request_documents`, so financial analysis is never run on an incomplete file. In the implementation this edge fails closed — `intake_valid` must be exactly `True`; a missing or `None` value routes to `request_documents`.

Verified by `tests/test_graph.py::test_invalid_intake_skips_extraction_and_analysis`, which asserts the trace for the `missing_document` scenario is exactly:

```
validate_intake → request_documents → package_output
```

---

## 3. Parallel stage — why it must be parallel

Affordability and credit history read **disjoint inputs** and write **disjoint outputs**:

| | Affordability (P3) | Credit history (P4) |
|---|---|---|
| Reads | `extracted_income`, `existing_monthly_debt`, `requested_amount`, `tenure_months` | `credit_profile` |
| Writes | `affordability` | `credit_history` |

Neither consumes the other's result, so serialising them would add latency for no analytical benefit. In a production system these are the two slowest steps — one parses statements, the other calls a bureau — so this is where parallelism pays.

Two engineering consequences follow, and both are handled explicitly:

1. **Concurrent writes.** Both branches write `branch_status`, `node_trace` and `timestamps` in the same superstep. Without reducers LangGraph raises `InvalidUpdateError`. `f1.state` attaches a dict-merge reducer to `branch_status` and `timestamps`, and `operator.add` to `node_trace`. Verified by `test_both_branch_statuses_survive_the_concurrent_write`.

2. **Correct fan-in.** Both branches edge into `merge_evidence`, which therefore runs **exactly once**, after both have settled. `defer=True` is set on the node so the join still holds if P3 or P4 later expand a branch into several nodes of unequal length. Verified by `test_merge_runs_exactly_once`.

---

## 4. Router stage — why Router is the primary pattern

The business question this workflow exists to answer is *"what should happen to this application next?"* — and the answer is one of four mutually exclusive actions:

| Risk band / condition | Route | Outcome node |
|---|---|---|
| LOW | `AUTO_RECOMMENDATION` | standard underwriting review |
| MEDIUM | `ADDITIONAL_CHECKS` | supporting checks before underwriting |
| HIGH | `HUMAN_REVIEW` | manual assessment by an underwriter |
| INCOMPLETE | `REQUEST_DOCUMENTS` | return to the applicant for information |

Everything upstream exists to make this one choice defensible. That makes Router the structural centre of the workflow, with sequential and parallel stages serving it.

Three properties make the router the right primary pattern here:

**Deterministic.** The same application always routes the same way. No sampling, no LLM in the decision path. Verified by `test_routing_is_deterministic_across_repeats`, which runs each scenario five times and asserts a single route.

**Explainable.** `risk_router` is a real node that writes `route` *and* a reason to state. The conditional edge is a two-line function that only reads that value. The decision is therefore traced, logged and unit-testable without executing the graph.

**Fails safe.** The router's precedence order is explicit and tested:

```
conflicting_evidence  →  both_branches_unavailable  →  low_extraction_confidence
                      →  single_branch_unavailable  →  risk_band
```

Evidence quality outranks the risk band. A failed branch, a conflict or unreliable extraction can never produce an automated recommendation — that is the single most important safety property of the design, and `test_routing.py` asserts it for every failure mode.

---

## 5. Why single-pattern alternatives are weaker

### Sequential only
Forces affordability and credit history to run one after the other despite having no data dependency. Worse than the latency cost, it creates a false ordering: an engineer reading the graph would reasonably assume the second analysis consumes the first, and a future change could make that true by accident. The parallel edge documents the independence structurally.

### Parallel only
Cannot express the two dependencies the workflow genuinely has — extraction after validation, and scoring after merge. It also has no way to express "stop here and ask for documents". Everything would run on every application, including financial analysis of applications missing mandatory documents, which is exactly the control the sequential stage provides.

### Router only
A router dispatches; it does not model dependency or fan-out. With router alone there is no validation-before-extraction guarantee and no analytical fan-in, so the router would be classifying on evidence whose completeness it could not verify. The merge step is what lets the router distinguish "low risk" from "looks low risk but half the analysis failed" — and those two must route differently.

### Summary

| Requirement | Sequential | Parallel | Router | Hybrid |
|---|---|---|---|---|
| Validation gates extraction | yes | no | no | **yes** |
| Independent analyses run concurrently | no | yes | no | **yes** |
| Evidence completeness checked before scoring | partial | no | no | **yes** |
| Four mutually exclusive outcomes | no | no | yes | **yes** |
| Failed branch cannot be auto-recommended | no | no | partial | **yes** |
| Every path reaches a controlled terminal state | partial | no | partial | **yes** |

---

## 6. Trade-offs accepted

- **Added orchestration complexity.** Reducers and fan-in semantics are the cost of parallelism. Mitigated by keeping the reducer set small (three keys) and covering it with tests that fail loudly if a reducer is removed.
- **Four outcome nodes rather than one parameterised node.** More nodes, but each outcome produces different required actions and the graph diagram becomes self-documenting.
- **Policy in YAML, not in code.** One more file to keep in sync, but it lets P5 re-tune thresholds without a Python change and keeps lending thresholds out of the orchestration layer entirely.
