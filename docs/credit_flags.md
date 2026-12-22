# Credit-History Flags — P4

**Owner:** P4 · **Module:** `src/f1/nodes/credit_history.py` · **Tests:** `tests/test_credit.py`

> Educational prototype. Every weight and threshold here is an invented assumption, not a bureau score or real lending policy. The flags describe the synthetic `credit_profile` attached to each fixture.

## Scale

- `credit_points` is an integer **0–100, higher is better**. Start at 100, deduct per indicator, clamp to 0–100, then truncate to an integer.
- `status` is banded from `policy/policy.yaml` → `credit`:
  - `clean` when points ≥ `clean_min` (80)
  - `minor_adverse` when points ≥ `minor_adverse_min` (60)
  - `adverse` otherwise
- `unavailable` when no credit profile was supplied. No points are assigned and no zero is substituted.

## Inputs read

Only `applicant.credit_profile`. Nothing else in state affects this branch.

| Field | Type | Meaning |
|---|---|---|
| `late_payments_12m` | int ≥ 0 | Late payments in the last 12 months |
| `defaults_total` | int ≥ 0 | Recorded defaults |
| `utilisation_pct` | Decimal 0–100 | Revolving credit utilisation, in percent |
| `enquiries_6m` | int ≥ 0 | Credit enquiries in the last 6 months |
| `oldest_account_months` | int ≥ 0 | Age of the oldest account, in months |

## Point deductions

| Indicator | Deduction |
|---|---|
| Each late payment | 8 points |
| Each default | 30 points |
| Utilisation above 30% | ½ point per percentage point above 30 |
| Each enquiry in 6 months | 3 points |

## Flag catalogue

| Code | Raised when | Changes score? | Reason text |
|---|---|---|---|
| `late_payments` | `late_payments_12m` > 0 | Yes, 8 per payment | "N late payment(s) in the last 12 months" |
| `defaults` | `defaults_total` > 0 | Yes, 30 per default | "N recorded default(s)" |
| `high_utilisation` | `utilisation_pct` > 30 | Yes, ½ per point above 30 | "revolving utilisation is X%" |
| `frequent_enquiries` | `enquiries_6m` ≥ 3 | Enquiries are penalised from 1 upward; the flag itself adds no points | "N credit enquiries in the last 6 months" |
| `thin_file` | `oldest_account_months` < 12 | No | "credit file is shorter than 12 months" |

When no flag is raised, the single reason is "no adverse credit indicators found in the synthetic profile".

## Rules for changing this catalogue

1. Add the new code to `FLAG_CODES` in `credit_history.py` and document it in the table above, in the same change.
2. Any change to a point weight changes scores and can change routes. Re-run `pytest` and `scripts/run_demo.py`, and note the change in `docs/decisions.md`.
3. Flags must depend only on the credit profile. A flag that reads name, employment, income or any other branch is a fairness defect. `tests/test_credit.py` enforces this for the fields it covers.
4. Do not add protected characteristics (age, gender, religion, ethnicity, marital status, location) as inputs or flags. The schema does not carry them and this module must not look for them.
