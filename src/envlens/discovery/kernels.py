"""Jupyter kernelspec discovery without Jupyter installed (FR-NB-003, X-40)."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from ..paths import venv_python

WRAPPERS = {
    "conda",
    "mamba",
    "micromamba",
    "uv",
    "poetry",
    "pipenv",
    "pdm",
    "hatch",
    "pixi",
    "bash",
    "sh",
    "cmd",
    "cmd.exe",
    "powershell",
    "pwsh",
    "env",
}


@dataclass
class KernelSpec:
    name: str
    path: str  # folder containing kernel.json
    display_name: str = ""
    language: str = ""
    argv: List[str] = field(default_factory=list)
    python: Optional[str] = None  # resolved interpreter
    wrapper: str = ""
    error: str = ""

    @property
    def is_python(self) -> bool:
        return self.language.lower() == "python"

    @property
    def interpreter_exists(self) -> bool:
        return bool(self.python) and os.path.exists(self.python or "")

    def to_dict(self) -> Dict[str, object]:
        return {
            "name": self.name,
            "path": self.path,
            "display_name": self.display_name,
            "language": self.language,
            "argv": self.argv,
            "python": self.python,
            "wrapper": self.wrapper,
            "error": self.error,
            "healthy": (not self.is_python) or self.interpreter_exists,
        }


def jupyter_data_dirs(env_prefixes: Optional[List[str]] = None, environ: Optional[Dict[str, str]] = None) -> List[str]:
    """Equivalent of ``jupyter --paths`` data dirs, computed per platform."""
    environ = dict(os.environ if environ is None else environ)
    dirs: List[str] = []
    for item in environ.get("JUPYTER_PATH", "").split(os.pathsep):
        if item:
            dirs.append(item)
    if environ.get("JUPYTER_DATA_DIR"):
        dirs.append(environ["JUPYTER_DATA_DIR"])
    home = os.path.expanduser("~")
    if sys.platform == "win32":
        dirs.append(os.path.join(environ.get("APPDATA", os.path.join(home, "AppData", "Roaming")), "jupyter"))
    elif sys.platform == "darwin":
        dirs.append(os.path.join(home, "Library", "Jupyter"))
    else:
        dirs.append(os.path.join(environ.get("XDG_DATA_HOME", os.path.join(home, ".local", "share")), "jupyter"))
    for prefix in env_prefixes or []:
        dirs.append(os.path.join(prefix, "share", "jupyter"))
    if sys.platform == "win32":
        dirs.append(os.path.join(environ.get("PROGRAMDATA", r"C:\ProgramData"), "jupyter"))
    else:
        dirs += ["/usr/local/share/jupyter", "/usr/share/jupyter"]
    out, seen = [], set()
    for d in dirs:
        key = os.path.normcase(os.path.abspath(d))
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


def _resolve_wrapper(argv: List[str], spec_dir: str) -> "tuple[Optional[str], str]":
    exe = os.path.basename(argv[0]).lower()
    if exe.endswith(".exe"):
        exe = exe[:-4]
    if exe in ("conda", "mamba", "micromamba") and "run" in argv:
        for flag in ("-p", "--prefix"):
            if flag in argv:
                idx = argv.index(flag)
                if idx + 1 < len(argv):
                    return venv_python(argv[idx + 1]), exe
        return None, exe
    if exe == "uv" and "run" in argv:
        for flag in ("--directory", "--project"):
            if flag in argv and argv.index(flag) + 1 < len(argv):
                return venv_python(os.path.join(argv[argv.index(flag) + 1], ".venv")), exe
        return None, exe
    return None, exe


def read_kernelspec(spec_dir: str) -> KernelSpec:
    name = os.path.basename(spec_dir.rstrip("\\/"))
    spec = KernelSpec(name=name, path=spec_dir)
    try:
        with open(os.path.join(spec_dir, "kernel.json"), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        spec.error = str(exc)
        return spec
    spec.display_name = str(data.get("display_name", name))
    spec.language = str(data.get("language", ""))
    spec.argv = [str(a) for a in data.get("argv", []) if isinstance(a, (str, int))]
    if not spec.argv:
        spec.error = "empty argv"
        return spec
    exe = spec.argv[0]
    base = os.path.basename(exe).lower()
    if re.match(r"^(python|pythonw|python[23](\.\d+)?)(\.exe)?$", base) or base == "py.exe" or base == "py":
        if os.path.isabs(exe):
            spec.python = exe
        else:
            spec.python = shutil.which(exe)  # relative 'python' uses whatever is on PATH
    elif base.replace(".exe", "") in WRAPPERS:
        spec.python, spec.wrapper = _resolve_wrapper(spec.argv, spec_dir)
    else:
        spec.wrapper = base
    return spec


def list_kernelspecs(
    env_prefixes: Optional[List[str]] = None, environ: Optional[Dict[str, str]] = None
) -> List[KernelSpec]:
    specs: List[KernelSpec] = []
    seen = set()
    for data_dir in jupyter_data_dirs(env_prefixes, environ):
        kernels = os.path.join(data_dir, "kernels")
        if not os.path.isdir(kernels):
            continue
        for entry in sorted(os.listdir(kernels)):
            spec_dir = os.path.join(kernels, entry)
            if entry.lower() in seen or not os.path.isfile(os.path.join(spec_dir, "kernel.json")):
                continue
            seen.add(entry.lower())  # first data dir wins, as in jupyter_client
            specs.append(read_kernelspec(spec_dir))
    return specs
