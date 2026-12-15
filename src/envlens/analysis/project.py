"""Project file walking and first-party module resolution (FR-PY-012, FR-PY-020, X-41)."""

from __future__ import annotations

import fnmatch
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Set, Tuple

from ..discovery.workspace import SKIP_DIRS

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class GitIgnore:
    """A small .gitignore matcher (root file only; negation and dir patterns supported)."""

    def __init__(self, root: str) -> None:
        self.rules: List[Tuple[str, bool, bool]] = []  # (pattern, negate, dir_only)
        try:
            with open(os.path.join(root, ".gitignore"), encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.rstrip("\n").strip()
                    if not line or line.startswith("#"):
                        continue
                    negate = line.startswith("!")
                    if negate:
                        line = line[1:]
                    dir_only = line.endswith("/")
                    self.rules.append((line.strip("/"), negate, dir_only))
        except OSError:
            pass

    def ignored(self, rel: str, is_dir: bool) -> bool:
        rel = rel.replace("\\", "/")
        name = rel.rsplit("/", 1)[-1]
        result = False
        for pattern, negate, dir_only in self.rules:
            if dir_only and not is_dir:
                continue
            target = rel if "/" in pattern else name
            if fnmatch.fnmatch(target, pattern) or fnmatch.fnmatch(rel, pattern + "/*"):
                result = not negate
        return result


@dataclass
class ProjectFiles:
    py_files: List[str] = field(default_factory=list)
    notebooks: List[str] = field(default_factory=list)
    total_found: int = 0
    truncated: bool = False


def walk_project(
    root: str, excludes: List[str], max_files: int = 5000, venv_prefixes: Tuple[str, ...] = ()
) -> ProjectFiles:
    """Deterministic (sorted) walk respecting .gitignore, excludes and the file cap."""
    result = ProjectFiles()
    gitignore = GitIgnore(root)
    visited: Set[str] = set()
    venvs = {os.path.normcase(os.path.realpath(p)) for p in venv_prefixes}
    stack = [root]
    collected: List[str] = []
    while stack:
        directory = stack.pop()
        real = os.path.normcase(os.path.realpath(directory))
        if real in visited or real in venvs:
            continue
        visited.add(real)
        try:
            entries = sorted(os.scandir(directory), key=lambda e: e.name, reverse=True)
        except OSError:
            continue
        for entry in entries:
            rel = os.path.relpath(entry.path, root).replace("\\", "/")
            try:
                is_dir = entry.is_dir()
            except OSError:
                continue
            if any(fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(rel + "/", p) for p in excludes):
                continue
            if is_dir:
                if entry.name in SKIP_DIRS or gitignore.ignored(rel, True):
                    continue
                if os.path.isfile(os.path.join(entry.path, "pyvenv.cfg")) or os.path.isdir(
                    os.path.join(entry.path, "conda-meta")
                ):
                    continue
                stack.append(entry.path)
            elif entry.name.endswith((".py", ".ipynb")) and not gitignore.ignored(rel, False):
                collected.append(entry.path)
    collected.sort(key=lambda p: os.path.relpath(p, root).replace("\\", "/"))
    result.total_found = len(collected)
    if len(collected) > max_files:
        result.truncated = True
        collected = collected[:max_files]
    for path in collected:
        (result.notebooks if path.endswith(".ipynb") else result.py_files).append(path)
    return result


def _module_names_in(directory: str, regular_only: bool = False) -> Dict[str, str]:
    """Top-level importable names defined in ``directory`` -> path.

    With ``regular_only``, namespace directories (no ``__init__.py``) are left out: the import
    system keeps searching past them, so they can never shadow another module.
    """
    names: Dict[str, str] = {}
    try:
        entries = sorted(os.listdir(directory))
    except OSError:
        return names
    for entry in entries:
        path = os.path.join(directory, entry)
        if entry.endswith(".py") and entry != "__init__.py":
            stem = entry[:-3]
            if _IDENT.match(stem):
                names[stem] = path
        elif os.path.isdir(path) and _IDENT.match(entry) and entry not in SKIP_DIRS:
            if os.path.isfile(os.path.join(path, "__init__.py")):
                names[entry] = path
            elif not regular_only and _has_python(path):
                names[entry] = path
    return names


def _has_python(directory: str) -> bool:
    try:
        return any(e.endswith(".py") for e in os.listdir(directory))
    except OSError:
        return False


@dataclass
class FirstParty:
    """First-party module names and where they are defined."""

    roots: Dict[str, Dict[str, str]] = field(default_factory=dict)  # search dir -> {name: path}

    def names_for(self, file_dir: str) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for names in self.roots.values():
            out.update(names)
        out.update(_module_names_in(file_dir))  # the script's own folder is sys.path[0]
        return out

    def shadowing_names(self, file_dirs: List[str]) -> Dict[str, str]:
        """Names that can hide another module (EL304): regular modules/packages at the import roots,
        plus those in the folder of each *script*. A folder that is itself a package is never on
        sys.path (its files are imported as ``pkg.mod``), so its contents cannot shadow anything."""
        out: Dict[str, str] = {}
        for directory in self.roots:
            out.update(_module_names_in(directory, regular_only=True))
        for file_dir in sorted(set(file_dirs)):
            if not os.path.isfile(os.path.join(file_dir, "__init__.py")):
                for name, path in _module_names_in(file_dir, regular_only=True).items():
                    out.setdefault(name, path)
        return out

    def all_names(self) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for names in self.roots.values():
            out.update(names)
        return out


def first_party(root: str, extra_paths: List[str]) -> FirstParty:
    fp = FirstParty()
    search = [root]
    if os.path.isdir(os.path.join(root, "src")):
        search.append(os.path.join(root, "src"))
    for extra in extra_paths:
        search.append(extra if os.path.isabs(extra) else os.path.join(root, extra))
    for directory in search:
        if os.path.isdir(directory):
            fp.roots[directory] = _module_names_in(directory)
    return fp
