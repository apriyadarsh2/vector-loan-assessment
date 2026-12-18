"""
Vector F1 - Synthetic fixture loader.
=====================================

OWNER: P1 (loader) / shared (the JSON contents).

Loads ``data/synthetic/applications.json`` into validated Pydantic objects.

>>> EVERY APPLICANT IN THIS DATASET IS INVENTED. <<<
No real person, bank, lender or credit bureau is represented, and no real
financial data is used anywhere in this project.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from f1.state import Applicant, DocumentRef

DEFAULT_FIXTURE_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "synthetic" / "applications.json"
)
FIXTURE_PATH_ENV = "F1_FIXTURE_PATH"


@dataclass(frozen=True)
class Scenario:
    """One synthetic end-to-end test case."""

    key: str
    description: str
    applicant: Applicant
    documents: list[DocumentRef]
    failure_injection: list[str]
    expected_band: Optional[str]
    expected_route: Optional[str]


def _resolve(path: str | os.PathLike[str] | None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get(FIXTURE_PATH_ENV)
    return Path(env) if env else DEFAULT_FIXTURE_PATH


def load_scenarios(path: str | os.PathLike[str] | None = None) -> dict[str, Scenario]:
    """Return ``{key: Scenario}`` for every scenario in the dataset."""
    resolved = _resolve(path)
    if not resolved.is_file():
        raise FileNotFoundError(f"synthetic fixture file not found: {resolved}")
    with resolved.open("r", encoding="utf-8") as fh:
        raw: dict[str, Any] = json.load(fh)

    scenarios: dict[str, Scenario] = {}
    for item in raw["scenarios"]:
        scenarios[item["key"]] = Scenario(
            key=item["key"],
            description=item["description"],
            # Pydantic validates here, so a malformed fixture fails at load
            # time rather than halfway through a graph run.
            applicant=Applicant.model_validate(item["applicant"]),
            documents=[DocumentRef.model_validate(d) for d in item["documents"]],
            failure_injection=list(item.get("failure_injection") or []),
            expected_band=item.get("expected_band"),
            expected_route=item.get("expected_route"),
        )
    return scenarios


def get_scenario(key: str, path: str | os.PathLike[str] | None = None) -> Scenario:
    """Fetch a single scenario by key."""
    scenarios = load_scenarios(path)
    if key not in scenarios:
        raise KeyError(f"unknown scenario {key!r}; available: {sorted(scenarios)}")
    return scenarios[key]


__all__ = [
    "DEFAULT_FIXTURE_PATH", "FIXTURE_PATH_ENV", "Scenario", "get_scenario",
    "load_scenarios",
]
