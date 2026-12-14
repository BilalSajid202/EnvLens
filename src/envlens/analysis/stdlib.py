"""Standard-library knowledge per Python version (FR-PY-013)."""

from __future__ import annotations

from typing import Iterable, Optional, Set, Tuple

from ..catalog import load_data


def _ver(text: str) -> Tuple[int, int]:
    major, minor = text.split(".")[:2]
    return int(major), int(minor)


def all_known_stdlib() -> Set[str]:
    return set(load_data("stdlib.json")["names"])


def stdlib_for(version: Tuple[int, ...], target_names: Optional[Iterable[str]] = None) -> Set[str]:
    """Stdlib top-level names for ``version``; prefer the target's own list (3.10+)."""
    if target_names:
        names = set(target_names)
        if names:
            return names
    data = load_data("stdlib.json")
    names = set(data["names"])
    vt = tuple(version[:2]) if version else (3, 12)
    for module, added in data["added"].items():
        if vt < _ver(added):
            names.discard(module)
    for module, removed in data["removed"].items():
        if vt >= _ver(removed):
            names.discard(module)
    return names


def availability_note(module: str) -> str:
    """Explain when ``module`` exists, for EL303 evidence."""
    data = load_data("stdlib.json")
    if module in data["added"]:
        return "'%s' was added to the standard library in Python %s." % (module, data["added"][module])
    if module in data["removed"]:
        return "'%s' was removed from the standard library in Python %s." % (module, data["removed"][module])
    return "'%s' is not in this Python's standard library." % module


BACKPORTS = {
    "tomllib": "tomli",
    "zoneinfo": "backports.zoneinfo",
    "graphlib": "graphlib_backport",
    "distutils": "setuptools",
    "imp": "",
    "asyncore": "pyasyncore",
    "asynchat": "pyasynchat",
    "smtpd": "aiosmtpd",
    "telnetlib": "telnetlib3",
    "cgi": "legacy-cgi",
    "imghdr": "standard-imghdr",
    "crypt": "crypt-r",
    "pipes": "standard-pipes",
    "audioop": "audioop-lts",
    "lib2to3": "",
}
