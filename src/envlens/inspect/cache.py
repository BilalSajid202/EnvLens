"""Probe cache (FR-INSP-006, X-42).

Key: interpreter real path + engine version + rule-pack version.
Validated by: interpreter mtime/size, site-packages dir mtimes, conda history
mtime and distribution count. Entries older than 7 days are ignored.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any, Dict, List, Optional

from .._version import __version__
from ..paths import atomic_write, ensure_private_dir, user_cache_dir
from .static import conda_history_mtime

MAX_AGE = 7 * 24 * 3600


def _stat_sig(path: str) -> List[float]:
    try:
        st = os.stat(path)
        return [st.st_mtime, float(st.st_size)]
    except OSError:
        return [0.0, 0.0]


def fingerprint(python: str, prefix: str, site_dirs: List[str]) -> Dict[str, Any]:
    sig: Dict[str, Any] = {"python": _stat_sig(python), "conda_history": conda_history_mtime(prefix)}
    sites = {}
    for site in sorted(site_dirs):
        try:
            sites[site] = [os.stat(site).st_mtime, len(os.listdir(site))]
        except OSError:
            sites[site] = [0, 0]
    sig["sites"] = sites
    return sig


class ProbeCache:
    def __init__(self, directory: Optional[str] = None, enabled: bool = True) -> None:
        self.directory = directory or user_cache_dir()
        self.enabled = enabled and ensure_private_dir(self.directory)

    def _path(self, real_path: str, rulepack_version: str) -> str:
        key = hashlib.sha256(("%s|%s|%s" % (real_path, __version__, rulepack_version)).encode("utf-8")).hexdigest()[:32]
        return os.path.join(self.directory, "probe-%s.json" % key)

    def get(self, python: str, real_path: str, prefix: str, rulepack_version: str) -> Optional[Dict[str, Any]]:
        if not self.enabled:
            return None
        path = self._path(real_path, rulepack_version)
        try:
            with open(path, encoding="utf-8") as fh:
                entry = json.load(fh)
        except (OSError, ValueError):
            return None
        if time.time() - float(entry.get("stored", 0)) > MAX_AGE:
            return None
        facts = entry.get("facts") or {}
        current = fingerprint(python, prefix, list(facts.get("site_dirs") or []))
        if current != entry.get("fingerprint"):
            return None
        return dict(facts)

    def put(self, python: str, real_path: str, prefix: str, rulepack_version: str, facts: Dict[str, Any]) -> None:
        if not self.enabled:
            return
        entry = {
            "stored": time.time(),
            "fingerprint": fingerprint(python, prefix, list(facts.get("site_dirs") or [])),
            "facts": facts,
        }
        try:
            atomic_write(self._path(real_path, rulepack_version), json.dumps(entry))
        except OSError:
            self.enabled = False
