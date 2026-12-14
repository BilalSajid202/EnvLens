"""Import and manifest checks: EL301–EL306, EL320–EL322, EL390–EL396."""

from __future__ import annotations

import os
from typing import Dict, List, Optional, Set, Tuple

from .. import catalog
from ..analysis import CONDITIONAL, LAZY, OPTIONAL, TYPE_ONLY
from ..analysis.stdlib import BACKPORTS, all_known_stdlib, availability_note, stdlib_for
from ..models import Finding, Interpreter, Location
from ..versioning import SpecifierSet, canonicalize_name, environment_from_facts, evaluate_marker
from .context import CheckContext, SourceFile

#: Stdlib names that are imported indirectly by almost everything; shadowing them breaks
#: programs even when the project never imports them itself.
_FRAGILE_STDLIB = {
    "random",
    "string",
    "types",
    "typing",
    "copy",
    "re",
    "json",
    "logging",
    "email",
    "socket",
    "select",
    "signal",
    "inspect",
    "token",
    "tokenize",
    "abc",
    "enum",
    "functools",
    "collections",
    "operator",
    "io",
    "os",
    "site",
    "secrets",
    "queue",
    "calendar",
    "datetime",
    "math",
    "statistics",
    "array",
    "code",
    "platform",
    "numbers",
    "warnings",
    "weakref",
    "struct",
    "selectors",
    "ssl",
    "http",
    "csv",
}


def _location(src: SourceFile, line: int, column: int, end_column: int) -> Location:
    file = src.notebook.path if src.notebook else src.path
    return Location(
        file=file, line=line, column=column, end_line=line, end_column=end_column, cell_index=src.cell_index
    )


def import_to_distribution(name: str, interp: Optional[Interpreter], import_map: Dict[str, str]) -> Optional[str]:
    """FR-PY-014: installed metadata first, then curated map; ``None`` if unknown."""
    if interp is not None:
        for dist in interp.distributions:
            if name in dist.top_level:
                return dist.name
    return import_map.get(name)


