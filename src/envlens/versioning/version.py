"""PEP 440 version parsing and ordering (stdlib only).

This is a compact re-implementation of the ordering rules in PEP 440. It
accepts every valid PEP 440 version, normalises common alternative
spellings (``1.0-rc1``, ``1.0.post-1``, ``v1.0``) and refuses anything else
with :class:`InvalidVersion`.
"""

from __future__ import annotations

import functools
import re
from typing import Any, Optional, Tuple, Union

_VERSION_PATTERN = r"""
    v?
    (?:
        (?:(?P<epoch>[0-9]+)!)?
        (?P<release>[0-9]+(?:\.[0-9]+)*)
        (?P<pre>
            [-_\.]?
            (?P<pre_l>alpha|a|beta|b|preview|pre|c|rc)
            [-_\.]?
            (?P<pre_n>[0-9]+)?
        )?
        (?P<post>
            (?:-(?P<post_n1>[0-9]+))
            |
            (?:
                [-_\.]?
                (?P<post_l>post|rev|r)
                [-_\.]?
                (?P<post_n2>[0-9]+)?
            )
        )?
        (?P<dev>
            [-_\.]?
            (?P<dev_l>dev)
            [-_\.]?
            (?P<dev_n>[0-9]+)?
        )?
    )
    (?:\+(?P<local>[a-z0-9]+(?:[-_\.][a-z0-9]+)*))?
"""

_VERSION_RE = re.compile(r"^\s*" + _VERSION_PATTERN + r"\s*$", re.VERBOSE | re.IGNORECASE)

_PRE_NORMAL = {"alpha": "a", "a": "a", "beta": "b", "b": "b", "c": "rc", "pre": "rc", "preview": "rc", "rc": "rc"}


class InvalidVersion(ValueError):
    pass


class _Infinity:
    def __lt__(self, other: object) -> bool:
        return False

    def __gt__(self, other: object) -> bool:
        return True

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Infinity)

    def __hash__(self) -> int:
        return hash("inf")


class _NegInfinity:
    def __lt__(self, other: object) -> bool:
        return True

    def __gt__(self, other: object) -> bool:
        return False

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _NegInfinity)

    def __hash__(self) -> int:
        return hash("-inf")


INF = _Infinity()
NEG_INF = _NegInfinity()


@functools.total_ordering
class Version:
    __slots__ = ("epoch", "release", "pre", "post", "dev", "local", "_key", "_str")

    def __init__(self, text: str) -> None:
        match = _VERSION_RE.match(text)
        if not match:
            raise InvalidVersion("invalid version: %r" % text)
        self.epoch = int(match.group("epoch") or 0)
        self.release: Tuple[int, ...] = tuple(int(p) for p in match.group("release").split("."))
        self.pre: Optional[Tuple[str, int]] = None
        if match.group("pre_l"):
            self.pre = (_PRE_NORMAL[match.group("pre_l").lower()], int(match.group("pre_n") or 0))
        self.post: Optional[int] = None
        if match.group("post"):
            self.post = int(match.group("post_n1") or match.group("post_n2") or 0)
        self.dev: Optional[int] = None
        if match.group("dev"):
            self.dev = int(match.group("dev_n") or 0)
        local = match.group("local")
        self.local: Optional[Tuple[Union[int, str], ...]] = None
        if local:
            self.local = tuple(int(part) if part.isdigit() else part.lower() for part in re.split(r"[-_.]", local))
        self._key = self._compute_key()
        self._str = self._render()

    # -- ordering -----------------------------------------------------------------
    def _compute_key(self) -> Tuple[Any, ...]:
        release = list(self.release)
        while len(release) > 1 and release[-1] == 0:
            release.pop()
        if self.pre is None and self.post is None and self.dev is not None:
            pre: object = NEG_INF
        elif self.pre is None:
            pre = INF
        else:
            pre = self.pre
        post: object = NEG_INF if self.post is None else self.post
        dev: object = INF if self.dev is None else self.dev
        if self.local is None:
            local: object = NEG_INF
        else:
            local = tuple((i, "") if isinstance(i, int) else (NEG_INF, i) for i in self.local)
        return (self.epoch, tuple(release), pre, post, dev, local)

    def _render(self) -> str:
        parts = []
        if self.epoch:
            parts.append("%d!" % self.epoch)
        parts.append(".".join(str(p) for p in self.release))
        if self.pre:
            parts.append("%s%d" % self.pre)
        if self.post is not None:
            parts.append(".post%d" % self.post)
        if self.dev is not None:
            parts.append(".dev%d" % self.dev)
        if self.local:
            parts.append("+" + ".".join(str(p) for p in self.local))
        return "".join(parts)

    def __str__(self) -> str:
        return self._str

    def __repr__(self) -> str:
        return "<Version %r>" % self._str

    def __hash__(self) -> int:
        return hash(self._key)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self._key == other._key

    def __lt__(self, other: "Version") -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return bool(self._key < other._key)

    # -- helpers ------------------------------------------------------------------
    @property
    def is_prerelease(self) -> bool:
        return self.pre is not None or self.dev is not None

    @property
    def public(self) -> str:
        return self._str.split("+", 1)[0]

    @property
    def base_version(self) -> str:
        epoch = "%d!" % self.epoch if self.epoch else ""
        return epoch + ".".join(str(p) for p in self.release)

    @property
    def major(self) -> int:
        return self.release[0] if self.release else 0

    @property
    def minor(self) -> int:
        return self.release[1] if len(self.release) > 1 else 0


def parse_version(text: str) -> Optional[Version]:
    """Parse ``text`` or return ``None`` if it is not a PEP 440 version."""
    try:
        return Version(text)
    except (InvalidVersion, TypeError):
        return None
