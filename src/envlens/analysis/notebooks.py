"""Notebook (.ipynb) source extraction (FR-NB-004, FR-NB-005, X-32)."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .imports import FileImports, extract_imports

MAX_NOTEBOOK_BYTES = 50 * 1024 * 1024
_NON_PYTHON_CELL_MAGICS = re.compile(r"^%%(?!python\b|time\b|timeit\b|capture\b|prun\b)\w+")
_PIP_LINE = re.compile(r"^\s*(!|%)\s*(pip3?|python\s+-m\s+pip)\s+install\b")


@dataclass
class PipCell:
    cell_index: int
    line: int
    kind: str  # "!" or "%"
    text: str


@dataclass
class CellImports:
    cell_index: int
    imports: FileImports
    ignored: bool = False


@dataclass
class Notebook:
    path: str
    metadata: Dict[str, Any] = field(default_factory=dict)
    cells: List[CellImports] = field(default_factory=list)
    pip_lines: List[PipCell] = field(default_factory=list)
    error: Optional[str] = None
    language: str = "python"

    @property
    def kernel_name(self) -> str:
        ks = self.metadata.get("kernelspec") or {}
        return str(ks.get("name", "")) if isinstance(ks, dict) else ""

    @property
    def kernel_display(self) -> str:
        ks = self.metadata.get("kernelspec") or {}
        return str(ks.get("display_name", "")) if isinstance(ks, dict) else ""


def _cell_source(cell: Dict[str, Any]) -> str:
    src = cell.get("source", "")
    return "".join(src) if isinstance(src, list) else str(src)


def _neutralise_magics(source: str) -> str:
    """Blank out IPython magics/shell lines, preserving line numbers."""
    out = []
    for line in source.split("\n"):
        stripped = line.lstrip()
        if stripped.startswith(("%", "!", "?")) or stripped.endswith("?") and not stripped.startswith("#"):
            out.append("")
        else:
            out.append(line)
    return "\n".join(out)


def load_notebook(path: str) -> Notebook:
    nb = Notebook(path=path)
    try:
        if os.path.getsize(path) > MAX_NOTEBOOK_BYTES:
            nb.error = "notebook larger than 50 MB"
            return nb
        with open(path, "rb") as fh:
            data = json.loads(fh.read().decode("utf-8", errors="replace"))
    except (OSError, ValueError) as exc:
        nb.error = "invalid notebook JSON: %s" % exc
        return nb
    if not isinstance(data, dict) or not isinstance(data.get("cells", []), list):
        nb.error = "not a Jupyter notebook (no cells list)"
        return nb
    meta = data.get("metadata")
    nb.metadata = meta if isinstance(meta, dict) else {}
    ks_raw = nb.metadata.get("kernelspec")
    ks: Dict[str, Any] = ks_raw if isinstance(ks_raw, dict) else {}
    lang_raw = nb.metadata.get("language_info")
    lang: Dict[str, Any] = lang_raw if isinstance(lang_raw, dict) else {}
    nb.language = str(ks.get("language") or lang.get("name") or "python").lower()
    if nb.language != "python":
        return nb
    for index, cell in enumerate(data.get("cells", [])):
        if not isinstance(cell, dict) or cell.get("cell_type") != "code":
            continue
        source = _cell_source(cell)  # outputs are never parsed
        tags = (cell.get("metadata") or {}).get("tags") or []
        first = source.lstrip().split("\n", 1)[0]
        if _NON_PYTHON_CELL_MAGICS.match(first):
            continue
        for number, line in enumerate(source.split("\n"), start=1):
            match = _PIP_LINE.match(line)
            if match:
                nb.pip_lines.append(PipCell(index, number, match.group(1), line.strip()))
        imports = extract_imports(_neutralise_magics(source), "%s#cell%d" % (path, index))
        nb.cells.append(CellImports(index, imports, ignored="envlens-ignore" in tags))
    return nb