class ImportChecker:
    def __init__(self, ctx: CheckContext) -> None:
        self.ctx = ctx
        self.import_map = dict(ctx.rulepack.import_map)
        self.import_map.update(ctx.config.import_map)
        self.known_stdlib = all_known_stdlib()
        self.used_dists: Set[str] = set()
        self.used_imports: Dict[str, List[Location]] = {}

    def stdlib(self, interp: Interpreter) -> Set[str]:
        return stdlib_for(interp.version_tuple, interp.facts.get("stdlib_module_names")) | set(
            interp.facts.get("builtin_module_names") or []
        )

    def run(self) -> List[Finding]:
        out: List[Finding] = []
        for src in self.ctx.sources:
            out += self.check_source(src)
        out += self.check_shadowing()
        return out

    def check_source(self, src: SourceFile) -> List[Finding]:
        out: List[Finding] = []
        imports = src.imports
        file = src.notebook.path if src.notebook else src.path
        if imports.syntax_error:
            out.append(
                catalog.make(
                    "EL390",
                    location=Location(file=file, line=imports.syntax_error_line or 1, cell_index=src.cell_index),
                    evidence=[imports.syntax_error],
                )
            )
            return out
        interp = self.ctx.interp(src.target_ref)
        if interp is None or interp.health in ("missing", "not-analysed") and not interp.distributions:
            return out
        stdlib = self.stdlib(interp)
        importable = set(interp.importable) | {t for d in interp.distributions for t in d.top_level}
        fp = self.ctx.first_party.names_for(os.path.dirname(src.path)) if self.ctx.first_party else {}
        seen: Set[Tuple[str, int]] = set()
        for ref in imports.imports:
            top = ref.top
            if top in fp:
                continue
            self.used_imports.setdefault(top, []).append(_location(src, ref.line, ref.column, ref.end_column))
            if top in stdlib:
                continue
            if top in self.known_stdlib and top not in importable:
                if (top, ref.line) not in seen and ref.guard not in (OPTIONAL, TYPE_ONLY, CONDITIONAL):
                    seen.add((top, ref.line))
                    out.append(self._el303(src, ref, interp))
                continue
            dist = import_to_distribution(top, interp, self.import_map)
            if dist:
                self.used_dists.add(canonicalize_name(dist))
            if top in importable or ref.guard in (OPTIONAL, TYPE_ONLY):
                continue
            out.append(self._el301(src, ref, interp, dist))
        for dyn in imports.dynamic:
            out.append(
                catalog.make(
                    "EL396",
                    title="Dynamic import of '%s' was not checked." % dyn.module,
                    location=_location(src, dyn.line, dyn.column, dyn.column + 1),
                )
            )
        return out

    def _el303(self, src: SourceFile, ref: object, interp: Interpreter) -> Finding:
        top = getattr(ref, "top")
        backport = BACKPORTS.get(top, "")
        fixes = (
            [
                {
                    "action": "install",
                    "target": interp.ref,
                    "packages": [backport],
                    "label": "Install the backport '%s'" % backport,
                }
            ]
            if backport
            else []
        )
        return catalog.make(
            "EL303",
            title="'%s' isn't in Python %s's standard library." % (top, interp.version),
            location=_location(src, getattr(ref, "line"), getattr(ref, "column"), getattr(ref, "end_column")),
            interpreter_ref=interp.ref,
            contexts=src.contexts,
            sign="ModuleNotFoundError: No module named '%s'" % top,
            evidence=[availability_note(top)],
            data={"module": top, "fix": fixes},
        )

    def _el301(self, src: SourceFile, ref: object, interp: Interpreter, dist: Optional[str]) -> Finding:
        top = getattr(ref, "top")
        guard = getattr(ref, "guard")
        severity, confidence = "error", "certain"
        if guard == LAZY:
            severity, confidence = "warning", "likely"
        elif guard == CONDITIONAL:
            severity, confidence = "info", "possible"
        evidence = ["Python: %s (%s)" % (interp.path, interp.version)]
        fixes = []
        if dist:
            evidence.append("'%s' is provided by the distribution '%s'" % (top, dist))
            fixes.append({"action": "install", "target": interp.ref, "packages": [dist]})
        else:
            evidence.append("Distribution name unknown — search PyPI for the package that provides '%s'." % top)
        return catalog.make(
            "EL301",
            title="'%s' can't be found in the Python that will run this." % top,
            severity=severity,
            confidence=confidence,
            location=_location(src, getattr(ref, "line"), getattr(ref, "column"), getattr(ref, "end_column")),
            interpreter_ref=interp.ref,
            contexts=src.contexts,
            sign="ModuleNotFoundError: No module named '%s'" % top,
            evidence=evidence,
            data={"module": top, "distribution": dist, "guard": guard, "fix": fixes},
        )

    def check_shadowing(self) -> List[Finding]:
        """EL304: first-party files hiding stdlib or installed modules (FR-PY-016)."""
        out: List[Finding] = []
        if self.ctx.first_party is None:
            return out
        interp = self.ctx.primary or self.ctx.project
        stdlib = self.stdlib(interp) if interp else self.known_stdlib
        installed: Dict[str, str] = {}
        own: Set[str] = set()
        if interp:
            for dist in interp.distributions:
                for top in dist.top_level:
                    installed.setdefault(top, dist.name)
                if dist.editable:
                    own.update(dist.top_level)
        names: Dict[str, str] = self.ctx.first_party.all_names()
        for src in self.ctx.sources:
            if not src.notebook:
                for name, path in self.ctx.first_party.names_for(os.path.dirname(src.path)).items():
                    names.setdefault(name, path)
        for name, path in sorted(names.items()):
            if name in own or name.startswith("_") or name in ("__main__", "setup", "conftest"):
                continue
            imported = name in self.used_imports
            if name in stdlib and (imported or name in _FRAGILE_STDLIB):
                out.append(
                    catalog.make(
                        "EL304",
                        title="Your %s hides Python's built-in '%s' module." % (os.path.basename(path), name),
                        location=Location(
                            file=path
                            if os.path.isfile(path)
                            else os.path.join(path, "__init__.py")
                            if os.path.isfile(os.path.join(path, "__init__.py"))
                            else path
                        ),
                        evidence=["Local: %s" % path, "Shadows the standard-library module '%s'" % name],
                        data={"module": name, "path": path},
                    )
                )
            elif name in installed and imported and not self._is_project_package(name):
                out.append(
                    catalog.make(
                        "EL304",
                        title="Your %s hides the installed package '%s'." % (os.path.basename(path), installed[name]),
                        location=Location(file=path if os.path.isfile(path) else path),
                        evidence=["Local: %s" % path, "Shadows '%s' from %s" % (name, installed[name])],
                        data={"module": name, "path": path},
                    )
                )
        return out

    def _is_project_package(self, name: str) -> bool:
        project_names = {
            canonicalize_name(m.project_name) for m in self.ctx.manifests.project_manifests() if m.project_name
        }
        return canonicalize_name(name) in project_names


