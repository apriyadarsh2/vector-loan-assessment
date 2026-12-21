"""Generate synthetic supporting PDFs from data/synthetic/applications.json.

Pure Python, no third-party packages. Every file is labelled synthetic.
"""
import json
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(sys.argv[1])
OUT = ROOT / "data" / "synthetic" / "documents"
OUT.mkdir(parents=True, exist_ok=True)


def esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def content_stream(lines):
    ops = ["BT", "/F1 11 Tf", "14 TL", "72 740 Td"]
    for line in lines:
        ops.append(f"({esc(line)}) Tj T*")
    ops.append("ET")
    return "\n".join(ops).encode("latin-1")


def write_pdf(path: Path, pages):
    n = len(pages)
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n))
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, lines in enumerate(pages):
        body = content_stream(lines)
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>".encode()
        )
        objs.append(f"<< /Length {len(body)} >>\nstream\n".encode() + body + b"\nendstream")

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for num, obj in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{num} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_at}\n%%EOF\n").encode()
    path.write_bytes(bytes(out))


def money(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")), ",.2f") + " INR"


data = json.loads((ROOT / "data/synthetic/applications.json").read_text(encoding="utf-8"))
count = 0
for s in data["scenarios"]:
    app = s["applicant"]
    income = Decimal(app["declared_monthly_income"])
    debt = Decimal(app["existing_monthly_debt"])
    for doc in s["documents"]:
        if not doc["present"]:
            continue
        doc_id, doc_type, pages_n = doc["doc_id"], doc["doc_type"], doc["pages"]
        banner = "SYNTHETIC DOCUMENT - NOT A REAL RECORD"
        header = [banner, f"Applicant ID: {app['applicant_id']}",
                  f"Document reference: {doc_id}", ""]
        pages = []
        if doc_type == "identity_proof":
            p1 = header + ["SYNTHETIC IDENTITY PROOF",
                           f"Name: {app['full_name']}",
                           "Identity number: SYN-" + app["applicant_id"]]
            pages.append(p1)
        elif doc_type == "income_proof":
            p1 = header + ["SYNTHETIC INCOME PROOF",
                           f"Employment type: {app['employment_type']}",
                           f"Monthly net income: {money(income)}"]
            pages.append(p1)
            for k in range(2, pages_n + 1):
                pages.append([banner, f"Income proof - page {k} of {pages_n}",
                              f"Salary credited: {money(income)}"])
        elif doc_type == "bank_statement":
            months = pages_n
            label = "month" if months == 1 else "months"
            p1 = header + ["SYNTHETIC BANK STATEMENT",
                           f"Statement period: {months} {label}",
                           f"Average monthly credits: {money(income)}",
                           f"Average monthly debits: {money(income * Decimal('0.55'))}",
                           f"Minimum balance: {money(Decimal('42500'))}",
                           "Bounced payments: 0"]
            pages.append(p1)
            for k in range(2, pages_n + 1):
                pages.append([banner, f"Transaction listing - page {k} of {pages_n}"])
        else:
            raise SystemExit(f"unknown doc_type {doc_type}")
        write_pdf(OUT / f"{doc_id}.pdf", pages)
        count += 1
        print(f"wrote {doc_id}.pdf  ({doc_type}, {len(pages)} page(s))")
print(f"total: {count} PDF files in {OUT}")
