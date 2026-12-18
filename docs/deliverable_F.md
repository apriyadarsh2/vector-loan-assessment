# Deliverable F — LangGraph StateGraph Architecture

**Project:** Vector · F1 — AI-Powered Loan Application Credit Assessment
**Author:** P1 — Graph Architect and Integration Lead
**LangGraph:** 1.3.4 · **Pydantic:** 2.13.5 · **Python:** 3.11+

> Educational prototype. Synthetic data only. No binding loan approval or rejection is produced.

---

## 1. StateGraph diagram

Generated directly from the compiled graph by `python scripts/export_diagram.py`. CI fails if this is stale, so it cannot drift from the implementation.

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	validate_intake(validate_intake)
	extract_documents(extract_documents)
	affordability_analysis(affordability_analysis)
	credit_history_analysis(credit_history_analysis)
	merge_evidence(merge_evidence<hr/><small><em>defer = True</em></small>)
	risk_scorer(risk_scorer)
	risk_router(risk_router)
	auto_recommendation(auto_recommendation)
	additional_checks(additional_checks)
	human_review(human_review)
	request_documents(request_documents)
	package_output(package_output)
	__end__([<p>__end__</p>]):::last
	__start__ --> validate_intake;
	additional_checks --> package_output;
	affordability_analysis --> merge_evidence;
	auto_recommendation --> package_output;
	credit_history_analysis --> merge_evidence;
	extract_documents --> affordability_analysis;
	extract_documents --> credit_history_analysis;
	human_review --> package_output;
	merge_evidence --> risk_scorer;
	request_documents --> package_output;
	risk_router -.-> additional_checks;
	risk_router -.-> auto_recommendation;
	risk_router -.-> human_review;
	risk_router -.-> request_documents;
	risk_scorer --> risk_router;
	validate_intake -.-> extract_documents;
	validate_intake -.-> request_documents;
	package_output --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

Solid arrows are unconditional edges; dotted arrows are conditional. `merge_evidence` carries `defer = True`.

---

## 2. Node responsibilities

| Node | Owner | Responsibility | Reads | Writes |
|---|---|---|---|---|
| `validate_intake` | P2 | Check mandatory fields and mandatory documents | `applicant`, `documents` | `intake_valid`, `missing_fields`, `missing_documents`, `intake_errors` |
| `extract_documents` | P2 | Normalise financials from supporting documents, score extraction confidence | `applicant`, `documents` | `extracted_income`, `income_confidence`, `bank_summary`, `extraction_status` |
| `affordability_analysis` | P3 | Instalment, debt-to-income, disposable income | `applicant`, `extracted_income` | `affordability`, `branch_status['affordability']` |
| `credit_history_analysis` | P4 | Credit flags and a 0–100 behaviour score | `applicant.credit_profile` | `credit_history`, `branch_status['credit_history']` |
| `merge_evidence` | **P1** | Fan-in; combine both branches, detect failure, absence and conflict | `affordability`, `credit_history`, `branch_status` | `evidence_summary`, `branch_status` (downgrade only) |
| `risk_scorer` | P5 | Composite 0–100 risk score and band | `evidence_summary`, both branch results, `income_confidence` | `risk_score`, `risk_band`, `decision_reasons`, `policy_version` |
| `risk_router` | P5 | Select exactly one route and record why | `evidence_summary`, `risk_band`, `income_confidence` | `route`, `decision_reasons` |
| `auto_recommendation` | P6 | LOW outcome | `evidence_summary` | `outcome_node`, `decision_reasons`, `required_actions` |
| `additional_checks` | P6 | MEDIUM outcome | `affordability` | `outcome_node`, `decision_reasons`, `required_actions` |
| `human_review` | P6 | HIGH and failure outcome | `evidence_summary` | `outcome_node`, `decision_reasons`, `required_actions` |
| `request_documents` | P6 | INCOMPLETE outcome; reachable from intake **and** from the router | `missing_fields`, `missing_documents`, `extraction_status`, `evidence_summary` | `outcome_node`, `route`, `decision_reasons`, `required_actions` |
| `package_output` | P6 | Assemble the explainable package. Single exit | everything | `recommendation_package` |

`request_documents` is the only non-P5 node that writes `route`, because it can be reached from `validate_intake` before the router has ever run. This is declared in `state.NODE_OWNED_KEYS` and enforced by test.

---

## 3. State schema

Defined in `src/f1/state.py`. Two layers: a `TypedDict` (`LoanState`) that LangGraph merges partial updates into, and Pydantic v2 models for the domain objects travelling inside it.

### Field groups

