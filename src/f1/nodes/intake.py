"""
Vector F1 - P2: intake validation node.
=======================================

OWNER: P2.  REPLACES: ``f1.nodes.stubs.validate_intake``.

Checks that the application carries every mandatory applicant field and
every mandatory supporting document. It only reads the applicant and the
document references; it never reads or writes financial figures.

Owned state keys (see ``NODE_OWNED_KEYS``):
    intake_valid, missing_fields, missing_documents, intake_errors

Contract (see docs/integration_guide.md):
    * returns a partial state update, never the whole state
    * never raises - failures are reported as state
    * a missing value is reported as missing, never defaulted to zero
    * honours the ``injected_failure`` test hook
"""

from __future__ import annotations

from typing import Any

from f1.nodes._common import audit, injected_failure
from f1.state import MANDATORY_DOCUMENTS, DocumentRef, LoanState

NODE = "validate_intake"

#: Applicant fields that must be supplied. Each is checked for ``None``.
#: ``declared_monthly_income`` and ``existing_monthly_debt`` are required
#: because affordability cannot be computed without them.
REQUIRED_APPLICANT_FIELDS: tuple[str, ...] = (
    "declared_monthly_income",
    "existing_monthly_debt",
    "credit_profile",
)


def _usable_document_types(documents: list[DocumentRef]) -> set[str]:
    """Document types that are actually supplied.

    A document counts only if it is marked present AND has at least one
    page. A zero-page reference is an empty file and cannot support
    extraction, so it is treated as missing.
    """
    return {d.doc_type for d in documents if d.present and d.pages >= 1}


def validate_intake(state: LoanState) -> dict[str, Any]:
    """Validate mandatory applicant fields and mandatory documents.

    Reads : ``applicant``, ``documents``
    Writes: ``intake_valid``, ``missing_fields``, ``missing_documents``,
            ``intake_errors``
    """
    # 1. Failure-injection hook, used by the failure-path tests.
    failure = injected_failure(state, NODE)
    if failure:
        return {
            **audit(state, NODE, failure, "injected intake failure"),
            "intake_valid": False,
            "missing_fields": [],
            "missing_documents": [],
            "intake_errors": [f"intake validation {failure} (injected for testing)"],
        }

    # 2. No applicant at all: nothing else can be checked.
    applicant = state.get("applicant")
    if applicant is None:
        return {
            **audit(state, NODE, "failed", "no applicant on state"),
            "intake_valid": False,
            "missing_fields": ["applicant"],
            "missing_documents": list(MANDATORY_DOCUMENTS),
            "intake_errors": ["no applicant payload supplied to the graph"],
        }

    # 3. Mandatory applicant fields. A missing value stays missing.
    missing_fields: list[str] = []
    if applicant.declared_monthly_income is None:
        missing_fields.append("declared_monthly_income")
    if applicant.existing_monthly_debt is None:
        missing_fields.append("existing_monthly_debt")
    if applicant.credit_profile is None:
        missing_fields.append("credit_profile")

    # 4. Mandatory documents, in the order defined by MANDATORY_DOCUMENTS.
    documents: list[DocumentRef] = list(state.get("documents") or [])
    supplied = _usable_document_types(documents)
    missing_documents = [doc for doc in MANDATORY_DOCUMENTS if doc not in supplied]

    # 5. Human-readable errors for the audit trail and the applicant.
    errors: list[str] = []
    if missing_fields:
        errors.append(
            "mandatory application fields are missing: " + ", ".join(missing_fields)
        )
    if missing_documents:
        errors.append(
            "mandatory documents are missing: " + ", ".join(missing_documents)
        )

    # 6. Fail closed: valid only when nothing is missing.
    valid = not missing_fields and not missing_documents

    return {
        **audit(
            state,
            NODE,
            "ok",
            f"valid={valid} missing_fields={len(missing_fields)} "
            f"missing_documents={len(missing_documents)}",
        ),
        "intake_valid": valid,
        "missing_fields": missing_fields,
        "missing_documents": missing_documents,
        "intake_errors": errors,
    }


__all__ = ["REQUIRED_APPLICANT_FIELDS", "validate_intake"]
