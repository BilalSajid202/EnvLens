"""PEP 508 dependency specifiers (``name[extras] (specifier | @ url) ; marker``)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional

from .markers import InvalidMarker, parse_marker
from .specifiers import InvalidSpecifier, SpecifierSet

#: PEP 508 name grammar. Also used to validate names before rendering commands (§9).
NAME_RE = re.compile(r"^([A-Z0-9]|[A-Z0-9][A-Z0-9._-]*[A-Z0-9])$", re.IGNORECASE)
_CANON_RE = re.compile(r"[-_.]+")

_REQ_RE = re.compile(
    r"""
    ^\s*
    (?P<name>[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)
    \s*
    (?:\[(?P<extras>[^\]]*)\])?
    \s*
    (?:
        @\s*(?P<url>[^\s;]+(?:\s+[^\s;]+)*?)
        |
        \(?(?P<spec>[^;()]*)\)?
    )?
    \s*
    (?:;\s*(?P<marker>.*))?
    $
    """,
    re.VERBOSE,
)


class InvalidRequirement(ValueError):
    pass


def canonicalize_name(name: str) -> str:
    """PEP 503 normalisation: ``Foo_Bar.baz`` → ``foo-bar-baz``."""
    return _CANON_RE.sub("-", name).lower()


def is_valid_name(name: str) -> bool:
    return bool(NAME_RE.match(name))


@dataclass
class Requirement:
    name: str
    extras: List[str] = field(default_factory=list)
    specifier: SpecifierSet = field(default_factory=SpecifierSet)
    url: Optional[str] = None
    marker: str = ""
    raw: str = ""
    source: str = ""
    line: int = 0
    group: str = "main"
    editable: bool = False

    @property
    def key(self) -> str:
        return canonicalize_name(self.name)

    def __str__(self) -> str:
        out = self.name
        if self.extras:
            out += "[%s]" % ",".join(self.extras)
        if self.url:
            out += " @ " + self.url
        elif self.specifier:
            out += str(self.specifier)
        if self.marker:
            out += "; " + self.marker
        return out

    def pip_spec(self) -> str:
        """The argument to pass to an installer (no marker)."""
        out = self.name
        if self.extras:
            out += "[%s]" % ",".join(self.extras)
        if self.url:
            return out + " @ " + self.url
        return out + str(self.specifier)


def parse_requirement(text: str, *, source: str = "", line: int = 0, group: str = "main") -> Requirement:
    raw = text
    text = text.strip()
    if not text:
        raise InvalidRequirement("empty requirement")
    match = _REQ_RE.match(text)
    if not match:
        raise InvalidRequirement("invalid requirement: %r" % raw)
    extras = [e.strip() for e in (match.group("extras") or "").split(",") if e.strip()]
    for extra in extras:
        if not is_valid_name(extra):
            raise InvalidRequirement("invalid extra %r in %r" % (extra, raw))
    spec_text = (match.group("spec") or "").strip()
    try:
        spec = SpecifierSet(spec_text)
    except InvalidSpecifier as exc:
        raise InvalidRequirement(str(exc)) from None
    marker = (match.group("marker") or "").strip()
    if marker:
        try:
            parse_marker(marker)
        except InvalidMarker as exc:
            raise InvalidRequirement(str(exc)) from None
    return Requirement(
        name=match.group("name"),
        extras=extras,
        specifier=spec,
        url=match.group("url"),
        marker=marker,
        raw=raw,
        source=source,
        line=line,
        group=group,
    )


def try_parse_requirement(text: str, **kwargs: object) -> Optional[Requirement]:
    try:
        return parse_requirement(text, **kwargs)  # type: ignore[arg-type]
    except InvalidRequirement:
        return None
