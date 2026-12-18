# Integration Guide — P2 to P6

**Owner:** P1 — Graph Architect and Integration Lead
**Repository:** https://github.com/apriyadarsh2/vector-loan-assessment

The orchestration layer is complete and tested. You do **not** need to wait for anyone else, and you do **not** edit `src/f1/graph.py`. You replace one function and the graph picks it up.

---

## 1. The contract — five rules

Every node, without exception:

```python
def my_node(state: LoanState) -> dict:
    ...
```

1. **Signature** is `def node(state: LoanState) -> dict`. It returns a *partial* state update, not the whole state.
2. **Return only the keys you own** (table in §3), plus the two audit keys from `audit(...)`. Returning someone else's key fails `test_node_returns_only_owned_keys`.
3. **Never raise.** A failure is reported as state, not as an exception. Downstream nodes route on it.
4. **Never substitute a missing financial value with zero.** Use `None` and a status of `unavailable` with an explicit reason.
5. **Money is `Decimal`.** A `float` is rejected at the Pydantic boundary.

Plus one hook: honour `injected_failure(state, node)` so the failure-path tests keep working against your real code.

### The shape to copy

```python
from f1.nodes._common import audit, injected_failure
from f1.state import LoanState, AffordabilityResult
from decimal import Decimal

def affordability_analysis(state: LoanState) -> dict:
    node = "affordability_analysis"

    # 1. failure-injection hook — keeps the test suite working
    failure = injected_failure(state, node)
    if failure:
        return {
            **audit(state, node, failure, "injected failure"),
            "affordability": AffordabilityResult(
                status="unavailable", reasons=(f"branch {failure}",)),
            "branch_status": {"affordability": failure},
        }

    # 2. read only your declared inputs
    income = state.get("extracted_income")
    debt   = state["applicant"].existing_monthly_debt

    # 3. missing input is reported, never defaulted to zero
    if income is None or debt is None:
        return {
            **audit(state, node, "ok", "inputs insufficient"),
            "affordability": AffordabilityResult(
                status="unavailable",
                reasons=("income or existing debt was not available",)),
            "branch_status": {"affordability": "ok"},
        }

    # 4. your real logic — Decimal only
    ...

    # 5. return only your own fields
    return {
        **audit(state, node, "ok", f"dti={dti}"),
        "affordability": AffordabilityResult(...),
        "branch_status": {"affordability": "ok"},
    }
```

---

## 2. How to plug your node in

**While developing** — override without touching the graph:

```python
from f1.graph import compile_graph, run_application
from f1.nodes.affordability import affordability_analysis as real_impl

app = compile_graph({"affordability_analysis": real_impl})
```

**When merging** — change one line in `src/f1/graph.py`:

```python
DEFAULT_NODES: dict[str, NodeFn] = {
    ...
-   "affordability_analysis": stubs.affordability_analysis,   # P3
+   "affordability_analysis": affordability.affordability_analysis,   # P3
    ...
}
```

That single-line change is the whole integration. The topology, edges and reducers never change.

---

## 3. Who owns what

| You | Create this file | Replace these nodes | Own these state fields | Deliverable |
|---|---|---|---|---|
| **P2** | `src/f1/nodes/intake.py`<br>`src/f1/nodes/extraction.py` | `validate_intake`<br>`extract_documents` | `intake_valid`, `missing_fields`, `missing_documents`, `intake_errors`, `extracted_income`, `income_confidence`, `bank_summary`, `extraction_status` | B |
| **P3** | `src/f1/nodes/affordability.py` | `affordability_analysis` | `affordability`, `branch_status['affordability']` | C |
| **P4** | `src/f1/nodes/credit_history.py` | `credit_history_analysis` | `credit_history`, `branch_status['credit_history']` | D |
| **P5** | `src/f1/nodes/risk.py`<br>`policy/policy.yaml` | `risk_scorer`, `risk_router` | `risk_score`, `risk_band`, `route`, `decision_reasons`, `policy_version` | E |
| **P6** | `src/f1/nodes/outcomes.py` | `auto_recommendation`, `additional_checks`, `human_review`, `request_documents`, `package_output` | `outcome_node`, `required_actions`, `recommendation_package` | G, H |
| **P1** | — | `merge_evidence` is **not** replaced | `evidence_summary`, audit fields | A, F |

