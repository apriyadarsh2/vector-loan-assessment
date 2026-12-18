"""
Vector F1 - Structured execution logging.
=========================================

OWNER: P1.

Emits one structured line per node execution. Every line carries:

    synthetic applicant id, run id, node name, execution status, timestamp

PRIVACY RULE
    Financial values, names and document contents are NEVER logged. Only the
    synthetic applicant identifier is recorded, plus non-sensitive control
    data (status, duration, failure reason). A ``detail`` string is allowed
    but node authors must keep it free of applicant figures - this is
    asserted in ``tests/test_graph.py::test_logs_contain_no_financial_values``.

Set ``F1_LOG_FORMAT=json`` for machine-readable output (used by CI), or
leave unset for a readable console format.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timezone
from typing import Any, Optional

LOGGER_NAME = "f1"

#: Keys that are forbidden in a log record's structured payload.
FORBIDDEN_LOG_KEYS = frozenset({
    "full_name", "declared_monthly_income", "existing_monthly_debt",
    "requested_amount", "extracted_income", "monthly_repayment",
    "disposable_income", "bank_summary", "applicant", "documents",
})


def utc_now_iso() -> str:
    """Single source of truth for timestamps. UTC, ISO-8601, second precision."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": getattr(record, "f1_timestamp", utc_now_iso()),
            "level": record.levelname,
            "event": record.getMessage(),
        }
        for key in ("run_id", "applicant_id", "node", "status", "detail"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        return json.dumps(payload, separators=(",", ":"))


class _ConsoleFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        ts = getattr(record, "f1_timestamp", utc_now_iso())
        run_id = str(getattr(record, "run_id", "-"))[:8]
        parts = [
            ts,
            f"run={run_id}",
            f"applicant={getattr(record, 'applicant_id', '-')}",
            f"node={getattr(record, 'node', '-')}",
            f"status={getattr(record, 'status', '-')}",
            record.getMessage(),
        ]
        detail = getattr(record, "detail", None)
        if detail:
            parts.append(f"detail={detail!r}")
        return " | ".join(parts)


_configured = False


def configure_logging(level: int | str | None = None) -> logging.Logger:
    """Idempotently configure and return the ``f1`` logger."""
    global _configured
    logger = logging.getLogger(LOGGER_NAME)
    if _configured:
        return logger

    resolved = level or os.environ.get("F1_LOG_LEVEL", "INFO")
    logger.setLevel(resolved)
    handler = logging.StreamHandler(sys.stdout)
    if os.environ.get("F1_LOG_FORMAT", "").lower() == "json":
        handler.setFormatter(_JsonFormatter())
    else:
        handler.setFormatter(_ConsoleFormatter())
    logger.addHandler(handler)
    logger.propagate = False
    _configured = True
    return logger


def get_logger() -> logging.Logger:
    """Return the configured ``f1`` logger."""
    return configure_logging()


def log_node(
    node: str,
    status: str,
    run_id: str,
    applicant_id: str,
    *,
    timestamp: Optional[str] = None,
    detail: Optional[str] = None,
    level: int = logging.INFO,
) -> None:
    """Emit one node-execution record.

    Only non-sensitive control data is accepted. Do not pass financial values
    through ``detail``.
    """
    get_logger().log(
        level,
        "node_executed",
        extra={
            "run_id": run_id,
            "applicant_id": applicant_id,
            "node": node,
            "status": status,
            "detail": detail,
            "f1_timestamp": timestamp or utc_now_iso(),
        },
    )


__all__ = [
    "FORBIDDEN_LOG_KEYS", "LOGGER_NAME", "configure_logging", "get_logger",
    "log_node", "utc_now_iso",
]
