"""Per-user directories (§7.3) and small filesystem helpers."""

from __future__ import annotations

import os
import sys
import tempfile
from typing import Optional


def _home() -> str:
    return os.path.expanduser("~")


def user_cache_dir() -> str:
    override = os.environ.get("ENVLENS_CACHE_DIR")
    if override:
        return override
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(_home(), "AppData", "Local")
        return os.path.join(base, "envlens", "cache")
    if sys.platform == "darwin":
        return os.path.join(_home(), "Library", "Caches", "envlens")
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(_home(), ".cache")
    return os.path.join(base, "envlens")


def user_state_dir() -> str:
    override = os.environ.get("ENVLENS_STATE_DIR")
    if override:
        return override
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(_home(), "AppData", "Local")
        return os.path.join(base, "envlens", "state")
    if sys.platform == "darwin":
        return os.path.join(_home(), "Library", "Application Support", "envlens")
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(_home(), ".local", "state")
    return os.path.join(base, "envlens")


def user_config_file() -> str:
    override = os.environ.get("ENVLENS_CONFIG")
    if override:
        return override
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.join(_home(), "AppData", "Roaming")
        return os.path.join(base, "envlens", "config.toml")
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(_home(), ".config")
    return os.path.join(base, "envlens", "config.toml")


def ensure_private_dir(path: str) -> bool:
    """Create ``path`` (0700 on POSIX). Return False if it is not writable (X-45)."""
    try:
        os.makedirs(path, mode=0o700, exist_ok=True)
        probe = tempfile.NamedTemporaryFile(dir=path, prefix=".write-test-", delete=True)
        probe.close()
        return True
    except OSError:
        return False


def atomic_write(path: str, data: str, encoding: str = "utf-8") -> None:
    """Write via a temp file in the same directory, then replace (FR CLI --output)."""
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".envlens-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding=encoding, newline="\n") as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def real(path: str) -> str:
    try:
        return os.path.normcase(os.path.realpath(path))
    except (OSError, ValueError):
        return os.path.normcase(os.path.abspath(path))


def same_path(a: Optional[str], b: Optional[str]) -> bool:
    if not a or not b:
        return False
    return real(a) == real(b)


def is_within(child: str, parent: str) -> bool:
    c, p = real(child), real(parent)
    return c == p or c.startswith(p.rstrip(os.sep) + os.sep)


def venv_python(prefix: str) -> str:
    """The interpreter path inside an environment prefix (venv or conda)."""
    if sys.platform == "win32":
        candidates = [os.path.join(prefix, "Scripts", "python.exe"), os.path.join(prefix, "python.exe")]
    else:
        candidates = [os.path.join(prefix, "bin", "python"), os.path.join(prefix, "bin", "python3")]
    for candidate in candidates:
        if os.path.lexists(candidate):
            return candidate
    return candidates[0]


def prefix_of(python: str) -> str:
    """Best-effort prefix for an interpreter path (no execution)."""
    directory = os.path.dirname(os.path.abspath(python))
    if os.path.basename(directory).lower() in ("bin", "scripts"):
        return os.path.dirname(directory)
    return directory