The authoritative version of this table is `NODE_OWNED_KEYS` in `src/f1/state.py`, and it is enforced by test.

---

## 4. Per-person starting points

### P2 — Intake and Document Extraction

- Read: `src/f1/nodes/stubs.py` → `validate_intake`, `extract_documents`
- `MANDATORY_DOCUMENTS` lives in `src/f1/state.py`. You own that tuple — change it there, not in the node.
- `extraction_status` must be one of `complete | partial | low_confidence | failed`. The router treats `low_confidence` and `failed` as reasons to request documents, so your confidence model directly controls that path.
- `income_confidence` is a `Decimal` between 0 and 1, compared against `policy.extraction.min_confidence` (currently `0.70`).
- Build the synthetic PDFs under `data/synthetic/`. Uncomment `pypdf`, `pdfplumber` and `pandas` in `requirements.txt` in the same pull request.
- **Do not** return an income of zero when none is found. Return `None`.

### P3 — Affordability Analysis

- Read: `src/f1/nodes/stubs.py` → `affordability_analysis`, and the helper `monthly_repayment()` above it.
- The stub's amortisation formula and the `pricing.nominal_annual_rate` assumption are placeholders — replace both with your product rate card.
- `status` must be one of `pass | marginal | fail | unavailable`. Thresholds come from `policy.dti`; read them through `load_policy()`, never hard-code them.
- Write your own key inside `branch_status` only: `{"affordability": "ok"}`. Writing the whole dict would clobber P4's concurrent write.
- Put your formula documentation in `docs/formulas.md` and get P5's sign-off, since the scorer consumes your `dti_ratio` directly.

### P4 — Credit-History Analysis

- Read: `src/f1/nodes/stubs.py` → `credit_history_analysis`
- `credit_points` is `0–100` where **higher is better**. The scorer uses `100 - credit_points`, so inverting the scale silently inverts the risk model.
- `status` must be one of `clean | minor_adverse | adverse | unavailable`; boundaries are in `policy.credit`.
- Your flag catalogue goes in `docs/credit_flags.md`. The stub emits `late_payments`, `defaults`, `high_utilisation`, `frequent_enquiries`, `thin_file` — keep or replace, but document them.
- Same `branch_status` rule as P3: write `{"credit_history": "ok"}` only.
- Fairness invariance tests belong in `tests/test_credit.py`.

### P5 — Risk Scoring and Policy Router

- Read: `src/f1/nodes/stubs.py` → `risk_scorer`, `risk_router`, and `ROUTER_PRECEDENCE`
- You own `policy/policy.yaml` outright. Keep the key names and shape, or update `src/f1/policy.py` in the same pull request — `load_policy()` validates the required sections at load time.
- **Keep `risk_score = None` when evidence is incomplete.** Scoring a partial analysis as if it were whole is the failure mode the whole design guards against.
- **Keep the precedence order, or change it deliberately and update `ROUTER_PRECEDENCE` plus its test.** Evidence quality must continue to outrank the risk band.
- Tune thresholds on a training split only. `tests/test_routing.py` pins the three fixture scores (14 / 40 / 100) — if your scorer changes them, update those assertions in the same pull request so the change is visible in review.
- Every threshold stays marked as an educational assumption.

### P6 — Outcome Nodes, Packaging and Demo

