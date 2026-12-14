"""Machine-level interpreter discovery (FR-DISC-003, -004, -005, -006)."""

from __future__ import annotations

import glob
import os
import shutil
import sys
from dataclasses import dataclass
from typing import Dict, List, Optional

from ..paths import real, venv_python


@dataclass
class FoundInterpreter:
    python: str
    source: str
    name: str = ""


def conda_env_dirs(environ: Optional[Dict[str, str]] = None) -> List[str]:
    """Conda/mamba/micromamba environments, without running conda."""
    environ = dict(os.environ if environ is None else environ)
    home = os.path.expanduser("~")
    dirs: List[str] = []
    env_txt = os.path.join(home, ".conda", "environments.txt")
    try:
        with open(env_txt, encoding="utf-8", errors="replace") as fh:
            dirs.extend(line.strip() for line in fh if line.strip())
    except OSError:
        pass
    if environ.get("CONDA_PREFIX"):
        dirs.append(environ["CONDA_PREFIX"])
    roots = []
    if environ.get("CONDA_EXE"):
        roots.append(os.path.dirname(os.path.dirname(environ["CONDA_EXE"])))
    if environ.get("MAMBA_ROOT_PREFIX"):
        roots.append(environ["MAMBA_ROOT_PREFIX"])
    for name in (
        "miniconda3",
        "anaconda3",
        "miniforge3",
        "mambaforge",
        "micromamba",
        "Miniconda3",
        "Anaconda3",
        ".micromamba",
    ):
        roots.append(os.path.join(home, name))
        if sys.platform == "win32":
            for base in (environ.get("LOCALAPPDATA", ""), environ.get("PROGRAMDATA", "")):
                if base:
                    roots.append(os.path.join(base, name))
    roots += ["/opt/conda", "/opt/miniconda3", "/opt/homebrew/Caskroom/miniconda/base"]
    for root in roots:
        if os.path.isdir(os.path.join(root, "conda-meta")):
            dirs.append(root)
        envs = os.path.join(root, "envs")
        if os.path.isdir(envs):
            dirs.extend(sorted(os.path.join(envs, e) for e in os.listdir(envs)))
    out, seen = [], set()
    for d in dirs:
        key = real(d)
        if key not in seen and os.path.isdir(os.path.join(d, "conda-meta")):
            seen.add(key)
            out.append(d)
    return out


def pyenv_versions(environ: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """version -> interpreter path for pyenv / pyenv-win."""
    environ = dict(os.environ if environ is None else environ)
    roots = [environ.get("PYENV_ROOT", ""), os.path.expanduser("~/.pyenv"), os.path.expanduser("~/.pyenv/pyenv-win")]
    out: Dict[str, str] = {}
    for root in roots:
        versions = os.path.join(root, "versions") if root else ""
        if not versions or not os.path.isdir(versions):
            continue
        for version in sorted(os.listdir(versions)):
            prefix = os.path.join(versions, version)
            for cand in (os.path.join(prefix, "bin", "python"), os.path.join(prefix, "python.exe")):
                if os.path.exists(cand):
                    out.setdefault(version, cand)
                    break
    return out


def resolve_python_version_file(version: str, environ: Optional[Dict[str, str]] = None) -> Optional[str]:
    """Map a ``.python-version`` value to a pyenv interpreter (FR-DISC-004)."""
    versions = pyenv_versions(environ)
    if version in versions:
        return versions[version]
    matches = sorted((v for v in versions if v.startswith(version + ".")), reverse=True)
    return versions[matches[0]] if matches else None


def registry_pythons() -> List[FoundInterpreter]:  # pragma: no cover - Windows only
    """PEP 514 registry entries."""
    if sys.platform != "win32":
        return []
    import winreg

    found: List[FoundInterpreter] = []
    hives = [
        (winreg.HKEY_CURRENT_USER, 0),
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
    ]
    for hive, flag in hives:
        try:
            root = winreg.OpenKey(hive, r"Software\Python", 0, winreg.KEY_READ | flag)
        except OSError:
            continue
        with root:
            for i in range(256):
                try:
                    company = winreg.EnumKey(root, i)
                except OSError:
                    break
                if company == "PyLauncher":
                    continue
                try:
                    ckey = winreg.OpenKey(root, company)
                except OSError:
                    continue
                with ckey:
                    for j in range(256):
                        try:
                            tag = winreg.EnumKey(ckey, j)
                        except OSError:
                            break
                        try:
                            with winreg.OpenKey(ckey, tag + r"\InstallPath") as ip:
                                try:
                                    exe = winreg.QueryValueEx(ip, "ExecutablePath")[0]
                                except OSError:
                                    exe = os.path.join(winreg.QueryValueEx(ip, "")[0], "python.exe")
                            found.append(FoundInterpreter(exe, "registry (PEP 514)", "%s %s" % (company, tag)))
                        except OSError:
                            continue
    return found


def path_pythons(environ: Optional[Dict[str, str]] = None) -> List[FoundInterpreter]:
    environ = dict(os.environ if environ is None else environ)
    path = environ.get("PATH", "")
    found: List[FoundInterpreter] = []
    for name in ("python", "python3", "py"):
        exe = shutil.which(name, path=path)
        if exe:
            found.append(FoundInterpreter(exe, "PATH (%s)" % name))
    return found


def windows_long_paths_enabled() -> Optional[bool]:  # pragma: no cover - Windows only
    if sys.platform != "win32":
        return None
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem") as key:
            return bool(winreg.QueryValueEx(key, "LongPathsEnabled")[0])
    except OSError:
        return None


def discover_all(environ: Optional[Dict[str, str]] = None) -> List[FoundInterpreter]:
    """Every interpreter on the machine, deduplicated by real path (FR-DISC-006)."""
    environ = dict(os.environ if environ is None else environ)
    found: List[FoundInterpreter] = []
    for key in ("VIRTUAL_ENV", "CONDA_PREFIX"):
        if environ.get(key):
            found.append(FoundInterpreter(venv_python(environ[key]), "active (%s)" % key))
    found += path_pythons(environ)
    for prefix in conda_env_dirs(environ):
        found.append(FoundInterpreter(venv_python(prefix), "conda", os.path.basename(prefix)))
    for version, exe in pyenv_versions(environ).items():
        found.append(FoundInterpreter(exe, "pyenv", version))
    found += registry_pythons()
    if sys.platform != "win32":
        for pattern in ("/usr/bin/python3*", "/usr/local/bin/python3*", "/opt/homebrew/bin/python3*"):
            for exe in sorted(glob.glob(pattern)):
                if (
                    os.path.basename(exe).replace(".", "").replace("python", "").isdigit()
                    or os.path.basename(exe) == "python3"
                ):
                    found.append(FoundInterpreter(exe, "system"))
    out, seen = [], set()
    for item in found:
        if not os.path.exists(item.python) and "WindowsApps" not in item.python:
            continue
        key = real(item.python)
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out
