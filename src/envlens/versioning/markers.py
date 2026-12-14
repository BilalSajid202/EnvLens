"""PEP 508 environment markers: tokenizer, parser and evaluator.

Markers are evaluated against the *target* interpreter's environment, which
:func:`environment_from_facts` builds from probe facts.
"""

from __future__ import annotations

import platform
import re
import sys
from typing import Any, Dict, List, Optional, Tuple, Union, cast

from .version import InvalidVersion, Version

VARIABLES = {
    "python_version",
    "python_full_version",
    "os_name",
    "sys_platform",
    "platform_release",
    "platform_system",
    "platform_version",
    "platform_machine",
    "platform_python_implementation",
    "implementation_name",
    "implementation_version",
    "extra",
    "dependency_groups",
    "extras",
    # Legacy aliases accepted by pip.
    "os.name",
    "sys.platform",
    "platform.version",
    "platform.machine",
    "platform.python_implementation",
    "python_implementation",
}
_ALIASES = {
    "os.name": "os_name",
    "sys.platform": "sys_platform",
    "platform.version": "platform_version",
    "platform.machine": "platform_machine",
    "platform.python_implementation": "platform_python_implementation",
    "python_implementation": "platform_python_implementation",
}
_VERSION_VARS = {"python_version", "python_full_version", "implementation_version", "platform_release"}

_TOKEN_RE = re.compile(
    r"""
    \s*(?:
      (?P<lparen>\()|(?P<rparen>\))|
      (?P<op>===|==|!=|<=|>=|~=|<|>|not\s+in\b|in\b)|
      (?P<bool>and\b|or\b)|
      (?P<str>'[^']*'|"[^"]*")|
      (?P<var>[A-Za-z_][A-Za-z0-9_.]*)
    )
    """,
    re.VERBOSE,
)


class InvalidMarker(ValueError):
    pass


Node = Union[Tuple[str, Any, Any], Tuple[str, str, str, str]]


def _tokenize(text: str) -> List[Tuple[str, str]]:
    tokens: List[Tuple[str, str]] = []
    pos = 0
    text = text.strip()
    while pos < len(text):
        match = _TOKEN_RE.match(text, pos)
        if not match or match.end() == pos:
            raise InvalidMarker("unexpected text at %d in marker %r" % (pos, text))
        kind = match.lastgroup or ""
        value = match.group(kind)
        if kind == "op":
            value = re.sub(r"\s+", " ", value)
        tokens.append((kind, value))
        pos = match.end()
        while pos < len(text) and text[pos].isspace():
            pos += 1
    return tokens


class _Parser:
    def __init__(self, tokens: List[Tuple[str, str]]) -> None:
        self.tokens = tokens
        self.i = 0

    def peek(self) -> Optional[Tuple[str, str]]:
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def take(self) -> Tuple[str, str]:
        tok = self.peek()
        if tok is None:
            raise InvalidMarker("unexpected end of marker")
        self.i += 1
        return tok

    def parse(self) -> Node:
        node = self.parse_or()
        if self.peek() is not None:
            raise InvalidMarker("unexpected token %r" % (self.peek(),))
        return node

    def parse_or(self) -> Node:
        left = self.parse_and()
        while self.peek() == ("bool", "or"):
            self.take()
            left = ("or", left, self.parse_and())
        return left

    def parse_and(self) -> Node:
        left = self.parse_atom()
        while self.peek() == ("bool", "and"):
            self.take()
            left = ("and", left, self.parse_atom())
        return left

    def parse_atom(self) -> Node:
        tok = self.peek()
        if tok and tok[0] == "lparen":
            self.take()
            node = self.parse_or()
            if self.take()[0] != "rparen":
                raise InvalidMarker("missing ')'")
            return node
        lhs = self.parse_value()
        kind, op = self.take()
        if kind != "op":
            raise InvalidMarker("expected operator, got %r" % op)
        rhs = self.parse_value()
        return ("cmp", lhs, op, rhs)

    def parse_value(self) -> str:
        kind, value = self.take()
        if kind == "str":
            return "s:" + value[1:-1]
        if kind == "var":
            if value not in VARIABLES:
                raise InvalidMarker("unknown marker variable %r" % value)
            return "v:" + _ALIASES.get(value, value)
        raise InvalidMarker("expected value, got %r" % value)


