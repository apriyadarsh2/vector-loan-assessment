# P3 Affordability Analysis - Formulas

**Owner:** P3. **Implementation:** `src/f1/nodes/affordability.py`
**Status:** Educational prototype. Not a lending decision and not product policy.
**Sign-off pending:** P5 (the risk scorer consumes `dti_ratio` directly).

> The interest rate and the DTI thresholds used below are **illustrative
> placeholders** from `policy/policy.yaml`. They are not a product rate card and
> must not be presented as bank policy. See [Open dependencies](#open-dependencies).

---

## 1. Inputs

| Input | Source | Used as |
|---|---|---|
| `requested_amount` (P) | `applicant` (caller) | loan principal, > 0 |
| `tenure_months` (n) | `applicant` (caller) | number of monthly instalments, whole number > 0 |
| `existing_monthly_debt` (D) | `applicant` (caller) | existing monthly obligations, >= 0 |
| `extracted_income` (I) | P2 `extract_documents` | verified monthly income, preferred |
| `declared_monthly_income` (I) | `applicant` (caller) | fallback income, used only if `extracted_income` is `None` |
| `pricing.nominal_annual_rate` (annual rate) | `policy/policy.yaml` via `load_policy()` | must satisfy 0 <= rate < 1 |
| `dti.pass_max`, `dti.marginal_max` | `policy/policy.yaml` via `load_policy()` | must satisfy 0 <= pass_max <= marginal_max |

Nothing in the table above is hard-coded in `affordability.py`.

## 2. Formulas

### 2.1 Monthly instalment (level amortising repayment)

The monthly rate is `r = annual_rate / 12`.

```
            P * r * (1 + r)^n
EMI  =  -----------------------
          (1 + r)^n  -  1
```

When the rate is zero (`r = 0`), the limit of the formula is principal over months:

```
EMI = P / n
```

### 2.2 Total monthly obligation

```
Obligation = D + EMI
```

The existing debt `D` is taken as supplied. It is never defaulted to zero when missing.

### 2.3 Debt-to-income ratio (DTI)

```
DTI = Obligation / I
```

### 2.4 Disposable income

```
Disposable = I - Obligation
```

A negative value is allowed. It is reported in the reasons and is not a
classification on its own.

### 2.5 Classification

Boundaries are **inclusive** on the lower side.

| DTI | Status |
|---|---|
| `DTI <= dti.pass_max` | `pass` |
| `dti.pass_max < DTI <= dti.marginal_max` | `marginal` |
| `DTI > dti.marginal_max` | `fail` |

An `unavailable` status is returned when an input is missing or invalid (section 4). It is never a
classification.

## 3. Rounding and precision

| Value | Precision | Rounding |
|---|---|---|
| Intermediate arithmetic | 50 significant digits (`localcontext`) | none |
| `EMI` | 0.01 (cents) | `ROUND_HALF_UP` |
| `DTI` | 0.0001 | `ROUND_HALF_UP` |
| `Disposable` | 0.01 (cents) | `ROUND_HALF_UP` |

The working precision is well above the output precision, so the power
`(1 + r)^n` does not lose digits for the longest tenure the applicant model
allows (360 months).

Classification uses the rounded `DTI`, so the status is consistent with the
reported ratio.

## 4. Income selection and missing or invalid inputs

### 4.1 Income selection

1. If `extracted_income` is supplied (any `Decimal`, including `0`), it is used.
   The reason is recorded as `verified`.
2. Only if `extracted_income` is `None` is `declared_monthly_income` used.
   The reason is recorded as `declared`.

A verified income of `0` does **not** fall back to the declared figure. It is
a real value and it blocks the analysis. (The stub used `extracted or declared`,
which would have hidden this case.)

### 4.2 Blocking conditions

When any of these holds, the result is `status = "unavailable"`, no figures are
produced, and every blocking reason is listed:

| Condition | Reason text (fixed wording) |
|---|---|
| No applicant payload | no applicant payload supplied to the graph |
| Requested amount missing, non-`Decimal`, non-finite or <= 0 | requested loan amount ... |
| Tenure not a positive whole number (bool, float and string rejected) | tenure in months must be a positive whole number |
| Income missing (verified and declared both `None`) | no verified or declared monthly income available |
| Income non-`Decimal`, non-finite or <= 0 | monthly income ... |
| Existing debt `None` | existing monthly debt not supplied |
| Existing debt non-`Decimal`, non-finite or < 0 | existing monthly debt ... |

A `float` is never converted to `Decimal`. It is rejected as invalid input.

### 4.3 Branch health

| Situation | `affordability` | `branch_status['affordability']` | Trace status |
|---|---|---|---|
| Computed, any classification | `pass`, `marginal` or `fail` | `ok` | `ok` |
| Inputs missing or invalid | `unavailable` | `ok` | `ok` |
| Policy unreadable or thresholds invalid | `unavailable` | `failed` | `failed` |
| Internal arithmetic error (caught) | `unavailable` | `failed` | `failed` |
| Injected fault (`affordability_analysis`) | `unavailable` | `failed` | `failed` |
| Injected timeout (`affordability_analysis:timeout`) | `unavailable` | `timeout` | `timeout` |

`branch_status` is `ok` for insufficient inputs because the node did run
correctly. `merge_evidence` then treats an `unavailable` payload as not usable
and downgrades the branch.

## 5. Worked example

Applicant fixture: principal 500 000, tenure 36 months, existing debt 8 000,
income 85 000, policy rate 0.12 (illustrative).

```
r        = 0.12 / 12 = 0.01
(1+r)^36 = 1.4307687836...
EMI      = 500000 * 0.01 * 1.4307687836 / 0.4307687836 = 16 607.1549... -> 16 607.15
Obligation = 8 000 + 16 607.15 = 24 607.15
DTI      = 24 607.15 / 85 000 = 0.2895        -> pass (<= 0.35)
Disposable = 85 000 - 24 607.15 = 60 392.85
```

These are the values asserted in `tests/test_affordability.py`.

Zero-rate check: principal 36 000, tenure 36, rate 0 gives `EMI = 1 000.00`.

## 6. Policy keys read

| Key | Type in YAML | Purpose |
|---|---|---|
| `pricing.nominal_annual_rate` | quoted string, e.g. `"0.12"` | annual rate for section 2.1 |
| `dti.pass_max` | quoted string, e.g. `"0.35"` | upper bound of `pass` |
| `dti.marginal_max` | quoted string, e.g. `"0.45"` | upper bound of `marginal` |

Values must be quoted strings. A bare YAML float is rejected by `Policy.d()`,
and the node then reports `failed` rather than computing with binary rounding.

## 7. Privacy

Reasons carry the DTI ratio and thresholds, which are placed in state. The
trace detail carries the status and the income-source label only. Applicant
amounts never appear in logs (`tests/test_affordability.py::test_trace_detail_carries_no_applicant_figures`).

## Open dependencies

1. **Product rate card (blocking for production use).** The repository has no
   product rate card. The instalment uses `pricing.nominal_annual_rate`, which
   `policy/policy.yaml` describes as an illustrative placeholder. Every result
   carries the reason `RATE_SOURCE_NOTE` so the placeholder is never presented
   as a product rate. Replace the value, or the lookup, once the rate card is supplied.
2. **P5 sign-off.** The risk scorer uses `dti_ratio` directly. P5 must confirm
   the definition in section 2.3 and the classification boundaries in section 2.5.
3. **Income fallback.** The fallback to declared income (section 4.1) matches the
   stub's contract. P1 and P2 should confirm that declared income is acceptable
   when extraction produces nothing.