- Read: `src/f1/nodes/stubs.py` → the four outcome nodes and `package_output`
- `final_approval` is typed `Literal[False]`. It cannot be set to `True`, by design. Do not change that type.
- Outcome wording must stay non-committal. `test_no_scenario_ever_approves_or_rejects` rejects the words *approved*, *rejected* and *declined*.
- `request_documents` is reachable from **two** places — invalid intake and the router. It must produce sensible actions in both cases; the invalid-intake case has no `evidence_summary` at all.
- `package_output` is the single exit node. Every path converges on it, so it must tolerate `risk_band`, `risk_score` and `route` all being `None`.
- Streamlit demo goes in `app/`. Add `streamlit` to `requirements.txt` when you do.

---

## 5. Integration order

Each step merges only when CI is green.

| # | Module | Owner | Why this order |
|---|---|---|---|
| 1 | StateGraph and stubs | P1 | **done** — everything below plugs into it |
| 2 | Intake and extraction | P2 | everything downstream consumes `extracted_income` and `income_confidence` |
| 3 | Affordability | P3 | needs real extraction output to be meaningful |
| 4 | Credit history | P4 | independent of P3; can land in parallel |
| 5 | Risk scoring and routing | P5 | needs real branch outputs before thresholds can be tuned |
| 6 | Outcomes and packaging | P6 | needs real bands and routes to produce real wording |

P3 and P4 are genuinely independent and can be developed and merged in parallel.

---

## 6. Branching and pull requests

```bash
git checkout -b p3/affordability-analysis
# ... work ...
git push -u origin p3/affordability-analysis
```

Branch naming: `p<N>/<short-description>`.

**Before you open a pull request, all three must pass locally:**

```bash
pytest -v                                  # whole suite green
python scripts/export_diagram.py --check   # diagram not stale
python scripts/run_demo.py --quiet         # all seven scenarios still route correctly
```

**Pull request checklist**

- [ ] Your node returns only the keys you own
- [ ] `injected_failure` hook is honoured
- [ ] No `float` anywhere in monetary arithmetic
- [ ] No missing value replaced with zero
- [ ] Thresholds read from `policy.yaml`, not hard-coded
- [ ] Your own tests added under `tests/`
- [ ] Existing 143 tests still pass
- [ ] P1 tagged as reviewer

P1 reviews every pull request that touches `src/f1/state.py`, `src/f1/graph.py` or `src/f1/nodes/merge_evidence.py`. Changing a state field name or a reducer is a breaking change for the whole team.

---

## 7. Running it

### Colab — no local setup

Open `notebooks/vector_f1_colab.ipynb`, or go straight to:

https://colab.research.google.com/github/apriyadarsh2/vector-loan-assessment/blob/main/notebooks/vector_f1_colab.ipynb

Set `BRANCH` in cell 1 to your feature branch to test your own node. Cell 8 is a worked example of plugging a replacement node in.

### Local

```bash
git clone https://github.com/apriyadarsh2/vector-loan-assessment.git
cd vector-loan-assessment
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

pytest -v
python scripts/run_demo.py
python scripts/run_demo.py --scenario high_risk
```

---

## 8. Things that will break the build

| Mistake | What fails |
|---|---|
| Returning a key you do not own | `test_node_returns_only_owned_keys` |
| Writing the whole `branch_status` dict instead of your key | `test_both_branch_statuses_survive_the_concurrent_write` |
| Removing a reducer from `state.py` | `InvalidUpdateError` at runtime |
| Defaulting a missing income to zero | `test_missing_income_is_never_replaced_with_zero` |
| Using `float` for money | `test_float_money_is_rejected_at_the_boundary` |
| Scoring an incomplete analysis | `test_single_branch_failure_goes_to_human_review` |
| Auto-recommending after a branch failure | `test_both_branches_failing_requests_documents` |
| Wording that approves or rejects | `test_no_scenario_ever_approves_or_rejects` |
| Logging an applicant's financial figures | `test_logs_contain_no_financial_values` |
| Editing the diagram by hand | `export_diagram.py --check` in CI |