| Group | Fields | Owner |
|---|---|---|
| Raw input | `applicant`, `documents`, `applicant_id`, `failure_injection` | caller |
| Validation | `intake_valid`, `missing_fields`, `missing_documents`, `intake_errors` | P2 |
| Extraction | `extracted_income`, `income_confidence`, `bank_summary`, `extraction_status` | P2 |
| Affordability | `affordability` | P3 |
| Credit history | `credit_history` | P4 |
| Branch health | `branch_status` | P3 + P4 |
| Merged evidence | `evidence_summary` | P1 |
| Risk decision | `risk_score`, `risk_band`, `route`, `decision_reasons` | P5 |
| Final output | `outcome_node`, `required_actions`, `recommendation_package` | P6 |
| Audit | `policy_version`, `run_id`, `node_trace`, `timestamps` | P1 / all |

### Reducers

A reducer is attached only where two or more nodes can write the same key in the **same superstep** — which in this graph is exactly the parallel branch pair.

| Key | Reducer | Why |
|---|---|---|
| `node_trace` | `operator.add` | both branches append a trace entry concurrently |
| `timestamps` | `merge_timestamps` (dict merge) | both branches stamp concurrently |
| `branch_status` | `merge_branch_status` (dict merge) | each branch writes its own sub-key |
| `decision_reasons` | `operator.add` | accumulated across scorer, router and outcome nodes |
| `required_actions` | `operator.add` | accumulated across outcome nodes |

Every other key is written by exactly one node, so no reducer is needed and none is attached. Removing any of the three parallel-path reducers reproduces `InvalidUpdateError`; the tests that cover this are `test_both_branch_statuses_survive_the_concurrent_write` and `test_trace_entries_from_both_branches_are_both_kept`.

### Money and missing data

- Every monetary value is `decimal.Decimal`. A `float` passed to `Applicant` raises a `ValidationError` at the boundary (`test_float_money_is_rejected_at_the_boundary`).
- A missing financial value is `None` and is **never** replaced with `Decimal("0")`. A node that cannot compute returns a status of `unavailable` with an explicit reason (`test_missing_income_is_never_replaced_with_zero`).

---

## 4. Edge definitions

### Unconditional edges

| From | To |
|---|---|
| `START` | `validate_intake` |
| `extract_documents` | `affordability_analysis` |
| `extract_documents` | `credit_history_analysis` |
| `affordability_analysis` | `merge_evidence` |
| `credit_history_analysis` | `merge_evidence` |
| `merge_evidence` | `risk_scorer` |
| `risk_scorer` | `risk_router` |
| `auto_recommendation` / `additional_checks` / `human_review` / `request_documents` | `package_output` |
| `package_output` | `END` |

### Conditional edges

**1. After intake** — `route_after_intake`

| Condition | Target |
|---|---|
| `intake_valid is True` | `extract_documents` |
| anything else (`False`, `None`, absent) | `request_documents` |

Fails closed by design: only an explicit `True` proceeds to financial analysis.

**2. After routing** — `route_after_risk`

| `state["route"]` | Target |
|---|---|
| `AUTO_RECOMMENDATION` | `auto_recommendation` |
| `ADDITIONAL_CHECKS` | `additional_checks` |
| `HUMAN_REVIEW` | `human_review` |
| `REQUEST_DOCUMENTS` | `request_documents` |
| missing or unrecognised | `human_review` |

An unexpected state is referred to a person, never auto-recommended.

### Router decision precedence

Declared as `stubs.ROUTER_PRECEDENCE` and asserted by test:

| # | Condition | Route |
|---|---|---|
| 1 | branches produced conflicting evidence | `HUMAN_REVIEW` |
| 2 | both branches unavailable | `REQUEST_DOCUMENTS` |
| 3 | extraction confidence below the assumed minimum | `REQUEST_DOCUMENTS` |
| 4 | exactly one branch unavailable | `HUMAN_REVIEW` |
| 5 | otherwise — map `risk_band` through `policy.routes` | per band |

Evidence quality outranks the risk band. That ordering is what guarantees a degraded run is never auto-recommended.

---

## 5. Exception handling

The design rule is **failures are state, not exceptions**. No node raises; each reports a status that downstream nodes can route on.

