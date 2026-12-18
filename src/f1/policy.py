"""
Vector F1 - Policy loader.
==========================

OWNER: P1 (loader) / P5 (the YAML contents).

Keeping the loader in P1 and the values in ``policy/policy.yaml`` means P5 can
re-tune thresholds without touching Python, and the graph never hard-codes a
lending threshold.

All numeric thresholds that participate in money or ratio arithmetic are
returned as ``Decimal``. Floats are never produced by this module.
"""

from __future__ import annotations

import functools
import os
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

#: Default location, resolved relative to the repository root.
DEFAULT_POLICY_PATH = Path(__file__).resolve().parents[2] / "policy" / "policy.yaml"

#: Override for tests and for P5's tuning experiments.
POLICY_PATH_ENV = "F1_POLICY_PATH"


class PolicyError(RuntimeError):
    """Raised when the policy file is missing, unreadable or incomplete."""


_REQUIRED_TOP_LEVEL = (
    "policy_version", "risk_bands", "dti", "extraction", "credit",
    "pricing", "scoring", "routes", "branch_failure",
)


class Policy:
    """Read-only accessor over the policy document.

    Use the ``d(...)`` helper for any value that will take part in money or
    ratio arithmetic; it guarantees a ``Decimal``.
    """

    __slots__ = ("_raw", "_source")

    def __init__(self, raw: dict[str, Any], source: str) -> None:
        missing = [k for k in _REQUIRED_TOP_LEVEL if k not in raw]
        if missing:
            raise PolicyError(f"{source}: missing required section(s): {missing}")
        self._raw = raw
        self._source = source

    # -- plumbing ----------------------------------------------------------
    @property
    def source(self) -> str:
        return self._source

    @property
    def version(self) -> str:
        return str(self._raw["policy_version"])

    @property
    def disclaimer(self) -> str:
        return str(self._raw.get("disclaimer", "")).strip()

    def get(self, *path: str, default: Any = None) -> Any:
        """Fetch a nested value, e.g. ``policy.get("dti", "pass_max")``."""
        node: Any = self._raw
        for key in path:
            if not isinstance(node, dict) or key not in node:
                if default is not None:
                    return default
                raise PolicyError(
                    f"{self._source}: missing policy key {'.'.join(path)!r}"
                )
            node = node[key]
        return node

    def d(self, *path: str) -> Decimal:
        """Fetch a value as ``Decimal``. Rejects floats stored in the YAML."""
        value = self.get(*path)
        if isinstance(value, float):
            raise PolicyError(
                f"{self._source}: {'.'.join(path)} is a YAML float; quote it as a "
                f"string so it can be parsed as Decimal without binary rounding"
            )
        return Decimal(str(value))

    def i(self, *path: str) -> int:
        """Fetch a value as ``int``."""
        return int(self.get(*path))

    def s(self, *path: str) -> str:
        """Fetch a value as ``str``."""
        return str(self.get(*path))

    def as_dict(self) -> dict[str, Any]:
        """Defensive copy, for documentation and for the output package."""
        import copy

        return copy.deepcopy(self._raw)


def _resolve_path(path: str | os.PathLike[str] | None) -> Path:
    if path is not None:
        return Path(path)
    env = os.environ.get(POLICY_PATH_ENV)
    if env:
        return Path(env)
    return DEFAULT_POLICY_PATH


@functools.lru_cache(maxsize=8)
def _load_cached(resolved: str) -> Policy:
    p = Path(resolved)
    if not p.is_file():
        raise PolicyError(f"policy file not found: {p}")
    with p.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    if not isinstance(raw, dict):
        raise PolicyError(f"{p}: policy file must contain a YAML mapping")
    return Policy(raw, source=str(p))


def load_policy(path: str | os.PathLike[str] | None = None) -> Policy:
    """Load (and memoise) the policy document.

    Parameters
    ----------
    path:
        Explicit path. Otherwise ``$F1_POLICY_PATH``, otherwise the repo default.
    """
    return _load_cached(str(_resolve_path(path)))


def clear_policy_cache() -> None:
    """Drop the memoised policies. Used by tests that write a temp policy."""
    _load_cached.cache_clear()


__all__ = [
    "DEFAULT_POLICY_PATH", "POLICY_PATH_ENV", "Policy", "PolicyError",
    "clear_policy_cache", "load_policy",
]