def parse_marker(text: str) -> Node:
    return _Parser(_tokenize(text)).parse()


def _resolve(value: str, env: Dict[str, Any]) -> Tuple[str, Any]:
    if value.startswith("s:"):
        return ("str", value[2:])
    name = value[2:]
    return (name, env.get(name, ""))


def _normalize_extra(value: str) -> str:
    return re.sub(r"[-_.]+", "-", value).lower()


def _compare(lhs: Tuple[str, Any], op: str, rhs: Tuple[str, Any]) -> bool:
    lname, lval = lhs
    rname, rval = rhs
    if lname == "extra" or rname == "extra":
        lval = _normalize_extra(lval) if isinstance(lval, str) else lval
        rval = _normalize_extra(rval) if isinstance(rval, str) else rval
    if isinstance(lval, (set, frozenset, list)) or isinstance(rval, (set, frozenset, list)):
        if op == "in":
            return lval in rval
        if op == "not in":
            return lval not in rval
    if op in ("in", "not in"):
        result = str(lval) in str(rval)
        return result if op == "in" else not result
    if lname in _VERSION_VARS or rname in _VERSION_VARS:
        try:
            from .specifiers import Specifier

            if lname in _VERSION_VARS:
                return Specifier(op + str(rval)).contains(Version(str(lval)))
            mirrored = {"<": ">", ">": "<", "<=": ">=", ">=": "<="}.get(op, op)
            return Specifier(mirrored + str(lval)).contains(Version(str(rval)))
        except (InvalidVersion, ValueError):
            pass
    left, right = str(lval), str(rval)
    ops = {
        "==": left == right,
        "!=": left != right,
        "<": left < right,
        ">": left > right,
        "<=": left <= right,
        ">=": left >= right,
        "===": left == right,
        "~=": left == right,
    }
    return ops.get(op, False)


def evaluate(node: Node, env: Dict[str, Any]) -> bool:
    tag = node[0]
    if tag in ("and", "or"):
        left, right = cast(Node, node[1]), cast(Node, node[2])
        if tag == "and":
            return evaluate(left, env) and evaluate(right, env)
        return evaluate(left, env) or evaluate(right, env)
    _, lhs, op, rhs = node  # type: ignore[misc]
    return _compare(_resolve(lhs, env), op, _resolve(rhs, env))


def evaluate_marker(text: str, env: Dict[str, Any]) -> bool:
    """Evaluate ``text``; invalid markers evaluate to True (fail open, never hide deps)."""
    if not text or not text.strip():
        return True
    try:
        return evaluate(parse_marker(text), env)
    except InvalidMarker:
        return True


def default_environment() -> Dict[str, Any]:
    """Marker environment of the *host* interpreter."""
    impl = sys.implementation
    iv = impl.version
    impl_version = "%d.%d.%d" % (iv.major, iv.minor, iv.micro)
    if iv.releaselevel != "final":
        impl_version += iv.releaselevel[0] + str(iv.serial)
    return {
        "implementation_name": impl.name,
        "implementation_version": impl_version,
        "os_name": __import__("os").name,
        "platform_machine": platform.machine(),
        "platform_release": platform.release(),
        "platform_system": platform.system(),
        "platform_version": platform.version(),
        "python_full_version": platform.python_version(),
        "platform_python_implementation": platform.python_implementation(),
        "python_version": ".".join(platform.python_version_tuple()[:2]),
        "sys_platform": sys.platform,
        "extra": "",
    }


def environment_from_facts(facts: Dict[str, Any]) -> Dict[str, Any]:
    """Marker environment for a target interpreter, from probe facts."""
    env = default_environment()
    markers = facts.get("markers") or {}
    if isinstance(markers, dict):
        env.update({k: v for k, v in markers.items() if isinstance(v, str)})
    env["extra"] = ""
    return env
