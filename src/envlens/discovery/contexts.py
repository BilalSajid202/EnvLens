"""Run-context resolution (§3.3): which interpreter runs which artefact.

The CLI resolves contexts from the filesystem and environment variables. The
editor passes the ones only it knows (RC-RUN, RC-NB, RC-TEST) as hints.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from ..models import Location
from ..paths import venv_python


@dataclass
class ContextHint:
    """An interpreter path assigned to a context, with provenance."""

    context: str
    python: Optional[str]
    source: str
    confidence: str = "certain"
    detail: str = ""
    location: Optional[Location] = None
    extra: Dict[str, str] = field(default_factory=dict)


def terminal_context(environ: Optional[Dict[str, str]] = None) -> Optional[ContextHint]:
    """RC-TERM: activated environment, else PATH lookup."""
    environ = dict(os.environ if environ is None else environ)
    if environ.get("VIRTUAL_ENV"):
        return ContextHint("RC-TERM", venv_python(environ["VIRTUAL_ENV"]), "VIRTUAL_ENV")
    if environ.get("CONDA_PREFIX"):
        return ContextHint("RC-TERM", venv_python(environ["CONDA_PREFIX"]), "CONDA_PREFIX")
    for name in ("python", "python3", "py"):
        exe = shutil.which(name, path=environ.get("PATH", ""))
        if exe:
            return ContextHint("RC-TERM", exe, "PATH (%s)" % name, confidence="likely")
    return None


def _strip_jsonc(text: str) -> str:
    """Remove // and /* */ comments and trailing commas (JSON with comments)."""
    out, i, in_str = [], 0, False
    while i < len(text):
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < len(text):
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
            out.append(ch)
        elif text.startswith("//", i):
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = len(text) if end == -1 else end + 2
            continue
        else:
            out.append(ch)
        i += 1
    return re.sub(r",(\s*[}\]])", r"\1", "".join(out))


def _substitute(value: str, root: str) -> str:
    value = value.replace("${workspaceFolder}", root).replace("${workspaceRoot}", root)
    value = re.sub(r"\$\{env:([^}]+)\}", lambda m: os.environ.get(m.group(1), ""), value)
    return os.path.expanduser(value)


def debug_contexts(root: str) -> List[ContextHint]:
    """RC-DBG: ``python`` fields in .vscode/launch.json (FR-PY-003)."""
    path = os.path.join(root, ".vscode", "launch.json")
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            text = fh.read(1024 * 1024)
        data = json.loads(_strip_jsonc(text))
    except (OSError, ValueError):
        return []
    hints = []
    for config in data.get("configurations", []) or []:
        if not isinstance(config, dict) or config.get("type") not in ("python", "debugpy"):
            continue
        python = config.get("python")
        if not isinstance(python, str) or not python or "${command:" in python:
            continue
        idx = text.find('"python"')
        line = text.count("\n", 0, idx) + 1 if idx >= 0 else 1
        resolved = _substitute(python, root)
        hints.append(
            ContextHint(
                "RC-DBG",
                resolved,
                "launch.json '%s'" % config.get("name", ""),
                location=Location(file=path, line=line),
                detail=python,
            )
        )
    return hints


def vscode_settings_interpreter(root: str) -> Optional[ContextHint]:
    path = os.path.join(root, ".vscode", "settings.json")
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            data = json.loads(_strip_jsonc(fh.read(1024 * 1024)))
    except (OSError, ValueError):
        return None
    for key in ("python.defaultInterpreterPath", "python.pythonPath"):
        value = data.get(key)
        if isinstance(value, str) and value:
            return ContextHint(
                "RC-RUN", _substitute(value, root), ".vscode/settings.json %s" % key, confidence="likely"
            )
    return None


def shebang_context(file_path: str, source: str) -> Optional[ContextHint]:
    """RC-SHEBANG (FR-PY-005). Returns the interpreter or a hint with python=None if unresolved."""
    first = source.split("\n", 1)[0].strip()
    if not first.startswith("#!"):
        return None
    parts = first[2:].strip().split()
    if not parts:
        return None
    exe = parts[0]
    if os.path.basename(exe) == "env":
        args = [p for p in parts[1:] if not p.startswith("-")]
        if not args:
            return None
        return ContextHint(
            "RC-SHEBANG",
            shutil.which(args[0]),
            "shebang (env %s)" % args[0],
            confidence="likely",
            detail=first,
            location=Location(file=file_path, line=1),
            extra={"env": "1"},
        )
    return ContextHint("RC-SHEBANG", exe, "shebang", detail=first, location=Location(file=file_path, line=1))


def notebook_kernel_hint(
    metadata: Dict[str, object], kernelspecs: Sequence[object]
) -> Tuple[Optional[ContextHint], str]:
    """RC-NB from notebook metadata → kernelspec lookup (A-02). Returns (hint, language)."""
    ks = metadata.get("kernelspec") if isinstance(metadata, dict) else None
    lang_info = metadata.get("language_info") if isinstance(metadata, dict) else None
    language = ""
    name = ""
    if isinstance(ks, dict):
        language = str(ks.get("language", ""))
        name = str(ks.get("name", ""))
    if not language and isinstance(lang_info, dict):
        language = str(lang_info.get("name", ""))
    for spec in kernelspecs:
        if getattr(spec, "name", "").lower() == name.lower() and name:
            return (
                ContextHint(
                    "RC-NB",
                    getattr(spec, "python", None),
                    "kernelspec '%s'" % name,
                    confidence="likely",
                    detail="kernel inferred from notebook metadata",
                ),
                language or getattr(spec, "language", ""),
            )
    return None, language
