"""Long, beginner-level explanations (FR-EDU-002) with an ASCII "who runs what" map."""

from __future__ import annotations

import textwrap
from typing import Optional

from . import catalog
from .catalog import load_data

_MAP_NOTEBOOK = r"""
   Who runs what
   -------------
   your notebook  --->  kernel  --->  Python A   (packages here are visible)
   pip install    --------------->   Python B   (packages here are NOT visible
                                                  to the notebook)
   Fix: make the kernel and pip use the same Python.
"""

_MAP_SCRIPT = r"""
   Who runs what
   -------------
   Run button      --->  selected interpreter  --->  Python A
   terminal pip    --->  first python on PATH  --->  Python B
   Fix: select the project environment, or run pip with Python A's full path.
"""

_MAP_SHADOW = r"""
   Where Python looks for 'import random'
   --------------------------------------
   1. the folder of the script you ran   <-- your random.py is found here first
   2. the standard library               <-- the real 'random' never gets a chance
   3. site-packages
"""

_MAPS = {
    "EL101": _MAP_NOTEBOOK,
    "EL102": _MAP_NOTEBOOK,
    "EL105": _MAP_NOTEBOOK,
    "EL110": _MAP_SCRIPT,
    "EL112": _MAP_SCRIPT,
    "EL111": _MAP_SCRIPT,
    "EL301": _MAP_SCRIPT,
    "EL304": _MAP_SHADOW,
}


def explain(finding_id: str, width: int = 78) -> Optional[str]:
    finding_id = finding_id.upper().strip()
    entry = catalog.catalog().get(finding_id)
    if entry is None:
        rule = next((r for r in load_data("rulepack.json")["rules"] if r["id"] == finding_id), None)
        if rule is None:
            return None
        entry = {
            "title": rule["title"],
            "severity": rule["severity"],
            "explain": rule["explain"],
            "sign": rule.get("sign", ""),
            "long": "\n".join("Fix option: %s" % f["label"] for f in rule["fix"]),
        }
    parts = ["%s  %s" % (finding_id, entry["title"]), "Severity: %s" % entry.get("severity", "?"), ""]
    for para in (entry.get("explain", ""), entry.get("long", "")):
        for chunk in para.split("\n"):
            parts.append(textwrap.fill(chunk, width) if chunk else "")
        parts.append("")
    if entry.get("sign"):
        parts += ["How you'd notice:", "  " + entry["sign"], ""]
    if finding_id in _MAPS:
        parts.append(_MAPS[finding_id].strip("\n"))
        parts.append("")
    if entry.get("after"):
        parts += ["After fixing: " + entry["after"], ""]
    return "\n".join(parts).rstrip() + "\n"
