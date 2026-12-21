# Deliverable E — Edge Definitions, Policy Routing & Precedence (P5)

**Owner:** P5 (Risk Scoring and Policy Router)  
**Module:** `src/f1/nodes/risk.py` & `policy/policy.yaml` (`0.2.0-educational`)

---

## 1. Decision-Stage Edge Architecture

Rather than embedding complex business rules inside LangGraph conditional edge functions, decision logic is isolated inside testable nodes (`risk_scorer` -> `risk_router`), leaving graph edges purely deterministic:

1. **`merge_evidence` -> `risk_scorer` (Unconditional Edge):** Consumes merged branch outputs (`EvidenceSummary`), raw branch metrics (`AffordabilityResult`, `CreditHistoryResult`), and extraction confidence (`income_confidence`).
2. **`risk_scorer` -> `risk_router` (Unconditional Edge):** Passes `risk_score`, `risk_band`, and `policy_version` into the policy router.
3. **`risk_router` -> Outcome Nodes (Conditional Edge):** Reads `state["route"]` and dispatches to one of four mutually exclusive outcome nodes:
   - `AUTO_RECOMMENDATION` -> `auto_recommendation`
   - `ADDITIONAL_CHECKS` -> `additional_checks`
   - `HUMAN_REVIEW` -> `human_review`
   - `REQUEST_DOCUMENTS` -> `request_documents`

---

## 2. Routing Precedence Rules (`ROUTER_PRECEDENCE`)

Evidence quality strictly outranks the financial risk band. The router evaluates conditions in exact descending priority:

1. **`conflicting_evidence` -> `HUMAN_REVIEW`:** Triggered when branches disagree (e.g., strong affordability alongside adverse credit indicators).
2. **`both_branches_unavailable` -> `REQUEST_DOCUMENTS`:** Triggered when both `affordability` and `credit_history` fail, time out, or produce no usable output.
3. **`low_extraction_confidence` -> `REQUEST_DOCUMENTS`:** Triggered when `income_confidence` is `None` or below `policy.extraction.min_confidence` (`0.70`).
4. **`single_branch_unavailable` -> `HUMAN_REVIEW`:** Triggered when exactly one analytical branch fails or is missing; prevents scoring partial evidence.
5. **`risk_band` -> Policy Route Mapping:** Applied only when evidence is complete, consistent, and meets confidence thresholds (`LOW` -> `AUTO_RECOMMENDATION`, `MEDIUM` -> `ADDITIONAL_CHECKS`, `HIGH` -> `HUMAN_REVIEW`, `INCOMPLETE` -> `REQUEST_DOCUMENTS`).

---

## 3. Scoring Formula & Boundary Thresholds

When evidence is complete and reliable, `risk_scorer` computes a bounded `Decimal` score (`0` to `100`, rounded half-up):

$$\text{Score} = \min(\text{DTI}, 1.0) \times 100 \times 0.45 + (100 - \text{credit\_points}) \times 0.45 + \text{Penalties}$$

- **Penalties:** `affordability_fail` (+15), `affordability_marginal` (+7), `credit_adverse` (+15), `credit_minor_adverse` (+7).
- **Bands:** `0–29` (`LOW`), `30–59` (`MEDIUM`), `60–100` (`HIGH`).
- **Incomplete Guardrail:** If evidence is incomplete or confidence is below `0.70`, `risk_score` remains `None` and `risk_band` is set to `INCOMPLETE`.

---

## 4. Failure & Exception Handling

- **`risk_scorer` Failure:** Records failure in `node_trace`, sets `risk_score = None` and `risk_band = "INCOMPLETE"`, and appends an audit reason. Downstream routing guarantees no `AUTO_RECOMMENDATION`.
- **`risk_router` Failure:** Records failure in `node_trace` and fails closed directly to `route = "HUMAN_REVIEW"`.
