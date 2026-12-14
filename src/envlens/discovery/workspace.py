"""Workspace-level environment discovery (FR-DISC-001, -002, -004, -008, -009)."""

from __future__ import annotations

import base64
import fnmatch
import hashlib
import os
import re
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from ..paths import venv_python

SKIP_DIRS = {
    "node_modules",
    ".git",
    ".hg",
    ".svn",
    "site-packages",
    "__pycache__",
    ".tox",
    ".nox",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    "build",
}
VENV_NAMES = (".venv", "venv", "env", ".env")


@dataclass
class EnvCandidate:
    """An environment found for a workspace, with how it was found."""

    python: str
    prefix: str
    source: str  # e.g. ".venv folder", "uv.lock", "Poetry", "environment.yml"
    manager: str = "pip"
    name: str = ""
    priority: int = 50  # lower wins when choosing the project expectation


@dataclass
class WorkspaceEnvs:
    root: str
    candidates: List[EnvCandidate] = field(default_factory=list)
    managers: List[str] = field(default_factory=list)
    python_version_file: str = ""

    def project_env(self) -> Optional[EnvCandidate]:
        if not self.candidates:
            return None
        return sorted(self.candidates, key=lambda c: (c.priority, c.prefix))[0]


def _excluded(rel: str, excludes: List[str]) -> bool:
    rel = rel.replace("\\", "/")
    return any(fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(rel + "/", pat) for pat in excludes)


def find_venvs(root: str, max_depth: int = 2, excludes: Optional[List[str]] = None) -> List[EnvCandidate]:
    """Folders with ``pyvenv.cfg`` at the root and up to ``max_depth`` levels down."""
    excludes = excludes or []
    found: List[EnvCandidate] = []
    visited = set()

    def walk(directory: str, depth: int) -> None:
        try:
            real = os.path.realpath(directory)
        except OSError:
            return
        if real in visited:  # X-41 symlink loops
            return
        visited.add(real)
        try:
            entries = sorted(os.scandir(directory), key=lambda e: e.name)
        except OSError:
            return
        for entry in entries:
            try:
                if not entry.is_dir():
                    continue  # a `.env` *file* is never an environment
            except OSError:
                continue
            if entry.name in SKIP_DIRS:
                continue
            rel = os.path.relpath(entry.path, root)
            if _excluded(rel, excludes):
                continue
            if os.path.isfile(os.path.join(entry.path, "pyvenv.cfg")):
                priority = 10 + VENV_NAMES.index(entry.name) if entry.name in VENV_NAMES else 30
                priority += depth * 10
                found.append(
                    EnvCandidate(
                        venv_python(entry.path),
                        entry.path,
                        "%s folder" % rel.replace("\\", "/"),
                        name=rel.replace("\\", "/"),
                        priority=priority,
                    )
                )
                continue
            if depth < max_depth:
                walk(entry.path, depth + 1)

    walk(root, 0)
    return found


def _pipenv_venv_name(root: str) -> str:
    name = re.sub(r'[ &$`!*@"()\[\]\\\r\n\t]', "_", os.path.basename(os.path.abspath(root)))[:42]
    digest = hashlib.sha256(os.path.abspath(root).encode()).digest()[:6]
    return "%s-%s" % (name, base64.urlsafe_b64encode(digest).decode())