| Failure | Where detected | Resulting route |
|---|---|---|
| Mandatory field or document missing | `validate_intake` | `REQUEST_DOCUMENTS` |
| Extraction failed | `extract_documents` → `extraction_status="failed"` | `REQUEST_DOCUMENTS` |
| Extraction confidence too low | `risk_scorer` → band `INCOMPLETE` | `REQUEST_DOCUMENTS` |
| One analysis branch failed or timed out | `merge_evidence` → `failed_branches` | `HUMAN_REVIEW` |
| Both branches failed | `merge_evidence` | `REQUEST_DOCUMENTS` |
| Branch claimed `ok` but returned nothing usable | `merge_evidence` → `missing_branches`, status downgraded to `failed` | `HUMAN_REVIEW` |
| Branch never reported a status | `merge_evidence` → treated as missing, never as `ok` | `HUMAN_REVIEW` |
| Branches disagree | `merge_evidence` → `conflicts` | `HUMAN_REVIEW` |
| Merge itself failed | `merge_evidence` → both branches marked failed | `REQUEST_DOCUMENTS` |
| Scorer failed | `risk_scorer` → band `INCOMPLETE`, score `None` | `REQUEST_DOCUMENTS` |
| Router failed | `risk_router` | `HUMAN_REVIEW` |
| Route missing or unrecognised | `route_after_risk` edge | `HUMAN_REVIEW` |

Three invariants hold across all of these:

1. `merge_evidence` **never upgrades** a branch status — only downgrades.
2. `risk_score` stays `None` whenever the evidence is incomplete. A partial analysis is never scored as if it were whole.
3. Every path reaches `package_output` and then `END`, so every run produces an explainable package.

### Controlled failure injection

Testing these paths does not require monkey-patching. `state["failure_injection"]` accepts entries shaped `"<node>"` or `"<node>:timeout"`, and every node honours it:

```python
run_application(applicant, documents,
                failure_injection=["affordability_analysis", "credit_history_analysis:timeout"])
```

The list is empty on every production run.

---

## 6. Example execution trace

Scenario `medium_risk` (synthetic applicant `APP002`), produced by
`python scripts/run_demo.py --scenario medium_risk`:

```
 1. validate_intake            ok  (valid=True missing_fields=0 missing_documents=0)
 2. extract_documents          ok  (status=complete confidence=1.0000)
 3. affordability_analysis     ok  (status=marginal dti=0.3686)   ─┐ concurrent
 4. credit_history_analysis    ok  (status=minor_adverse points=78) ─┘
 5. merge_evidence             ok  (complete=True failed=[] missing=[] conflicts=0)
 6. risk_scorer                ok  (score=40 band=MEDIUM)
 7. risk_router                ok  (route=ADDITIONAL_CHECKS)
 8. additional_checks          ok
 9. package_output             ok  (outcome=additional_checks)
```

Resulting package:

```json
{
  "application_id": "APP002",
  "risk_band": "MEDIUM",
  "risk_score": 40,
  "route": "ADDITIONAL_CHECKS",
  "recommendation": "Proceed to underwriting after the listed supporting checks",
  "evidence_complete": true,
  "final_approval": false,
  "reasons": [
    "affordability assessment returned 'marginal'",
    "credit-history assessment returned 'minor_adverse'",
    "composite risk score 40 falls in the MEDIUM band under policy 0.1.0-educational",
    "risk band MEDIUM maps to route ADDITIONAL_CHECKS under policy 0.1.0-educational",
    "assessed risk sits in the middle band, so supporting checks are required"
  ],
  "required_actions": [
    "Verify declared income against an additional source",
    "Confirm the existing debt schedule with the applicant",
    "Re-test affordability at a longer tenure"
  ]
}
```

### Failure-path trace

Scenario `affordability_branch_failure`:

```
 1. validate_intake            ok
 2. extract_documents          ok  (status=complete confidence=1.0000)
 3. affordability_analysis     failed  (injected affordability branch failure)
 4. credit_history_analysis    ok      (status=clean points=100)
 5. merge_evidence             ok  (complete=False failed=['affordability'] conflicts=0)
 6. risk_scorer                ok  (band=INCOMPLETE — evidence not complete, score None)
 7. risk_router                ok  (route=HUMAN_REVIEW)
 8. human_review               ok
 9. package_output             ok
```

Both branches still execute and the merger still runs exactly once. The healthy branch's result is kept; the failed branch contributes nothing and no value is invented for it.

### Invalid-intake trace

Scenario `missing_document` — three nodes, no financial analysis:

```
 1. validate_intake            ok  (valid=False missing_documents=1)
 2. request_documents          ok  (1 outstanding item)
 3. package_output             ok
```

---

## 7. Verification

143 tests, all passing on Python 3.11 and 3.12.

| File | Covers |
|---|---|
| `tests/test_graph.py` | compilation, topology, reachability, parallel execution, fan-in exactly once, trace completeness, state ownership, determinism, Decimal handling, logging privacy |
| `tests/test_merge.py` | all seven merge cases, downgrade-never-upgrade, no invented values |
| `tests/test_routing.py` | all four routes, precedence order, every failure mode, routing determinism, explainability |

```
$ pytest -q
143 passed
```
