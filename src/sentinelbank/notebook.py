"""
Run a Fabric notebook (Git format, notebook-content.py) locally (ADR-009).

Code cells run in order in one namespace. Lines starting with % (magics such
as %pip) are skipped. After the cell whose first line is `# Parameters`, the
given overrides replace those variables, as a pipeline would.

    run_notebook(Path("fabric/notebooks/02_silver_transform.Notebook"), {"LAKEHOUSE_ROOT": "data/lakehouse"})
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

MARKER = re.compile(r"^# (CELL|MARKDOWN|METADATA) \*{20}$")
CONTENT = "notebook-content.py"


def parse_cells(text: str) -> list[tuple[str, str]]:
    """[(kind, source)] for the CELL and MARKDOWN blocks; METADATA is dropped."""
    lines = text.splitlines()
    if not lines or lines[0] != "# Fabric notebook source":
        raise ValueError("Not a Fabric notebook (first line must be '# Fabric notebook source')")
    cells: list[tuple[str, list[str]]] = []
    for line in lines[1:]:
        m = MARKER.match(line)
        if m:
            cells.append((m[1], []))
        elif cells:
            cells[-1][1].append(line)
    return [(kind, "\n".join(body).strip("\n")) for kind, body in cells if kind != "METADATA"]


def run_notebook(folder: Path, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Execute the code cells; returns the notebook's final namespace."""
    overrides = dict(overrides or {})
    cells = [src for kind, src in parse_cells((Path(folder) / CONTENT).read_text(encoding="utf-8")) if kind == "CELL"]
    namespace: dict[str, Any] = {"__name__": "__notebook__"}
    applied = False
    for number, source in enumerate(cells, 1):
        code = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith("%"))
        exec(compile(code, f"{Path(folder).name} cell {number}", "exec"), namespace)
        if source.startswith("# Parameters"):
            unknown = sorted(set(overrides) - set(namespace))
            if unknown:
                raise ValueError(f"Not parameters of {Path(folder).name}: {unknown}")
            namespace.update(overrides)
            applied = True
    if overrides and not applied:
        raise ValueError(f"{Path(folder).name} has no '# Parameters' cell")
    return namespace