class _Detector:
    """Per-manager detection helpers sharing the workspace state (keeps each step simple)."""

    def __init__(self, root: str, environ: Dict[str, str]) -> None:
        self.root = root
        self.environ = environ
        self.ws = WorkspaceEnvs(root=root)
        self.pyproject = self._read("pyproject.toml", 512 * 1024)

    def _read(self, name: str, limit: int) -> str:
        try:
            with open(os.path.join(self.root, name), encoding="utf-8", errors="replace") as fh:
                return fh.read(limit)
        except OSError:
            return ""

    def exists(self, name: str) -> bool:
        return os.path.exists(os.path.join(self.root, name))

    def add(self, prefix: str, source: str, manager: str, priority: int) -> None:
        if os.path.isdir(prefix):
            self.ws.candidates.append(
                EnvCandidate(venv_python(prefix), prefix, source, manager, os.path.basename(prefix), priority)
            )

    def uv(self) -> None:
        if not (self.exists("uv.lock") or "[tool.uv]" in self.pyproject):
            return
        self.ws.managers.append("uv")
        custom = self.environ.get("UV_PROJECT_ENVIRONMENT")
        if custom:
            path = custom if os.path.isabs(custom) else os.path.join(self.root, custom)
            self.add(path, "UV_PROJECT_ENVIRONMENT", "uv", 1)
        self.add(os.path.join(self.root, ".venv"), "uv project (.venv)", "uv", 2)

    def poetry(self) -> None:
        if not (self.exists("poetry.lock") or "[tool.poetry]" in self.pyproject):
            return
        self.ws.managers.append("poetry")
        self.add(os.path.join(self.root, ".venv"), "Poetry in-project env", "poetry", 2)
        cache = self.environ.get("POETRY_VIRTUALENVS_PATH") or _poetry_cache_dir()
        name = _poetry_project_name(self.pyproject)
        if name and os.path.isdir(cache):
            for entry in sorted(os.listdir(cache)):
                if entry.lower().startswith(name + "-"):
                    self.add(os.path.join(cache, entry), "Poetry env", "poetry", 5)

    def pdm(self) -> None:
        if self.exists(".pdm-python"):
            self.ws.managers.append("pdm")
            interp = self._read(".pdm-python", 4096).strip()
            if interp:
                from ..paths import prefix_of

                self.ws.candidates.append(EnvCandidate(interp, prefix_of(interp), ".pdm-python", "pdm", "pdm", 1))
        elif "[tool.pdm]" in self.pyproject:
            self.ws.managers.append("pdm")

    def pipenv(self) -> None:
        if not self.exists("Pipfile"):
            return
        self.ws.managers.append("pipenv")
        self.add(os.path.join(self.root, ".venv"), "Pipenv in-project env", "pipenv", 2)
        home = self.environ.get("WORKON_HOME") or os.path.join(os.path.expanduser("~"), ".virtualenvs")
        self.add(os.path.join(home, _pipenv_venv_name(self.root)), "Pipenv env", "pipenv", 5)

    def hatch_pixi(self) -> None:
        if "[tool.hatch" in self.pyproject:
            self.ws.managers.append("hatch")
        if self.exists("pixi.toml") or "[tool.pixi" in self.pyproject:
            self.ws.managers.append("pixi")
            self.add(os.path.join(self.root, ".pixi", "envs", "default"), "pixi default env", "pixi", 2)

    def conda(self) -> None:
        if not (self.exists("environment.yml") or self.exists("environment.yaml")):
            return
        self.ws.managers.append("conda")
        name = _conda_env_name(self.root)
        if not name:
            return
        from .system import conda_env_dirs

        for env_dir in conda_env_dirs(self.environ):
            if os.path.basename(env_dir.rstrip("\\/")) == name:
                self.ws.candidates.append(
                    EnvCandidate(venv_python(env_dir), env_dir, "environment.yml (%s)" % name, "conda", name, 3)
                )
                return

    def plain_venvs(self) -> None:
        known = {os.path.normcase(c.prefix) for c in self.ws.candidates}
        for venv in find_venvs(self.root):
            if os.path.normcase(venv.prefix) in known:
                continue
            if "uv" in self.ws.managers and venv.name == ".venv":
                venv.manager = "uv"
            self.ws.candidates.append(venv)

    def python_version(self) -> None:
        pv = _find_up(self.root, ".python-version")
        if not pv:
            return
        try:
            with open(pv, encoding="utf-8") as fh:
                self.ws.python_version_file = fh.read().strip().splitlines()[0].strip()
        except (OSError, IndexError):
            pass


def detect_managers(root: str, environ: Optional[Dict[str, str]] = None) -> WorkspaceEnvs:
    """Find manager-owned environments for ``root`` without running any manager CLI."""
    detector = _Detector(root, dict(os.environ if environ is None else environ))
    for step in (
        detector.uv,
        detector.poetry,
        detector.pdm,
        detector.pipenv,
        detector.hatch_pixi,
        detector.conda,
        detector.plain_venvs,
        detector.python_version,
    ):
        step()
    return detector.ws


def _find_up(start: str, name: str, limit: int = 20) -> Optional[str]:
    current = os.path.abspath(start)
    for _ in range(limit):
        candidate = os.path.join(current, name)
        if os.path.isfile(candidate):
            return candidate
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent
    return None


def _poetry_cache_dir() -> str:
    if sys.platform == "win32":
        return os.path.join(os.environ.get("LOCALAPPDATA", ""), "pypoetry", "Cache", "virtualenvs")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Caches/pypoetry/virtualenvs")
    return os.path.join(os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "pypoetry", "virtualenvs")


def _poetry_project_name(pyproject: str) -> str:
    match = re.search(r'(?m)^name\s*=\s*["\']([^"\']+)["\']', pyproject)
    return re.sub(r"[ $`!*@\"\\\r\n\t]", "_", match.group(1)).lower() if match else ""


def _conda_env_name(root: str) -> str:
    for name in ("environment.yml", "environment.yaml"):
        try:
            with open(os.path.join(root, name), encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if line.startswith("name:"):
                        return line[5:].strip().strip("'\"")
        except OSError:
            continue
    return ""


def find_project_root(path: str) -> str:
    """The folder that owns ``path``: nearest ancestor with a project marker."""
    start = path if os.path.isdir(path) else os.path.dirname(os.path.abspath(path))
    markers = (
        "pyproject.toml",
        "setup.cfg",
        "setup.py",
        "requirements.txt",
        "Pipfile",
        "environment.yml",
        "uv.lock",
        "poetry.lock",
        ".venv",
        ".git",
        "pixi.toml",
    )
    current = os.path.abspath(start)
    for _ in range(30):
        if any(os.path.exists(os.path.join(current, m)) for m in markers):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return os.path.abspath(start)
