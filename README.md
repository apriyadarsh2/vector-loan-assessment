# Vector — AI-Powered Loan Application Credit Assessment

**Scenario F1** · Next Gen AI Engineer, Cohort 5 Capstone · Team Vector

[![CI](https://github.com/apriyadarsh2/vector-loan-assessment/actions/workflows/ci.yml/badge.svg)](https://github.com/apriyadarsh2/vector-loan-assessment/actions/workflows/ci.yml)
[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/apriyadarsh2/vector-loan-assessment/blob/main/notebooks/vector_f1_colab.ipynb)

A hybrid LangGraph workflow that assesses synthetic personal-loan applications and produces an explainable recommendation.

> ### ⚠️ Educational prototype
> Every applicant, document, financial figure and credit profile in this repository is **synthetic**. No real person, bank, lender or credit bureau is represented. All policy thresholds are **illustrative assumptions**, not real lending policy. The system **never** issues a binding loan approval or rejection — `final_approval` is typed `Literal[False]` and cannot be set to `True`.

---

## Business purpose

Traditional loan assessment is a chain of repetitive, hard-to-audit manual steps: document verification, affordability arithmetic, credit-history review, risk classification, policy checks, then an underwriter's recommendation.

This prototype models that chain as a workflow with clearly-owned components:

| Problem | What the workflow does |
|---|---|
| Manual document validation | Automated validation and extraction, with a confidence score |
| Repeated affordability arithmetic | Dedicated affordability analysis, `Decimal` throughout |
| Manual credit-history checks | Rule-based credit flags and a behaviour score |
| Sequential processing delay | The two independent analyses run concurrently |
| Inconsistent risk routing | A deterministic policy router with an explicit precedence order |
| Unclear rationale | Every decision carries its reasons into the output package |
| Hard to troubleshoot | Full node-level execution trace and structured logs |

These are design objectives, measured during testing — not achieved improvements being claimed.

---

## Architecture

```
START
  │
  ▼
validate_intake ──── invalid ──────────────────┐
  │ valid                                      │
  ▼                                            │
extract_documents                              │
  │                                            │
  ├──► affordability_analysis ──┐              │
  │                             │  (parallel)  │
  └──► credit_history_analysis ─┘              │
                                ▼              │
                         merge_evidence        │
                                ▼              │
                          risk_scorer          │
                                ▼              │
                          risk_router          │
         ┌──────────┬───────────┴────────┐     │
       LOW        MEDIUM              HIGH     │ INCOMPLETE
         ▼          ▼                   ▼      ▼
      auto_    additional_          human_   request_
  recommendation  checks            review   documents
         └──────────┴───────────┬────────┴─────┘
                                ▼
                         package_output
                                ▼
                               END
```

Three patterns, each where it belongs: **sequential** intake (validation gates extraction), **parallel** analysis (the two branches share no data), **router** decision (four mutually exclusive outcomes). Full rationale in [`docs/deliverable_A.md`](docs/deliverable_A.md); the generated StateGraph diagram is in [`docs/stategraph.md`](docs/stategraph.md).

**The safety property that matters:** evidence quality outranks the risk band in routing. A failed branch, conflicting evidence or unreliable extraction can never produce an automated recommendation.

---

## Installation

Requires Python 3.11 or newer.

```bash
git clone https://github.com/apriyadarsh2/vector-loan-assessment.git
cd vector-loan-assessment

python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

pip install -r requirements.txt
```

No Azure resources, no LLM API key, no bank or credit-bureau integration, no network access required.

### Or run it in Colab

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/apriyadarsh2/vector-loan-assessment/blob/main/notebooks/vector_f1_colab.ipynb)

Clones this repository, renders the StateGraph, runs all seven scenarios, and walks through plugging your own node in. Zero local setup.

---

## Execution

```bash
# All seven synthetic scenarios
python scripts/run_demo.py

# One scenario, with full trace, reasons and required actions
python scripts/run_demo.py --scenario high_risk

# Machine-readable
python scripts/run_demo.py --json

# Regenerate the StateGraph diagram from the compiled graph
python scripts/export_diagram.py
```

### Interactive demo (P6)

```bash
# Browser UI: pick a synthetic applicant, see the route, reasons and node trace
streamlit run app/streamlit_demo.py

# CLI fallback — the three scripted demo cases, end to end, no browser
python scripts/scripted_demo.py

# One case in full, or every scenario
python scripts/scripted_demo.py --scenario high_risk
python scripts/scripted_demo.py --all
```

The three scripted cases are **low risk → automated recommendation**, **incomplete with a failed branch → request documents**, and **high risk → human review**. Every decision shown is traceable to the node trace.

Sample output:

```
scenario                       band        score  route                outcome
-----------------------------------------------------------------------------
low_risk                       LOW         14     AUTO_RECOMMENDATION  auto_recommendation
medium_risk                    MEDIUM      40     ADDITIONAL_CHECKS    additional_checks
high_risk                      HIGH        100    HUMAN_REVIEW         human_review
missing_document               None        None   REQUEST_DOCUMENTS    request_documents
affordability_branch_failure   INCOMPLETE  None   HUMAN_REVIEW         human_review
credit_branch_failure          INCOMPLETE  None   HUMAN_REVIEW         human_review
low_extraction_confidence      INCOMPLETE  None   REQUEST_DOCUMENTS    request_documents
```

### In Python

```python
from decimal import Decimal
from f1.graph import compile_graph, run_application
from f1.state import Applicant, CreditProfile, DocumentRef

app = compile_graph()

final = run_application(
    Applicant(
        applicant_id="APP900",
        declared_monthly_income=Decimal("85000"),
        existing_monthly_debt=Decimal("8000"),
        requested_amount=Decimal("500000"),
        tenure_months=36,
        employment_type="salaried",
        credit_profile=CreditProfile(utilisation_pct=Decimal("20"), enquiries_6m=1,
                                     oldest_account_months=60),
    ),
    [
        DocumentRef(doc_id="D1", doc_type="identity_proof",  pages=1),
        DocumentRef(doc_id="D2", doc_type="income_proof",    pages=3),
        DocumentRef(doc_id="D3", doc_type="bank_statement",  pages=6),
    ],
    app=app,
)

print(final["recommendation_package"].model_dump_json(indent=2))
```

---

## Testing

```bash
pytest -v                                  # 191 tests
pytest tests/test_outcomes.py -v           # one file
python scripts/export_diagram.py --check   # fail if the diagram is stale
```

| File | Covers |
|---|---|
| `tests/test_graph.py` | compilation, topology, reachability, parallel execution, fan-in exactly once, trace completeness, state ownership, determinism, `Decimal` handling, logging privacy |
| `tests/test_merge.py` | all seven merge cases, downgrade-never-upgrade, no invented values |
| `tests/test_routing.py` | all four routes, precedence order, every failure mode, routing determinism, explainability |
| `tests/test_outcomes.py` | the four outcome nodes, packaging guarantees, five failure-path scenarios, no binding language, the demo core |

Everything runs offline. CI runs the suite on Python 3.11 and 3.12 on every push and pull request.

### Failure injection

Failure paths are exercised through state, not monkey-patching:

```python
run_application(applicant, documents,
                failure_injection=["affordability_analysis",
                                   "credit_history_analysis:timeout"])
```

Every node honours it. The list is empty on every production run.

---

## Project structure

```
vector-loan-assessment/
├── src/f1/
│   ├── state.py                  # shared state schema, reducers, ownership table   [P1]
│   ├── graph.py                  # StateGraph, edges, node registry                 [P1]
│   ├── policy.py                 # policy.yaml loader, Decimal-safe                 [P1]
│   ├── fixtures.py               # synthetic scenario loader                        [P1]
│   ├── logging_config.py         # structured logging, no applicant financials      [P1]
│   ├── demo.py                   # demo core — shared by the UI and the CLI        [P6]
│   └── nodes/
│       ├── _common.py            # audit() and failure-injection helpers            [P1]
│       ├── merge_evidence.py     # fan-in node — NOT replaced at integration        [P1]
│       ├── outcomes.py           # four outcome nodes + package_output              [P6]
│       └── stubs.py              # temporary P2–P5 implementations
├── app/
│   └── streamlit_demo.py         # browser demo UI                                  [P6]
├── policy/policy.yaml            # thresholds — all educational assumptions         [P5]
├── data/synthetic/
│   ├── applications.json         # analytical scenarios                             [P1]
│   └── p6_failure_cases.json     # P6 failure-path and incomplete applicants        [P6]
├── notebooks/
│   └── vector_f1_colab.ipynb     # Colab runner
├── tests/                        # 191 tests
├── scripts/
│   ├── run_demo.py
│   ├── scripted_demo.py          # P6 scripted demo / CLI fallback                  [P6]
│   └── export_diagram.py
├── docs/
│   ├── deliverable_A.md          # workflow pattern selection
│   ├── deliverable_F.md          # StateGraph architecture
│   ├── deliverable_G.md          # failure and exception paths                      [P6]
│   ├── deliverable_H.md          # why single-pattern designs are weaker            [P6]
│   ├── integration_guide.md      # ← P2–P6 start here
│   ├── decisions.md              # architecture decision record
│   └── stategraph.md             # generated diagram
└── .github/workflows/ci.yml
```

---

## Module ownership

| Module | Responsibility | Nodes | Status |
|---|---|---|---|
| **P1** | Graph architecture and integration | `merge_evidence`, state schema, StateGraph | **complete** |
| **P2** | Intake and document extraction | `validate_intake`, `extract_documents` | stub |
| **P3** | Affordability analysis | `affordability_analysis` | stub |
| **P4** | Credit-history analysis | `credit_history_analysis` | stub |
| **P5** | Risk scoring and policy router | `risk_scorer`, `risk_router`, `policy.yaml` | stub |
| **P6** | Outcome nodes, packaging, demo | four outcome nodes, `package_output`, demo | **complete** |

---

## Integration

Full contract: **[`docs/integration_guide.md`](docs/integration_guide.md)**.

The short version — you replace one function, you never edit `graph.py`:

```python
from f1.graph import compile_graph
from f1.nodes.affordability import affordability_analysis as real_impl

app = compile_graph({"affordability_analysis": real_impl})
```

Every node obeys the same contract:

```python
def node(state: LoanState) -> dict:   # returns a PARTIAL update
    ...
```

1. Return only the keys you own, plus the audit keys from `audit(...)`.
2. Never raise — report failures as state.
3. Never replace a missing financial value with zero.
4. Money is `Decimal`, never `float`.
5. Honour the `injected_failure(state, node)` hook.

When your module lands, merging is a one-line change to `DEFAULT_NODES` in `src/f1/graph.py`.

---

## Known limitations

These are deliberate boundaries of an educational prototype, not defects.

1. **Stub analytics are not credit models.** The numbers in `src/f1/nodes/stubs.py` exist to give the graph something real-shaped to route on. They are replaced by P2–P6.
2. **Every threshold is an invented assumption.** `policy/policy.yaml` contains no real lender's policy. The scoring weights, DTI bands and confidence floor were chosen so the fixtures produce a spread of outcomes.
3. **No real document parsing yet.** Extraction confidence is derived from document presence and page count, not from parsing. P2 replaces this.
4. **No bureau integration.** Credit signals come from the synthetic `credit_profile` attached to each fixture.
5. **No persistence.** No checkpointer is configured, so runs are not resumable. The compiled graph accepts one if a later requirement needs it.
6. **No authentication, rate limiting or PII handling.** Out of scope; the data is synthetic throughout.
7. **No binding decision, by design.** The prototype recommends a next step. It never approves or rejects, and the type system enforces that.
8. **Conflict detection is heuristic.** `merge_evidence` flags a small, explicit set of disagreements. It is deliberately conservative — it refers to a human rather than resolving a conflict itself.

---

## Documentation

| Document | Contents |
|---|---|
| [`docs/deliverable_A.md`](docs/deliverable_A.md) | Workflow pattern selection and why single-pattern alternatives are weaker |
| [`docs/deliverable_F.md`](docs/deliverable_F.md) | StateGraph, node responsibilities, state schema, edges, exception handling, example traces |
| [`docs/deliverable_G.md`](docs/deliverable_G.md) | Failure and exception paths — the full failure catalogue and the terminal guarantees |
| [`docs/deliverable_H.md`](docs/deliverable_H.md) | Why sequential-only, parallel-only and router-only designs are weaker for F1 |
| [`docs/integration_guide.md`](docs/integration_guide.md) | The contract for P2–P6, per-person starting points, integration order |
| [`docs/decisions.md`](docs/decisions.md) | Architecture decision record |
| [`docs/stategraph.md`](docs/stategraph.md) | Generated Mermaid diagram |