def check_manifests(ctx: CheckContext, checker: ImportChecker) -> List[Finding]:
    out: List[Finding] = []
    for issue in ctx.manifests.issues:
        out.append(catalog.make(issue.finding_id, location=issue.location, evidence=[issue.message]))
    interp = ctx.primary or ctx.project
    if interp is None or not ctx.manifests.has_any:
        return out
    if interp.health in ("missing", "not-analysed") and not interp.distributions:
        return out
    env = environment_from_facts(interp.facts)
    index = interp.dist_index()
    out += _requires_python(ctx, interp)
    declared = ctx.manifests.declared_names()
    for req in ctx.manifests.all_requirements():
        if req.marker and not evaluate_marker(req.marker, env):
            continue
        loc = Location(file=req.source, line=max(1, req.line)) if req.source else None
        dist = index.get(req.key)
        runtime = req.group == "main"
        if dist is None:
            if not runtime or req.editable or req.url:
                continue
            out.append(
                catalog.make(
                    "EL305",
                    title="'%s' is declared but not installed." % req.name,
                    location=loc,
                    interpreter_ref=interp.ref,
                    evidence=["Declared in %s: %s" % (os.path.basename(req.source), req.raw.strip())],
                    data={
                        "package": req.name,
                        "fix": [{"action": "install", "target": interp.ref, "packages": [req.pip_spec()]}],
                    },
                )
            )
        elif req.specifier and not req.specifier.contains(dist.version):
            out.append(
                catalog.make(
                    "EL320",
                    title="%s %s is installed, but the project asks for %s." % (dist.name, dist.version, req.specifier),
                    location=loc,
                    interpreter_ref=interp.ref,
                    severity="error" if runtime else "warning",
                    evidence=["Declared: %s" % req.raw.strip(), "Installed: %s %s" % (dist.name, dist.version)],
                    data={
                        "package": req.name,
                        "fix": [{"action": "install", "target": interp.ref, "packages": [req.pip_spec()]}],
                    },
                )
            )
    if checker.used_imports and ctx.scan:
        out += _undeclared(ctx, checker, interp, declared)
    if ctx.config.is_enabled("EL306") and ctx.config.explicitly_selected("EL306") and ctx.scan:
        for req in ctx.manifests.all_requirements():
            if req.group == "main" and req.key not in checker.used_dists:
                out.append(
                    catalog.make(
                        "EL306",
                        title="'%s' is declared but never imported." % req.name,
                        location=Location(file=req.source, line=max(1, req.line)),
                    )
                )
    out += _lock_drift(ctx, interp)
    return out


def _requires_python(ctx: CheckContext, interp: Interpreter) -> List[Finding]:
    rp = ctx.manifests.requires_python()
    if not rp or not interp.version:
        return []
    try:
        spec = SpecifierSet(rp)
    except ValueError:
        return []
    if spec.contains(interp.version):
        return []
    return [
        catalog.make(
            "EL321",
            title="Your project needs Python %s, but this is %s." % (rp, interp.version),
            interpreter_ref=interp.ref,
            contexts=ctx.contexts_for(interp.ref),
            evidence=["requires-python = %s" % rp, "Interpreter: %s" % interp.path],
            data={"fix": [{"action": "create_venv", "target": interp.ref, "python_spec": rp}]},
        )
    ]


def _undeclared(ctx: CheckContext, checker: ImportChecker, interp: Interpreter, declared: Set[str]) -> List[Finding]:
    out: List[Finding] = []
    stdlib = checker.stdlib(interp)
    fp = ctx.first_party.all_names() if ctx.first_party else {}
    for top, locations in sorted(checker.used_imports.items()):
        if top in stdlib or top in fp or top in checker.known_stdlib:
            continue
        dist = import_to_distribution(top, interp, checker.import_map)
        key = canonicalize_name(dist or top)
        if key in declared or canonicalize_name(top) in declared:
            continue
        if top not in interp.importable and not any(top in d.top_level for d in interp.distributions):
            continue  # not installed: EL301 already covers it; EL302 follows once it is installed
        index = interp.dist_index()
        if dist and canonicalize_name(dist) in index and index[canonicalize_name(dist)].editable:
            continue
        out.append(
            catalog.make(
                "EL302",
                title="'%s' is imported but not declared as a dependency." % (dist or top),
                location=locations[0],
                interpreter_ref=interp.ref,
                confidence="likely" if dist else "possible",
                evidence=["Imported as '%s' in %d place(s)" % (top, len(locations))],
                data={
                    "package": dist or top,
                    "fix": [{"action": "add_dependency", "packages": [dist or top], "target": interp.ref}],
                },
            )
        )
    return out


def _lock_drift(ctx: CheckContext, interp: Interpreter) -> List[Finding]:
    out: List[Finding] = []
    index = interp.dist_index()
    for lock in ctx.manifests.locks:
        drift = []
        for name, version in sorted(lock.packages.items()):
            dist = index.get(name)
            if dist is not None and dist.version != version:
                drift.append("%s: locked %s, installed %s" % (name, version, dist.version))
        if drift:
            out.append(
                catalog.make(
                    "EL322",
                    title="%d installed package(s) differ from %s." % (len(drift), os.path.basename(lock.path)),
                    location=Location(file=lock.path),
                    interpreter_ref=interp.ref,
                    evidence=drift[:15],
                    data={"fix": [{"action": "sync", "manager": lock.kind, "target": interp.ref}]},
                )
            )
    return out
