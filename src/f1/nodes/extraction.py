"""
Vector F1 - P2: document extraction node.
=========================================

OWNER: P2.  REPLACES: ``f1.nodes.stubs.extract_documents``.

Reads the synthetic supporting PDFs for an application and derives the
normalised financials that P3 (affordability) consumes:

    extracted_income, income_confidence, bank_summary, extraction_status

Design rules (see docs/integration_guide.md):
    * the state holds document REFERENCES only; the bytes are read from
      ``data/synthetic/documents/<doc_id>.pdf`` inside this node
    * a figure that cannot be read is ``None``, never zero
    * the declared income on the application is used only to cross-check
      the extracted figure, never as a substitute for it
    * returns a partial state update and never raises

Owned state keys (see ``NODE_OWNED_KEYS``):
    extracted_income, income_confidence, bank_summary, extraction_status
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Optional

from f1.nodes._common import audit, injected_failure
from f1.policy import load_policy
from f1.state import BankSummary, DocumentRef, LoanState

NODE = "extract_documents"

CENT = Decimal("0.01")
RATIO = Decimal("0.0001")

#: One synthetic PDF per document, named ``<doc_id>.pdf``.
DOCUMENTS_DIR = Path(__file__).resolve().parents[3] / "data" / "synthetic" / "documents"

# ---------------------------------------------------------------------------
# Confidence model. EDUCATIONAL ASSUMPTIONS - not calibrated on real data.
# The total is capped at 1.0. The default configuration reaches exactly 0.70
# only when the income proof is parsed and matches the declared income, and
# the bank statement has at least MIN_BANK_PAGES pages.
# ---------------------------------------------------------------------------
W_INCOME_PARSED = Decimal("0.40")
W_INCOME_MATCHES_DECLARED = Decimal("0.30")
W_BANK_PARSED = Decimal("0.30")
MIN_BANK_PAGES = 3
THIN_BANK_CAP = Decimal("0.65")

MATCH_TOLERANCE = Decimal("0.10")  # extracted vs declared, +/- 10 %

# ---------------------------------------------------------------------------
# Text patterns. Amounts are plain numbers, optionally with thousands commas.
# Adjust these to match the wording used in the synthetic PDFs.
# ---------------------------------------------------------------------------
_AMOUNT = r"([0-9][0-9,]*(?:\.[0-9]{1,2})?)"

INCOME_PATTERN = re.compile(
    r"(?i)monthly\s+(?:net\s+|gross\s+)?income\s*[:\-]?\s*" + _AMOUNT
)
CREDITS_PATTERN = re.compile(
    r"(?i)average\s+monthly\s+credits?\s*[:\-]?\s*" + _AMOUNT
)
DEBITS_PATTERN = re.compile(
    r"(?i)average\s+monthly\s+debits?\s*[:\-]?\s*" + _AMOUNT
)
MINIMUM_BALANCE_PATTERN = re.compile(
    r"(?i)minimum\s+balance\s*[:\-]?\s*" + _AMOUNT
)
BOUNCED_PATTERN = re.compile(r"(?i)bounced\s+payments?\s*[:\-]?\s*(\d+)")
MONTHS_PATTERN = re.compile(r"(?i)(\d+)\s+months?\b")


def _to_decimal(raw: str) -> Optional[Decimal]:
    """Parse a text amount into ``Decimal``. Never returns a float."""
    try:
        return Decimal(raw.replace(",", ""))
    except InvalidOperation:
        return None


def _search_amount(pattern: re.Pattern[str], text: str) -> Optional[Decimal]:
    match = pattern.search(text)
    return _to_decimal(match.group(1)) if match else None


def parse_income(text: str) -> Optional[Decimal]:
    """Monthly income stated on an income proof, or ``None`` if not found."""
    return _search_amount(INCOME_PATTERN, text)


def parse_bank_statement(text: str) -> dict[str, Any]:
    """Figures read from a bank statement. Any figure not found is ``None``."""
    bounced = BOUNCED_PATTERN.search(text)
    months = MONTHS_PATTERN.search(text)
    return {
        "credits": _search_amount(CREDITS_PATTERN, text),
        "debits": _search_amount(DEBITS_PATTERN, text),
        "minimum_balance": _search_amount(MINIMUM_BALANCE_PATTERN, text),
        "bounced": int(bounced.group(1)) if bounced else None,
        "months": int(months.group(1)) if months else None,
    }


def _matches_declared(extracted: Decimal, declared: Decimal) -> bool:
    if declared <= 0:
        return False
    return abs(extracted - declared) <= declared * MATCH_TOLERANCE


def _present(documents: list[DocumentRef], doc_type: str) -> Optional[DocumentRef]:
    """The first present document of ``doc_type`` that has at least one page."""
    for doc in documents:
        if doc.doc_type == doc_type and doc.present and doc.pages >= 1:
            return doc
    return None


def _read_text(doc: DocumentRef) -> Optional[str]:
    """Text of the document's PDF, or ``None`` if it cannot be read.

    Never raises. The PDF library is imported here so that the module stays
    importable even when pdfplumber is not installed.
    """
    path = DOCUMENTS_DIR / f"{doc.doc_id}.pdf"
    if not path.is_file():
        return None
    try:
        import pdfplumber  # imported lazily; see requirements.txt

        with pdfplumber.open(path) as pdf:
            return "\n".join((page.extract_text() or "") for page in pdf.pages)
    except Exception:  # noqa: BLE001 - failures are reported as state
        return None


def extract_documents(state: LoanState) -> dict[str, Any]:
    """Derive normalised financials from the supporting documents.

    Reads : ``applicant``, ``documents``
    Writes: ``extracted_income``, ``income_confidence``, ``bank_summary``,
            ``extraction_status``
    """
    # 1. Failure-injection hook, used by the failure-path tests.
    failure = injected_failure(state, NODE)
    if failure:
        return {
            **audit(state, NODE, failure, "injected extraction failure"),
            "extracted_income": None,
            "income_confidence": None,
            "bank_summary": None,
            "extraction_status": "failed",
        }

    applicant = state.get("applicant")
    documents: list[DocumentRef] = list(state.get("documents") or [])
    declared = applicant.declared_monthly_income if applicant else None
    min_confidence = load_policy().d("extraction", "min_confidence")

    confidence = Decimal("0")

    # 2. Income: parse the income proof. Missing stays None.
    extracted_income: Optional[Decimal] = None
    income_doc = _present(documents, "income_proof")
    income_text = _read_text(income_doc) if income_doc else None
    if income_text is not None:
        extracted_income = parse_income(income_text)
    if extracted_income is not None:
        confidence += W_INCOME_PARSED
        if declared is not None and _matches_declared(extracted_income, declared):
            confidence += W_INCOME_MATCHES_DECLARED
        extracted_income = extracted_income.quantize(CENT)

    # 3. Bank statement: parse the summary figures.
    bank_summary: Optional[BankSummary] = None
    bank_doc = _present(documents, "bank_statement")
    bank_text = _read_text(bank_doc) if bank_doc else None
    if bank_text is not None:
        fields = parse_bank_statement(bank_text)
        if fields["credits"] is not None or fields["debits"] is not None:
            bank_summary = BankSummary(
                months_covered=fields["months"] or 0,
                average_monthly_credit=(
                    fields["credits"].quantize(CENT) if fields["credits"] is not None else None
                ),
                average_monthly_debit=(
                    fields["debits"].quantize(CENT) if fields["debits"] is not None else None
                ),
                minimum_balance=(
                    fields["minimum_balance"].quantize(CENT)
                    if fields["minimum_balance"] is not None else None
                ),
                bounced_payments=fields["bounced"] or 0,
            )
            confidence += W_BANK_PARSED
            if bank_doc.pages < MIN_BANK_PAGES:     
       
                 confidence = min(confidence, THIN_BANK_CAP)

    # 4. Status. Same order as before: income first, then confidence, then bank.
    if extracted_income is None:
        status = "failed"
    elif confidence < min_confidence:
        status = "low_confidence"
    elif bank_summary is None:
        status = "partial"
    else:
        status = "complete"

    # Confidence is reported as None when no income was extracted, so that
    # no figure is ever presented as evidence without a value behind it.
    return {
        **audit(state, NODE, "ok", f"status={status} confidence={confidence}"),
        "extracted_income": extracted_income,
        "income_confidence": confidence if extracted_income is not None else None,
        "bank_summary": bank_summary,
        "extraction_status": status,
    }


__all__ = [
    "DOCUMENTS_DIR",
    "extract_documents",
    "parse_bank_statement",
    "parse_income",
]
