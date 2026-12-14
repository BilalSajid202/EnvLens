"""TOML loading with a vendored fallback (C-05).

On Python 3.11+ the stdlib :mod:`tomllib` is used. On older hosts a small
pure-Python reader handles the TOML 1.0 subset found in real project files:
tables, arrays of tables, dotted keys, all string forms, integers, floats,
booleans, dates (kept as strings), arrays and inline tables.

Licence: original code, MIT (part of EnvLens).
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Set, Tuple

import importlib

_tomllib: Any
try:  # pragma: no cover - depends on host version (stdlib on 3.11+)
    _tomllib = importlib.import_module("tomllib")
except ImportError:  # pragma: no cover
    _tomllib = None


class TOMLDecodeError(ValueError):
    def __init__(self, msg: str, line: int = 0, col: int = 0) -> None:
        super().__init__("%s (line %d, column %d)" % (msg, line, col))
        self.msg = msg
        self.lineno = line
        self.colno = col


def loads(text: str, *, force_vendored: bool = False) -> Dict[str, Any]:
    if _tomllib is not None and not force_vendored:
        try:
            return dict(_tomllib.loads(text))
        except _tomllib.TOMLDecodeError as exc:
            line = getattr(exc, "lineno", 0) or _line_from_message(str(exc))
            col = getattr(exc, "colno", 0)
            raise TOMLDecodeError(str(exc).split(" (at")[0], line, col) from None
    return _Parser(text).parse()


def _line_from_message(msg: str) -> int:
    match = re.search(r"line (\d+)", msg)
    return int(match.group(1)) if match else 0


_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")
_NUMBER = re.compile(
    r"[+-]?(?:0x[0-9A-Fa-f_]+|0o[0-7_]+|0b[01_]+|inf|nan|"
    r"(?:\d[\d_]*)(?:\.\d[\d_]*)?(?:[eE][+-]?\d[\d_]*)?)"
)
_DATETIME = re.compile(
    r"\d{4}-\d{2}-\d{2}(?:[Tt ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:[Zz]|[+-]\d{2}:\d{2})?)?"
    r"|\d{2}:\d{2}:\d{2}(?:\.\d+)?"
)
_ESCAPES = {"b": "\b", "t": "\t", "n": "\n", "f": "\f", "r": "\r", '"': '"', "\\": "\\", "e": "\x1b"}


class _Parser:
    def __init__(self, text: str) -> None:
        self.s = text.replace("\r\n", "\n")
        self.i = 0
        self.root: Dict[str, Any] = {}
        self.current: Dict[str, Any] = self.root
        self.defined: Set[Tuple[str, ...]] = set()

    # -- position helpers -----------------------------------------------------------
    def error(self, msg: str) -> TOMLDecodeError:
        line = self.s.count("\n", 0, self.i) + 1
        col = self.i - (self.s.rfind("\n", 0, self.i) + 1) + 1
        return TOMLDecodeError(msg, line, col)

    def peek(self, n: int = 1) -> str:
        return self.s[self.i : self.i + n]

    def skip_ws(self) -> None:
        while self.i < len(self.s) and self.s[self.i] in " \t":
            self.i += 1

    def skip_comment(self) -> None:
        if self.peek() == "#":
            while self.i < len(self.s) and self.s[self.i] != "\n":
                self.i += 1

    def skip_ws_nl_comments(self) -> None:
        while self.i < len(self.s):
            ch = self.s[self.i]
            if ch in " \t\n":
                self.i += 1
            elif ch == "#":
                self.skip_comment()
            else:
                break

    def expect_eol(self) -> None:
        self.skip_ws()
        self.skip_comment()
        if self.i < len(self.s) and self.s[self.i] != "\n":
            raise self.error("expected end of line")

    # -- document -------------------------------------------------------------------
    def parse(self) -> Dict[str, Any]:
        while True:
            self.skip_ws_nl_comments()
            if self.i >= len(self.s):
                return self.root
            if self.peek(2) == "[[":
                self.i += 2
                self.array_table(self.parse_key())
            elif self.peek() == "[":
                self.i += 1
                self.table(self.parse_key())
            else:
                self.key_value(self.current)
            self.expect_eol()

    def table(self, key: List[str]) -> None:
        self.skip_ws()
        if self.peek() != "]":
            raise self.error("expected ']'")
        self.i += 1
        path = tuple(key)
        if path in self.defined:
            raise self.error("table %s defined twice" % ".".join(key))
        self.defined.add(path)
        self.current = self._descend(self.root, key)

    def array_table(self, key: List[str]) -> None:
        self.skip_ws()
        if self.peek(2) != "]]":
            raise self.error("expected ']]'")
        self.i += 2
        parent = self._descend(self.root, key[:-1])
        arr = parent.setdefault(key[-1], [])
        if not isinstance(arr, list):
            raise self.error("%s is not an array of tables" % ".".join(key))
        new: Dict[str, Any] = {}
        arr.append(new)
        self.current = new

    def _descend(self, node: Dict[str, Any], key: List[str]) -> Dict[str, Any]:
        for part in key:
            nxt = node.setdefault(part, {})
            if isinstance(nxt, list):
                nxt = nxt[-1]
            if not isinstance(nxt, dict):
                raise self.error("key %s is not a table" % part)
            node = nxt
        return node

    def key_value(self, target: Dict[str, Any]) -> None:
        key = self.parse_key()
        self.skip_ws()
        if self.peek() != "=":
            raise self.error("expected '='")
        self.i += 1
        self.skip_ws()
        value = self.parse_value()
        parent = self._descend(target, key[:-1])
        if key[-1] in parent:
            raise self.error("duplicate key %s" % ".".join(key))
        parent[key[-1]] = value

    def parse_key(self) -> List[str]:
        parts: List[str] = []
        while True:
            self.skip_ws()
            ch = self.peek()
            if ch == '"':
                parts.append(self.basic_string())
            elif ch == "'":
                parts.append(self.literal_string())
            else:
                match = _BARE_KEY.match(self.s, self.i)
                if not match:
                    raise self.error("invalid key")
                parts.append(match.group(0))
                self.i = match.end()
            self.skip_ws()
            if self.peek() == ".":
                self.i += 1
                continue
            return parts

    # -- values ---------------------------------------------------------------------
    def parse_value(self) -> Any:
        ch = self.peek()
        if self.peek(3) in ('"""', "'''"):
            return self.multiline_string(self.peek(3))
        if ch == '"':
            return self.basic_string()
        if ch == "'":
            return self.literal_string()
        if ch == "[":
            return self.array()
        if ch == "{":
            return self.inline_table()
        for word, value in (("true", True), ("false", False)):
            if self.s.startswith(word, self.i):
                self.i += len(word)
                return value
        match = _DATETIME.match(self.s, self.i)
        if match:
            self.i = match.end()
            return match.group(0)
        match = _NUMBER.match(self.s, self.i)
        if match and match.group(0):
            self.i = match.end()
            return self._number(match.group(0))
        raise self.error("invalid value")

    def _number(self, text: str) -> Any:
        clean = text.replace("_", "")
        sign = -1 if clean.startswith("-") else 1
        body = clean.lstrip("+-")
        if body in ("inf", "nan"):
            return sign * float(body)
        if body.startswith(("0x", "0o", "0b")):
            return sign * int(body, {"x": 16, "o": 8, "b": 2}[body[1]])
        if any(c in body for c in ".eE"):
            return float(clean)
        return int(clean)

    def basic_string(self) -> str:
        self.i += 1
        out: List[str] = []
        while True:
            if self.i >= len(self.s) or self.s[self.i] == "\n":
                raise self.error("unterminated string")
            ch = self.s[self.i]
            if ch == '"':
                self.i += 1
                return "".join(out)
            if ch == "\\":
                out.append(self._escape())
                continue
            out.append(ch)
            self.i += 1

    def _escape(self) -> str:
        code = self.s[self.i + 1 : self.i + 2]
        if code in _ESCAPES:
            self.i += 2
            return _ESCAPES[code]
        if code in ("u", "U"):
            width = 4 if code == "u" else 8
            hexpart = self.s[self.i + 2 : self.i + 2 + width]
            self.i += 2 + width
            return chr(int(hexpart, 16))
        raise self.error("invalid escape")

    def literal_string(self) -> str:
        end = self.s.find("'", self.i + 1)
        nl = self.s.find("\n", self.i + 1)
        if end == -1 or (nl != -1 and nl < end):
            raise self.error("unterminated literal string")
        value = self.s[self.i + 1 : end]
        self.i = end + 1
        return value

    def multiline_string(self, delim: str) -> str:
        self.i += 3
        if self.peek() == "\n":
            self.i += 1
        out: List[str] = []
        while True:
            if self.i >= len(self.s):
                raise self.error("unterminated multi-line string")
            if self.s.startswith(delim, self.i):
                # Allow up to two quote chars directly before the closing delimiter.
                extra = 0
                while self.s.startswith(delim[0], self.i + 3 + extra) and extra < 2:
                    extra += 1
                out.append(delim[0] * extra)
                self.i += 3 + extra
                return "".join(out)
            ch = self.s[self.i]
            if delim == '"""' and ch == "\\":
                nxt = self.s[self.i + 1 : self.i + 2]
                if nxt in (" ", "\t", "\n"):
                    j = self.i + 1
                    while j < len(self.s) and self.s[j] in " \t\n":
                        j += 1
                    self.i = j
                    continue
                out.append(self._escape())
                continue
            out.append(ch)
            self.i += 1

    def array(self) -> List[Any]:
        self.i += 1
        items: List[Any] = []
        while True:
            self.skip_ws_nl_comments()
            if self.peek() == "]":
                self.i += 1
                return items
            items.append(self.parse_value())
            self.skip_ws_nl_comments()
            if self.peek() == ",":
                self.i += 1
            elif self.peek() != "]":
                raise self.error("expected ',' or ']' in array")

    def inline_table(self) -> Dict[str, Any]:
        self.i += 1
        table: Dict[str, Any] = {}
        self.skip_ws()
        if self.peek() == "}":
            self.i += 1
            return table
        while True:
            self.key_value(table)
            self.skip_ws()
            if self.peek() == ",":
                self.i += 1
                continue
            if self.peek() == "}":
                self.i += 1
                return table
            raise self.error("expected ',' or '}' in inline table")


def load_file(path: str, max_bytes: int = 5 * 1024 * 1024) -> Tuple[Dict[str, Any], str]:
    """Read and parse ``path``; return (data, text). Raises OSError/TOMLDecodeError."""
    import os

    if os.path.getsize(path) > max_bytes:
        raise TOMLDecodeError("file larger than %d bytes" % max_bytes)
    with open(path, "rb") as fh:
        text = fh.read().decode("utf-8-sig", errors="replace")
    return loads(text), text
