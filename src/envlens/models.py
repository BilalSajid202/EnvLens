"""Core data model shared by every EnvLens component.

Everything that crosses a component or process boundary is one of these
dataclasses and serialises to the ``report.v1`` contract (§7.1) via
:meth:`to_dict`. Field names are part of the public contract: only add,
never rename or remove within a major version (NFR-COMP-002).
"""

from __future__ import annotations

import enum
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple


class Severity(str, enum.Enum):
    """FR-RULE-006 severities, ordered from most to least severe."""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"

    @property
    def rank(self) -> int:
        return {"error": 0, "warning": 1, "info": 2}[self.value]

    @classmethod
    def parse(cls, value: str) -> "Severity":
        try:
            return cls(value.lower())
        except ValueError:
            raise ValueError("unknown severity: %r" % value) from None


class Confidence(str, enum.Enum):
    CERTAIN = "certain"
    LIKELY = "likely"
    POSSIBLE = "possible"


class Mode(str, enum.Enum):
    FULL = "full"
    STATIC = "static"
    LIMITED = "limited"


# Run-context identifiers (§3.3).
RC_NB = "RC-NB"
RC_RUN = "RC-RUN"
RC_DBG = "RC-DBG"
RC_TEST = "RC-TEST"
RC_TERM = "RC-TERM"
RC_SHEBANG = "RC-SHEBANG"
RC_PROJECT = "RC-PROJECT"
RC_CLI = "RC-CLI"
ALL_CONTEXTS = (RC_NB, RC_RUN, RC_DBG, RC_TEST, RC_TERM, RC_SHEBANG, RC_PROJECT, RC_CLI)


@dataclass
class Location:
    """§7.2: 1-based lines, 0-based columns."""

    file: str
    line: int = 1
    column: int = 0
    end_line: Optional[int] = None
    end_column: Optional[int] = None
    cell_index: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {"file": self.file, "line": self.line, "column": self.column}
        data["end_line"] = self.end_line if self.end_line is not None else self.line
        data["end_column"] = self.end_column if self.end_column is not None else self.column
        if self.cell_index is not None:
            data["cell_index"] = self.cell_index
        return data

    def sort_key(self) -> Tuple[Any, ...]:
        return (self.file, self.cell_index or -1, self.line, self.column)


@dataclass
class Distribution:
    """An installed distribution as seen by the probe or static inspector."""

    name: str
    version: str
    normalized: str = ""
    location: str = ""
    installer: str = ""
    requires: List[str] = field(default_factory=list)
    top_level: List[str] = field(default_factory=list)
    editable: bool = False
    metadata_dir: str = ""

    def __post_init__(self) -> None:
        if not self.normalized:
            from .versioning.requirements import canonicalize_name

            self.normalized = canonicalize_name(self.name)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Distribution":
        return cls(
            name=str(data.get("name", "")),
            version=str(data.get("version", "")),
            normalized=str(data.get("normalized", "")),
            location=str(data.get("location", "")),
            installer=str(data.get("installer", "")),
            requires=[str(r) for r in data.get("requires", []) or []],
            top_level=[str(t) for t in data.get("top_level", []) or []],
            editable=bool(data.get("editable", False)),
            metadata_dir=str(data.get("metadata_dir", "")),
        )

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Interpreter:
    """A target interpreter and everything EnvLens learned about it."""

    ref: str
    path: str
    real_path: str = ""
    version: str = ""
    implementation: str = ""
    arch: str = ""
    kind: str = "unknown"  # venv | conda | system | pyenv | store-stub | uv | poetry | pdm | ...
    manager: str = "pip"
    health: str = "unknown"  # ok | static | missing | broken | not-analysed
    prefix: str = ""
    base_prefix: str = ""
    mode: str = Mode.FULL.value
    name: str = ""
    # Not serialised in the slim contract form, but available to checks.
    facts: Dict[str, Any] = field(default_factory=dict, repr=False)
    distributions: List[Distribution] = field(default_factory=list, repr=False)
    importable: List[str] = field(default_factory=list, repr=False)
    notes: List[str] = field(default_factory=list)

    @property
    def version_tuple(self) -> Tuple[Any, ...]:
        parts = []
        for piece in (self.version or "").split(".")[:3]:
            digits = "".join(ch for ch in piece if ch.isdigit())
            parts.append(int(digits) if digits else 0)
        return tuple(parts)

    @property
    def display_name(self) -> str:
        if self.name:
            label = self.name
        else:
            label = self.path
        return "%s (Python %s)" % (label, self.version) if self.version else label

    def dist_index(self) -> Dict[str, Distribution]:
        return {d.normalized: d for d in self.distributions}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ref": self.ref,
            "path": self.path,
            "real_path": self.real_path,
            "version": self.version,
            "implementation": self.implementation,
            "arch": self.arch,
            "kind": self.kind,
            "manager": self.manager,
            "health": self.health,
            "prefix": self.prefix,
            "mode": self.mode,
            "name": self.name,
            "distribution_count": len(self.distributions),
            "notes": list(self.notes),
        }


@dataclass
class Context:
    """A run context resolved to one interpreter (§3.3)."""

    id: str
    interpreter_ref: Optional[str]
    source: str
    confidence: str = Confidence.CERTAIN.value
    path: str = ""
    detail: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "interpreter_ref": self.interpreter_ref,
            "source": self.source,
            "confidence": self.confidence,
            "path": self.path,
            "detail": self.detail,
        }


