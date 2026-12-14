"""PEP 440 version specifiers, plus Poetry-style constraints.

``SpecifierSet(">=1.2,<2").contains("1.5")`` → ``True``.
"""

from __future__ import annotations

import re
from typing import Iterable, List, Optional

from .version import InvalidVersion, Version

_SPEC_RE = re.compile(r"^\s*(~=|===|==|!=|<=|>=|<|>)\s*([^\s,;]+)\s*$")


class InvalidSpecifier(ValueError):
    pass


class Specifier:
    __slots__ = ("operator", "version", "_wildcard", "_parsed")

    def __init__(self, text: str) -> None:
        match = _SPEC_RE.match(text)
        if not match:
            raise InvalidSpecifier("invalid specifier: %r" % text)
        self.operator = match.group(1)
        self.version = match.group(2)
        self._wildcard = self.version.endswith(".*")
        if self._wildcard and self.operator not in ("==", "!="):
            raise InvalidSpecifier("wildcard only allowed with == and !=: %r" % text)
        if self.operator == "===":
            self._parsed: Optional[Version] = None
            return
        base = self.version[:-2] if self._wildcard else self.version
        try:
            self._parsed = Version(base)
        except InvalidVersion:
            raise InvalidSpecifier("invalid version in specifier: %r" % text) from None
        if self.operator == "~=" and len(self._parsed.release) < 2:
            raise InvalidSpecifier("~= requires at least two release segments: %r" % text)

    def __str__(self) -> str:
        return self.operator + self.version

    def __repr__(self) -> str:
        return "<Specifier %r>" % str(self)

    @property
    def mentions_prerelease(self) -> bool:
        return bool(self._parsed and self._parsed.is_prerelease)

    def contains(self, version: "Version | str") -> bool:
        if self.operator == "===":
            return str(version).lower() == self.version.lower()
        v = version if isinstance(version, Version) else Version(str(version))
        spec = self._parsed
        assert spec is not None
        op = self.operator
        if op in ("==", "!="):
            result = self._equal(v, spec)
            return result if op == "==" else not result
        if op == "~=":
            prefix = list(spec.release[:-1])
            upper_ok = _release_prefix(v, len(prefix)) == prefix
            return v >= spec and upper_ok and v.epoch == spec.epoch
        public = Version(v.public)
        if op == ">=":
            return public >= spec
        if op == "<=":
            return public <= spec
        if op == "<":
            if not (public < spec):
                return False
            # Exclusive ordered comparison excludes pre-releases of the spec version.
            if not spec.is_prerelease and v.is_prerelease and _same_base(v, spec):
                return False
            return True
        if op == ">":
            if not (public > spec):
                return False
            if v.post is not None and spec.post is None and _same_base(v, spec):
                return False
            return True
        raise InvalidSpecifier(op)  # pragma: no cover

    def _equal(self, v: Version, spec: Version) -> bool:
        if self._wildcard:
            n = len(spec.release)
            return v.epoch == spec.epoch and _release_prefix(v, n) == list(spec.release)
        if spec.local is None:
            return Version(v.public) == spec
        return v == spec


def _same_base(a: Version, b: Version) -> bool:
    return Version(a.base_version) == Version(b.base_version)


def _release_prefix(v: Version, n: int) -> List[int]:
    release = list(v.release) + [0] * max(0, n - len(v.release))
    return release[:n]


class SpecifierSet:
    """A comma-separated set of specifiers; empty matches everything."""

    def __init__(self, text: str = "") -> None:
        self.text = text.strip()
        self.specs: List[Specifier] = []
        for part in self.text.split(","):
            part = part.strip()
            if part:
                self.specs.append(Specifier(part))

    def __str__(self) -> str:
        return ",".join(str(s) for s in self.specs)

    def __bool__(self) -> bool:
        return bool(self.specs)

    def contains(self, version: "Version | str", prereleases: Optional[bool] = True) -> bool:
        """True if ``version`` satisfies every specifier.

        For *installed* versions EnvLens passes ``prereleases=True``: pip
        itself accepts an already-installed pre-release that matches.
        """
        try:
            v = version if isinstance(version, Version) else Version(str(version))
        except InvalidVersion:
            return False
        if prereleases is False and v.is_prerelease and not any(s.mentions_prerelease for s in self.specs):
            return False
        return all(s.contains(v) for s in self.specs)

    def filter(self, versions: Iterable[str]) -> List[str]:
        return [v for v in versions if self.contains(v)]


def parse_specifier_set(text: str) -> Optional[SpecifierSet]:
    try:
        return SpecifierSet(text)
    except InvalidSpecifier:
        return None


# --- Poetry constraints -----------------------------------------------------------

_POETRY_SINGLE = re.compile(r"^\s*(\^|~(?!=)|)\s*([0-9][0-9A-Za-z.\-+*]*)\s*$")


def poetry_to_pep440(constraint: str) -> str:
    """Convert a Poetry constraint (``^1.2``, ``~1.2.3``, ``1.2.*``, ``*``) to PEP 440.

    Multiple constraints separated by ``,`` are converted one by one; ``||``
    alternatives cannot be expressed in PEP 440, so the first alternative is
    used (EnvLens reports with ``possible`` confidence in that case).
    """
    constraint = constraint.strip()
    if not constraint or constraint == "*":
        return ""
    if "||" in constraint:
        constraint = constraint.split("||", 1)[0]
    out: List[str] = []
    for raw in constraint.split(","):
        raw = raw.strip()
        if not raw or raw == "*":
            continue
        match = _POETRY_SINGLE.match(raw)
        if not match:
            out.append(raw.replace(" ", ""))
            continue
        op, ver = match.group(1), match.group(2)
        if ver.endswith(".*") or ver == "*":
            out.append("==" + ver)
            continue
        if op == "":
            out.append("==" + ver)
            continue
        nums = [int(p) for p in re.findall(r"\d+", ver.split("-")[0])[:3]] or [0]
        if op == "^":
            upper = _caret_upper(nums)
        else:  # tilde
            upper = _tilde_upper(nums)
        out.append(">=" + ver)
        out.append("<" + upper)
    return ",".join(out)


def _caret_upper(nums: List[int]) -> str:
    for i, n in enumerate(nums):
        if n != 0 or i == len(nums) - 1:
            bumped = nums[: i + 1]
            bumped[i] += 1
            return ".".join(str(x) for x in bumped)
    return "1"  # pragma: no cover


def _tilde_upper(nums: List[int]) -> str:
    if len(nums) == 1:
        return str(nums[0] + 1)
    return "%d.%d" % (nums[0], nums[1] + 1)
