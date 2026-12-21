# Deliverable B — Intake Validation and Document Extraction

**Project:** Vector · F1 — AI-Powered Loan Application Credit Assessment
**Author:** P2 — Intake and Extraction Owner
**Policy version at time of writing:** `0.1.0-educational`

> Educational prototype. All thresholds are illustrative assumptions. The system never issues a binding loan approval or rejection.

---

## 1. Purpose

Before any affordability or credit-history analysis runs, the workflow must answer two questions: is the application complete, and what do its supporting documents actually say? Deliverable B covers the two nodes that answer them, `validate_intake` and `extract_documents`, and explains why they sit where they do in the graph.

These nodes produce the evidence that every later decision depends on. If they are wrong, the router can route a weak application as if it were strong. For that reason the design is built to fail closed: when evidence is missing or unreliable, the workflow says so and asks for more information rather than guessing.

---

## 2. Pattern justification: why intake is sequential

Deliverable A selects a hybrid workflow with the router as the primary pattern. The intake stage is the sequential part of that hybrid, and it is sequential for a business reason rather than a technical one.

`extract_documents` has a hard data dependency on `validate_intake`. There is no point reading a bank statement that was never supplied, and no safe way to report an income figure for an application that is missing mandatory fields. A lender should not compute affordability on an incomplete file, and should not present an income figure that came from a document the applicant never provided.

The conditional edge out of `validate_intake` enforces this. The edge fails closed: only an `intake_valid` value of exactly `True` continues to extraction. Anything else goes to `request_documents`, and the financial analysis never runs. Two tests verify this. `test_invalid_intake_skips_extraction_and_analysis` asserts the trace for an application with a missing document, and `test_missing_bank_statement_stops_before_analysis` asserts that neither `extract_documents` nor `affordability_analysis` appears in that trace.

---

## 3. `validate_intake`: what is checked

The node checks that the application carries every mandatory field and every mandatory document. It does not read or write any financial figure.

| Check | Rule | If it fails |
|---|---|---|
| `declared_monthly_income` | Must be supplied | Listed in `missing_fields`. Never defaulted to zero. |
| `existing_monthly_debt` | Must be supplied | Listed in `missing_fields`. Never defaulted to zero. |
| `credit_profile` | Must be supplied | Listed in `missing_fields`. |
| `identity_proof`, `income_proof`, `bank_statement` | Must be present, with at least one page | Listed in `missing_documents`. |
| Applicant payload | Must exist | Status `failed`; every mandatory document is listed as missing. |

A document counts as supplied only if it is marked present and has at least one page. A zero-page reference is an empty file and cannot support extraction. The mandatory document list is defined once, in `MANDATORY_DOCUMENTS` in `src/f1/state.py`.

The node writes four state keys: `intake_valid`, `missing_fields`, `missing_documents`, and `intake_errors`. The errors are written in plain language so that the applicant-facing wording and the audit trail can both use them.

---

## 4. `extract_documents`: how figures are derived

The state holds document references only. No document bytes enter the graph. The node reads each supporting PDF from `data/synthetic/documents/<doc_id>.pdf` using pdfplumber, and it extracts two sets of figures.

From the income proof, the node reads the stated monthly net income. From the bank statement, it reads the average monthly credits and debits, the minimum balance, the number of bounced payments, and the number of months covered. Any figure that cannot be found is recorded as `None`, never as zero.

### Confidence model

The confidence score is built only from evidence that was actually read. The weights are educational assumptions and have not been calibrated on real data.

| Evidence | Contribution |
|---|---|
| Income read from the income proof | +0.40 |
| Extracted income within ±10% of declared income | +0.30 |
| Bank statement read successfully | +0.30 |
| Bank statement under three pages | Caps the total at 0.65 |

The total is capped at 1.0. The minimum acceptable confidence is 0.70, read from `policy.extraction.min_confidence` in `policy/policy.yaml`. The thin-statement cap means a short statement always falls below that minimum, which routes the application to `REQUEST_DOCUMENTS`.

### Status

| Status | Condition |
|---|---|
| `failed` | No income could be read from the income proof |
| `low_confidence` | Confidence is below 0.70 |
| `partial` | Income was read with enough confidence, but no bank summary was read |
| `complete` | Income and bank summary were both read, with confidence of 0.70 or more |

The order of these checks matters. A missing income figure always produces `failed`, regardless of anything else.

### Rules the node follows

The declared income on the application is used only to cross-check the extracted figure. It is never used as a substitute. If no income proof can be read, the status is `failed` even when a declared income exists. This is deliberate: the system reports what the evidence shows, not what the applicant wrote.

If a document file cannot be found or opened, the node records that as a missing figure. It never raises an exception, so a single unreadable file cannot stop the workflow.

---

## 5. Verification

The P2 test file, `tests/test_p2_real_nodes.py`, contains 19 tests. They run the real nodes through the graph using the `overrides` argument, so `graph.py` does not need to change before merge. All 19 pass, and the full suite of 162 tests passes, including the 143 original tests.

The scenarios in `data/synthetic/applications.json` give the following results.

| Scenario | Intake | Extraction | Outcome |
|---|---|---|---|
| `low_risk` (APP001) | Valid | `complete`, confidence 1.0 | Income read as 85,000.00 |
| `missing_document` (APP004) | Invalid: bank statement missing | Not run | `REQUEST_DOCUMENTS`; no analysis runs |
| `low_extraction_confidence` (APP007) | Valid | `low_confidence`, confidence 0.65 | `REQUEST_DOCUMENTS` |

The failure paths are tested directly. An injected failure on either node returns `failed` or `intake_valid = False` as state, with no exception. An empty document folder returns `failed` with every figure set to `None`, and never to zero. Each node returns only the state keys it owns, which is checked against `NODE_OWNED_KEYS`.

---

## 6. Trade-offs accepted

**Hand-set confidence weights.** The weights were chosen to make the routing behaviour explicit and testable. They are not calibrated on real statements, so the confidence numbers should be read as relative signals, not probabilities. They are documented in code and pinned by tests.

**Text-pattern parsing.** The node reads figures with regular expressions over the PDF text layer. This works for the synthetic document templates. A real bank statement layout would need a more robust parser and a validation step against known layouts.

**Strict declared-income dependence.** Because extraction never falls back to the declared income, an application with no readable income proof is reported as `failed`, even if its declared income is complete. This is the safer behaviour, but it means document availability directly controls the outcome.

---

## 7. Known gaps

These items are open and are recorded here so that reviewers can see them.

Extraction accuracy against ground truth has not yet been measured. The plan's target is 95% or higher, but no answer file exists for the 20 synthetic documents. The intake checks for age range, positive amount, and allowed purposes described in the plan are not yet implemented. The PDF generator used to create the synthetic documents is not yet committed to the repository, so the documents cannot yet be regenerated from source. The `docs/intake_rules.md` file listed in the plan has not been written.