@dataclass
class FixStep:
    """One command of a fix plan.

    ``kind`` is ``command`` (an argv EnvLens may run), ``editor`` (an action
    only the editor can perform, e.g. selecting an interpreter) or
    ``builtin`` (a file operation EnvLens performs itself, e.g. removing a
    kernelspec folder after confirmation).
    """

    description: str
    argv: List[str] = field(default_factory=list)
    kind: str = "command"
    cwd: Optional[str] = None
    shell_rendered: Dict[str, str] = field(default_factory=dict)
    undo_argv: List[str] = field(default_factory=list)
    verify: Dict[str, str] = field(default_factory=dict)
    editor_action: Optional[str] = None
    builtin_action: Optional[str] = None
    builtin_args: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        undo_rendered = {}
        if self.undo_argv:
            from .fix.shells import render_all

            undo_rendered = render_all(self.undo_argv)
        data["undo_rendered"] = undo_rendered
        return data


@dataclass
class FixPlan:
    ref: str
    target_interpreter_ref: Optional[str]
    title: str
    steps: List[FixStep] = field(default_factory=list)
    requires_restart: List[str] = field(default_factory=list)
    risk: str = "low"
    manager: str = "pip"
    finding_ids: List[str] = field(default_factory=list)
    alternative: bool = False
    note: str = ""
    after: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ref": self.ref,
            "target_interpreter_ref": self.target_interpreter_ref,
            "title": self.title,
            "steps": [s.to_dict() for s in self.steps],
            "requires_restart": list(self.requires_restart),
            "risk": self.risk,
            "manager": self.manager,
            "finding_ids": list(self.finding_ids),
            "alternative": self.alternative,
            "note": self.note,
            "after": self.after,
        }

    @property
    def runnable(self) -> bool:
        return any(s.kind in ("command", "builtin") for s in self.steps)


@dataclass
class Finding:
    id: str
    severity: str
    title: str
    explain: str = ""
    sign: str = ""
    confidence: str = Confidence.CERTAIN.value
    rule_id: Optional[str] = None
    evidence: List[str] = field(default_factory=list)
    location: Optional[Location] = None
    contexts: List[str] = field(default_factory=list)
    interpreter_ref: Optional[str] = None
    fix_plan_ref: Optional[str] = None
    alternative_plan_refs: List[str] = field(default_factory=list)
    suppressed: bool = False
    source: str = "builtin"  # builtin | rulepack | local
    data: Dict[str, Any] = field(default_factory=dict)

    def sort_key(self) -> Tuple[Any, ...]:
        sev = Severity(self.severity).rank if self.severity in ("error", "warning", "info") else 9
        loc = self.location.sort_key() if self.location else ("", -1, 0, 0)
        return (sev, self.id, loc, self.interpreter_ref or "", self.title)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "rule_id": self.rule_id or self.id,
            "severity": self.severity,
            "confidence": self.confidence,
            "title": self.title,
            "explain": self.explain,
            "sign": self.sign,
            "evidence": list(self.evidence),
            "location": self.location.to_dict() if self.location else None,
            "contexts": sorted(set(self.contexts)),
            "interpreter_ref": self.interpreter_ref,
            "fix_plan_ref": self.fix_plan_ref,
            "alternative_plan_refs": list(self.alternative_plan_refs),
            "suppressed": self.suppressed,
            "source": self.source,
            "data": self.data,
        }


@dataclass
class EngineError:
    """An EnvLens-internal problem (EL9xx), reported as data (§5.1 #6)."""

    id: str
    message: str
    detail: str = ""
    interpreter_ref: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Report:
    engine_version: str
    rulepack_version: str
    run_id: str
    mode: str
    root: str = ""
    project_name: str = ""
    contexts: List[Context] = field(default_factory=list)
    interpreters: List[Interpreter] = field(default_factory=list)
    findings: List[Finding] = field(default_factory=list)
    fix_plans: List[FixPlan] = field(default_factory=list)
    errors: List[EngineError] = field(default_factory=list)
    timings: Dict[str, float] = field(default_factory=dict)
    analysis: Dict[str, Any] = field(default_factory=dict)
    simulated: bool = False

    def visible_findings(self, include_suppressed: bool = False) -> List[Finding]:
        return [f for f in self.findings if include_suppressed or not f.suppressed]

    def counts(self) -> Dict[str, int]:
        counts = {"error": 0, "warning": 0, "info": 0}
        for finding in self.visible_findings():
            counts[finding.severity] = counts.get(finding.severity, 0) + 1
        return counts

    def interpreter(self, ref: Optional[str]) -> Optional[Interpreter]:
        for interp in self.interpreters:
            if interp.ref == ref:
                return interp
        return None

    def plan(self, ref: Optional[str]) -> Optional[FixPlan]:
        for plan in self.fix_plans:
            if plan.ref == ref:
                return plan
        return None

    def sort(self) -> None:
        """FR-RULE-003: deterministic ordering."""
        self.findings.sort(key=lambda f: f.sort_key())
        self.errors.sort(key=lambda e: (e.id, e.message))
        self.contexts.sort(key=lambda c: (c.id, c.path))

    def to_dict(self) -> Dict[str, Any]:
        from ._version import REPORT_SCHEMA

        return {
            "schema": REPORT_SCHEMA,
            "engine_version": self.engine_version,
            "rulepack_version": self.rulepack_version,
            "run_id": self.run_id,
            "mode": self.mode,
            "simulated": self.simulated,
            "root": self.root,
            "project_name": self.project_name,
            "summary": self.counts(),
            "contexts": [c.to_dict() for c in self.contexts],
            "interpreters": [i.to_dict() for i in self.interpreters],
            "findings": [f.to_dict() for f in self.findings],
            "fix_plans": [p.to_dict() for p in self.fix_plans],
            "errors": [e.to_dict() for e in self.errors],
            "timings": {k: round(v, 1) for k, v in sorted(self.timings.items())},
            "analysis": self.analysis,
        }
