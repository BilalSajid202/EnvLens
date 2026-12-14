"""Static mode: learn about an environment from files alone (FR-INSP-004, FR-DISC-007).

Static mode never starts the target. It reads ``pyvenv.cfg``, ``conda-meta``
and ``*.dist-info`` folders and builds a facts dictionary with the same shape
as the probe's (a subset of keys), so all checks work on either.
"""

from __future__ import annotations

import glob
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional

from ..paths import prefix_of
from . import probe_script


def read_pyvenv_cfg(prefix: str) -> Dict[str, str]:
    path = os.path.join(prefix, "pyvenv.cfg")
    data: Dict[str, str] = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if "=" in line:
                    key, _, value = line.partition("=")
                    data[key.strip().lower()] = value.strip()
    except OSError:
        pass
    return data


def find_site_packages(prefix: str) -> List[str]:
    candidates = [os.path.join(prefix, "Lib", "site-packages")]
    candidates += sorted(glob.glob(os.path.join(prefix, "lib", "python*", "site-packages")))
    candidates += sorted(glob.glob(os.path.join(prefix, "lib", "pypy*", "site-packages")))
    candidates += sorted(glob.glob(os.path.join(prefix, "lib64", "python*", "site-packages")))
    candidates += [os.path.join(prefix, "site-packages")]
    seen, out = set(), []
    for c in candidates:
        if os.path.isdir(c):
            key = os.path.normcase(os.path.realpath(c))
            if key not in seen:
                seen.add(key)
                out.append(c)
    return out


def pth_paths(site_dirs: List[str]) -> List[str]:
    """Directories added by ``.pth`` files (editable installs), without executing them."""
    extra: List[str] = []
    for site in site_dirs:
        for pth in sorted(glob.glob(os.path.join(site, "*.pth"))):
            try:
                with open(pth, encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        line = line.strip()
                        if not line or line.startswith(("#", "import ", "import\t")):
                            continue
                        path = line if os.path.isabs(line) else os.path.join(site, line)
                        if os.path.isdir(path):
                            extra.append(path)
            except OSError:
                continue
    return extra


def version_from_prefix(prefix: str, cfg: Dict[str, str]) -> str:
    for key in ("version_info", "version"):
        if cfg.get(key):
            match = re.match(r"(\d+\.\d+(?:\.\d+)?)", cfg[key])
            if match:
                return match.group(1)
    for site in find_site_packages(prefix):
        match = re.search(r"python(\d)\.(\d+)", site.replace("\\", "/"))
        if match:
            return "%s.%s" % match.groups()
    meta = os.path.join(prefix, "conda-meta")
    if os.path.isdir(meta):
        for entry in sorted(os.listdir(meta)):
            match = re.match(r"^python-(\d+\.\d+\.\d+)-", entry)
            if match:
                return match.group(1)
    match = re.search(r"python(\d)(\d{1,2})(?:-32|-arm64)?$", os.path.basename(prefix.rstrip("\\/")), re.I)
    if match:
        return "%s.%s" % match.groups()
    return ""


def conda_history_mtime(prefix: str) -> float:
    try:
        return os.path.getmtime(os.path.join(prefix, "conda-meta", "history"))
    except OSError:
        return 0.0


def inspect_static(python: str, prefix: Optional[str] = None) -> Dict[str, Any]:
    """Return probe-shaped facts for ``python`` without running it."""
    prefix = prefix or prefix_of(python)
    cfg = read_pyvenv_cfg(prefix)
    site_dirs = find_site_packages(prefix)
    site_dirs += [p for p in pth_paths(site_dirs) if p not in site_dirs]
    dists, errors = probe_script.scan_distributions(site_dirs)
    in_venv = bool(cfg)
    stdlib = ""
    if sys.platform == "win32" and os.path.isdir(os.path.join(prefix, "Lib")):
        stdlib = os.path.join(prefix, "Lib")
    facts: Dict[str, Any] = {
        "schema": "envlens.probe/1",
        "static": True,
        "errors": {},
        "executable": python,
        "prefix": prefix,
        "base_prefix": cfg.get("home", prefix) if in_venv else prefix,
        "in_venv": in_venv,
        "version": version_from_prefix(prefix, cfg),
        "is_conda": os.path.isdir(os.path.join(prefix, "conda-meta")),
        "pyvenv_cfg": cfg,
        "site_dirs": site_dirs,
        "distributions": dists,
        "distribution_errors": errors,
        "importable": probe_script.scan_importable(site_dirs),
        "stdlib_module_names": [],
        "externally_managed": bool(stdlib) and os.path.isfile(os.path.join(stdlib, "EXTERNALLY-MANAGED")),
        "include_system_site_packages": cfg.get("include-system-site-packages", "false").lower() == "true",
    }
    for dist in dists:
        if dist["normalized"] == "pip":
            facts["pip_version"] = dist["version"]
            needed = [os.path.join("pip", "__init__.py"), os.path.join("pip", "_internal", "__init__.py")]
            missing = [n for n in needed if not os.path.isfile(os.path.join(dist["location"], n))]
            facts["pip_status"] = "broken" if missing else "ok"
            break
    else:
        facts["pip_status"] = "missing" if site_dirs else "unknown"
        facts["pip_version"] = ""
    if site_dirs:
        facts["purelib_writable"] = os.access(site_dirs[0], os.W_OK)
    return facts


def conda_meta_packages(prefix: str) -> Dict[str, str]:
    """Packages recorded by conda in ``conda-meta/*.json`` (name -> version)."""
    out: Dict[str, str] = {}
    for path in glob.glob(os.path.join(prefix, "conda-meta", "*.json")):
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            out[str(data.get("name", "")).lower()] = str(data.get("version", ""))
        except (OSError, ValueError):
            continue
    return out


def venv_recorded_prefix(prefix: str) -> Optional[str]:
    """The prefix written into activation scripts when the venv was created (X-02)."""
    candidates = [
        (os.path.join(prefix, "bin", "activate"), r'^\s*(?:export\s+)?VIRTUAL_ENV=["\']?([^"\'\n]+)'),
        (os.path.join(prefix, "Scripts", "activate.bat"), r'^\s*set\s+"?VIRTUAL_ENV=([^"\r\n]+)'),
        (os.path.join(prefix, "Scripts", "activate"), r'^\s*(?:export\s+)?VIRTUAL_ENV=["\']?([^"\'\n]+)'),
    ]
    for path, pattern in candidates:
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                text = fh.read(64 * 1024)
        except OSError:
            continue
        for match in re.finditer(pattern, text, re.MULTILINE | re.IGNORECASE):
            value = match.group(1).strip()
            if "$" in value or "%" in value or "cygpath" in value:
                continue  # newer activate scripts compute the path dynamically
            return value
    return None
