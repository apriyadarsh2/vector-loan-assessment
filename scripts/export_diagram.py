#!/usr/bin/env python3
"""
Generate the StateGraph diagram FROM the compiled LangGraph.

OWNER: P1.

The diagram is never drawn by hand, so it cannot drift from the code. CI runs
this with ``--check`` and fails the build if docs/stategraph.mmd is stale.

Usage::

    python scripts/export_diagram.py            # write the diagram
    python scripts/export_diagram.py --check    # fail if it is out of date
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from f1.graph import compile_graph, export_mermaid  # noqa: E402

MMD_PATH = ROOT / "docs" / "stategraph.mmd"
MD_PATH = ROOT / "docs" / "stategraph.md"

_HEADER = """<!--
GENERATED FILE - DO NOT EDIT BY HAND.
Produced by `python scripts/export_diagram.py` from the compiled LangGraph.
-->

# Vector F1 - StateGraph

Generated directly from the compiled graph, so it always matches the code.

```mermaid
"""

_FOOTER = """```

Legend: solid arrows are unconditional edges, dotted arrows are conditional
edges. `merge_evidence` is marked `defer = True`, which holds the fan-in until
both analysis branches have settled.
"""


def render() -> str:
    return export_mermaid(compile_graph()).strip() + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="exit non-zero if the committed diagram is stale")
    args = parser.parse_args()

    mermaid = render()
    markdown = _HEADER + mermaid + _FOOTER

    if args.check:
        stale = []
        if not MMD_PATH.is_file() or MMD_PATH.read_text(encoding="utf-8") != mermaid:
            stale.append(str(MMD_PATH.relative_to(ROOT)))
        if not MD_PATH.is_file() or MD_PATH.read_text(encoding="utf-8") != markdown:
            stale.append(str(MD_PATH.relative_to(ROOT)))
        if stale:
            print("STALE DIAGRAM: " + ", ".join(stale), file=sys.stderr)
            print("Run: python scripts/export_diagram.py", file=sys.stderr)
            return 1
        print("diagram is up to date")
        return 0

    MMD_PATH.write_text(mermaid, encoding="utf-8")
    MD_PATH.write_text(markdown, encoding="utf-8")
    print(f"wrote {MMD_PATH.relative_to(ROOT)}")
    print(f"wrote {MD_PATH.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
