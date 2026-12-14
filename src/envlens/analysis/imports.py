"""Static import extraction with ``ast`` (FR-PY-010, -011, -018, -019).

User code is parsed, never imported or executed (C-04).
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set

UNCONDITIONAL = "unconditional"
OPTIONAL = "optional"
TYPE_ONLY = "type_only"
LAZY = "lazy"
CONDITIONAL = "conditional"

_IMPORT_ERRORS = {"ImportError", "ModuleNotFoundError", "Exception", "BaseException"}
_CONDITION_NAMES = {
    "sys.platform",
    "sys.version_info",
    "platform.system",
    "os.name",
    "platform.machine",
    "sys.implementation",
}
_SUPPRESS_LINE = re.compile(r"#\s*envlens:\s*ignore(?:\[([A-Z0-9, ]+)\])?")
_SUPPRESS_FILE = re.compile(r"#\s*envlens:\s*ignore-file(?:\[([A-Z0-9, ]+)\])?")


@dataclass
class ImportRef:
    module: str  # full dotted name
    top: str  # top-level name
    line: int
    column: int
    end_column: int
    guard: str = UNCONDITIONAL
    names: List[str] = field(default_factory=list)  # for `from x import a, b`


@dataclass
class DynamicImport:
    module: str
    line: int
    column: int


@dataclass
class FileImports:
    path: str
    imports: List[ImportRef] = field(default_factory=list)
    dynamic: List[DynamicImport] = field(default_factory=list)
    syntax_error: Optional[str] = None
    syntax_error_line: int = 0
    line_suppressions: Dict[int, Optional[Set[str]]] = field(default_factory=dict)
    file_suppressions: Optional[Set[str]] = None  # None = not suppressed; empty set = all IDs

    def suppressed(self, finding_id: str, line: Optional[int]) -> bool:
        if self.file_suppressions is not None and (not self.file_suppressions or finding_id in self.file_suppressions):
            return True
        if line is not None and line in self.line_suppressions:
            ids = self.line_suppressions[line]
            return ids is None or finding_id in ids
        return False


def _dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return base + "." + node.attr if base else node.attr
    if isinstance(node, ast.Call):
        return _dotted(node.func)
    return ""


def _is_type_checking(test: ast.AST) -> bool:
    name = _dotted(test)
    return name in ("TYPE_CHECKING", "typing.TYPE_CHECKING", "t.TYPE_CHECKING")


def _is_platform_condition(test: ast.AST) -> bool:
    for node in ast.walk(test):
        if _dotted(node) in _CONDITION_NAMES:
            return True
    return False


def _handler_catches_import(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(_dotted(t).split(".")[-1] in _IMPORT_ERRORS for t in types)


class _Visitor(ast.NodeVisitor):
    def __init__(self, result: FileImports) -> None:
        self.result = result
        self.guards: List[str] = []

    def current_guard(self) -> str:
        # Precedence: type-only > optional > lazy > conditional > unconditional.
        for guard in (TYPE_ONLY, OPTIONAL, LAZY, CONDITIONAL):
            if guard in self.guards:
                return guard
        return UNCONDITIONAL

    def _with(self, guard: Optional[str], nodes: Sequence[ast.AST]) -> None:
        if guard:
            self.guards.append(guard)
        for node in nodes:
            self.visit(node)
        if guard:
            self.guards.pop()

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self._add(alias.name, node, [])

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.level and node.level > 0:
            return  # relative imports are first-party by definition (FR-PY-012)
        if node.module:
            self._add(node.module, node, [a.name for a in node.names])

    def _add(self, module: str, node: ast.AST, names: List[str]) -> None:
        if module == "__future__":
            return
        col = getattr(node, "col_offset", 0)
        end_col = getattr(node, "end_col_offset", None) or col + len("import " + module)
        self.result.imports.append(
            ImportRef(
                module=module,
                top=module.split(".")[0],
                line=getattr(node, "lineno", 1),
                column=col,
                end_column=end_col,
                guard=self.current_guard(),
                names=names,
            )
        )

    def visit_Try(self, node: ast.AST) -> None:
        handlers = getattr(node, "handlers", [])
        guard = OPTIONAL if any(_handler_catches_import(h) for h in handlers) else None
        self._with(guard, list(getattr(node, "body", [])))
        for h in handlers:
            self._with(None, list(h.body))
        self._with(None, list(getattr(node, "orelse", [])) + list(getattr(node, "finalbody", [])))

    visit_TryStar = visit_Try

    def visit_If(self, node: ast.If) -> None:
        if _is_type_checking(node.test):
            self._with(TYPE_ONLY, list(node.body))
            self._with(None, list(node.orelse))
        elif _is_platform_condition(node.test):
            self._with(CONDITIONAL, list(node.body) + list(node.orelse))
        else:
            self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.AST) -> None:
        self._with(LAZY, list(getattr(node, "body", [])))

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Call(self, node: ast.Call) -> None:
        name = _dotted(node.func)
        if name in ("importlib.import_module", "import_module", "__import__") and node.args:
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                self.result.dynamic.append(DynamicImport(arg.value, node.lineno, node.col_offset))
        self.generic_visit(node)


def parse_suppressions(source: str, result: FileImports) -> None:
    lines = source.splitlines()
    for line in lines[:10]:
        match = _SUPPRESS_FILE.search(line)
        if match:
            ids = {i.strip() for i in (match.group(1) or "").split(",") if i.strip()}
            result.file_suppressions = (result.file_suppressions or set()) | ids
            if not ids:
                result.file_suppressions = set()
    for number, line in enumerate(lines, start=1):
        if "envlens:" not in line or _SUPPRESS_FILE.search(line):
            continue
        match = _SUPPRESS_LINE.search(line)
        if match:
            ids = {i.strip() for i in (match.group(1) or "").split(",") if i.strip()}
            result.line_suppressions[number] = ids or None


def extract_imports(source: str, path: str = "<string>") -> FileImports:
    result = FileImports(path=path)
    parse_suppressions(source, result)
    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError as exc:
        result.syntax_error = "%s (line %s)" % (exc.msg, exc.lineno)
        result.syntax_error_line = exc.lineno or 1
        return result
    except (ValueError, RecursionError, MemoryError) as exc:
        result.syntax_error = "%s: %s" % (type(exc).__name__, exc)
        return result
    try:
        _Visitor(result).visit(tree)
    except RecursionError:
        result.syntax_error = "file nests too deeply to analyse"
    return result


def read_source(path: str, max_bytes: int = 2 * 1024 * 1024) -> str:
    """Read a .py file honouring PEP 263 encodings; raises ValueError if oversize."""
    import io
    import os
    import tokenize

    if os.path.getsize(path) > max_bytes:
        raise ValueError("file larger than %d bytes" % max_bytes)
    with open(path, "rb") as fh:
        data = fh.read()
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
        return data.decode(encoding)
    except (SyntaxError, LookupError, UnicodeDecodeError):
        return data.decode("utf-8", errors="replace")
