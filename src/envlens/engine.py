"""The EnvLens engine: one check request end to end (§3.4).

trigger → resolve contexts → inspect targets (cache/probe/static) →
analyse sources → evaluate rules → plan fixes → report
"""

from __future__ import annotations

import os
import sys
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, cast

from . import catalog
from ._version import __version__
from .analysis import extract_imports, first_party, load_notebook, read_source, walk_project
from .config import Config, load_config
from .discovery import (
    ContextHint,
    WorkspaceEnvs,
    debug_contexts,
    detect_managers,
    discover_all,
    find_project_root,
    list_kernelspecs,
    notebook_kernel_hint,
    resolve_python_version_file,
    shebang_context,
    terminal_context,
    vscode_settings_interpreter,
)
from .fix.planner import attach_plans
from .inspect import InspectOptions, inspect_interpreter
from .inspect.deep import DEFAULT_PACKAGES, test_imports
from .manifests import load_project, read_pep723
from .models import Context, EngineError, Finding, Interpreter, Location, Mode, Report
from .paths import real, venv_python
from .rules import CheckContext, SourceFile, evaluate, load_rulepack

MAX_PY_BYTES = 2 * 1024 * 1024


class CancelledError(Exception):
    pass


@dataclass
class EngineOptions:
    pythons: List[str] = field(default_factory=list)
    static: bool = False
    deep: Optional[bool] = None
    timeout: Optional[float] = None
    scan: bool = False
    hints: Dict[str, str] = field(default_factory=dict)  # context id -> interpreter path (editor)
    editor: bool = False
    environ: Optional[Dict[str, str]] = None
    use_cache: bool = True
    include_kernelspecs: bool = False
    is_cancelled: Callable[[], bool] = lambda: False
    remote_kernel: str = ""


class _Registry:
    """Interpreters deduplicated by real path (FR-DISC-006)."""

    def __init__(self) -> None:
        self.paths: Dict[str, str] = {}
        self.names: Dict[str, str] = {}
        self.keys: Dict[str, str] = {}
        self.order: List[str] = []

    def add(self, python: Optional[str], name: str = "") -> Optional[str]:
        if not python:
            return None
        python = os.path.abspath(os.path.expanduser(python))
        if os.path.isdir(python):
            python = venv_python(python)
        key = real(python)
        ref = self.keys.get(key)
        if ref is None:
            ref = "py%d" % (len(self.order) + 1)
            self.keys[key] = ref
            self.paths[ref] = python
            self.order.append(ref)
        if name and ref not in self.names:
            self.names[ref] = name
        return ref


class Engine:
    def __init__(self, path: str, options: Optional[EngineOptions] = None, config: Optional[Config] = None) -> None:
        self.options = options or EngineOptions()
        self.target_path = os.path.abspath(path)
        self.root = find_project_root(self.target_path)
        self.environ = dict(os.environ if self.options.environ is None else self.options.environ)
        self.config = config or load_config(self.root, strict=False)
        self.timings: Dict[str, float] = {}
        self.errors: List[EngineError] = []
        self.registry = _Registry()
        self.hints: List[ContextHint] = []
        self.project_ref: Optional[str] = None
        self.primary_ref: Optional[str] = None

    # -- helpers --------------------------------------------------------------------------
    def _phase(self, name: str, start: float) -> None:
        self.timings[name] = self.timings.get(name, 0.0) + (time.perf_counter() - start) * 1000
        if self.options.is_cancelled():
            raise CancelledError()

    @property
    def is_file(self) -> bool:
        return os.path.isfile(self.target_path)

    @property
    def is_notebook(self) -> bool:
        return self.is_file and self.target_path.endswith(".ipynb")

    # -- discovery ------------------------------------------------------------------------
    def resolve_contexts(self) -> Dict[str, object]:
        start = time.perf_counter()
        ws = detect_managers(self.root, self.environ)
        project = None
        if self.config.project_env:
            env = self.config.project_env
            env = env if os.path.isabs(env) else os.path.join(self.root, env)
            project = (venv_python(env) if os.path.isdir(env) else env, "config project_env")
        elif ws.project_env() is not None:
            cand = ws.project_env()
            assert cand is not None
            project = (cand.python, cand.source)
        elif ws.python_version_file:
            resolved = resolve_python_version_file(ws.python_version_file, self.environ)
            if resolved:
                project = (resolved, ".python-version %s" % ws.python_version_file)
        if project:
            self.project_ref = self.registry.add(project[0], self._env_name(project[0]))
            self.hints.append(ContextHint("RC-PROJECT", project[0], project[1]))

        self._run_contexts(project[0] if project else None)
        term = terminal_context(self.environ) if "RC-TERM" not in self.options.hints else None
        if term and (self.options.editor or any(h.context == "RC-RUN" for h in self.hints)):
            self.registry.add(term.python)
            self.hints.append(term)
        for dbg in debug_contexts(self.root):
            self.registry.add(dbg.python)
            self.hints.append(dbg)
        self._phase("discover", start)
        return {"managers": ws.managers, "workspace": ws}

    def _run_contexts(self, project_python: Optional[str]) -> None:
        """RC-RUN / RC-CLI: editor hints win; the CLI (or an editor without the Python extension)
        infers what it can (FR-VSC-004)."""
        for cid, python in sorted(self.options.hints.items()):
            if python:
                self.registry.add(python, self._env_name(python))
                self.hints.append(ContextHint(cid, python, "editor"))
        if not self.options.editor:
            for python in self.options.pythons:
                self.registry.add(python, self._env_name(python))
                self.hints.append(ContextHint("RC-CLI", python, "--python"))
            if not self.options.pythons:
                cli = self._cli_default(project_python)
                if cli:
                    self.registry.add(cli.python, self._env_name(cli.python or ""))
                    self.hints.append(cli)
            settings = vscode_settings_interpreter(self.root)
            if settings and "RC-RUN" not in self.options.hints:
                self.registry.add(settings.python, self._env_name(settings.python or ""))
                self.hints.append(settings)
        elif "RC-RUN" not in self.options.hints and not self.options.pythons:
            # FR-VSC-004: the editor could not tell us the selected interpreter (Python extension
            # missing); fall back to our own discovery instead of reporting "no Python".
            fallback = vscode_settings_interpreter(self.root) or self._cli_default(project_python)
            if fallback and fallback.python:
                self.registry.add(fallback.python, self._env_name(fallback.python))
                self.hints.append(
                    ContextHint("RC-RUN", fallback.python, "EnvLens discovery: " + fallback.source, confidence="likely")
                )
        if self.options.editor:
            for python in self.options.pythons:
                self.registry.add(python, self._env_name(python))

    def _env_name(self, python: str) -> str:
        if not python:
            return ""
        prefix = (
            os.path.dirname(os.path.dirname(os.path.abspath(python)))
            if os.path.basename(os.path.dirname(python)).lower() in ("bin", "scripts")
            else os.path.dirname(python)
        )
        try:
            rel = os.path.relpath(prefix, self.root)
            if not rel.startswith(".."):
                return rel.replace("\\", "/")
        except ValueError:
            pass
        return ""

    def _cli_default(self, project_python: Optional[str]) -> Optional[ContextHint]:
        """RC-CLI: --python → active env → project expectation → PATH."""
        for key in ("VIRTUAL_ENV", "CONDA_PREFIX"):
            if self.environ.get(key):
                return ContextHint("RC-CLI", venv_python(self.environ[key]), key)
        if project_python:
            return ContextHint("RC-CLI", project_python, "project environment")
        term = terminal_context(self.environ)
        if term and term.python:
            return ContextHint("RC-CLI", term.python, term.source, confidence="likely")
        found = [f for f in discover_all(self.environ) if "WindowsApps" not in f.python or "PythonSoftware" in f.python]
        if found:
            return ContextHint("RC-CLI", found[0].python, found[0].source, confidence="possible")
        return None

    # -- inspection -----------------------------------------------------------------------
    def inspect(self, rulepack_version: str) -> Dict[str, Interpreter]:
        start = time.perf_counter()
        opts = InspectOptions(
            static=self.options.static,
            timeout=self.options.timeout or self.config.timeout,
            use_cache=self.options.use_cache,
            rulepack_version=rulepack_version,
            environ=self.environ,
            errors=self.errors,
        )
        out: Dict[str, Interpreter] = {}
        for ref in self.registry.order:
            out[ref] = inspect_interpreter(self.registry.paths[ref], ref, opts, self.registry.names.get(ref, ""))
            if self.options.is_cancelled():
                raise CancelledError()
        self._phase("probe", start)
        return out

    def build_contexts(self) -> List[Context]:
        out = []
        for hint in self.hints:
            ref = self.registry.add(hint.python) if hint.python else None
            detail = hint.detail
            if hint.context == "RC-DBG" and hint.location:
                detail = "line:%d" % hint.location.line
            out.append(
                Context(
                    id=hint.context,
                    interpreter_ref=ref,
                    source=hint.source,
                    confidence=hint.confidence,
                    path=hint.location.file if hint.location else "",
                    detail=detail,
                )
            )
        return out

    # -- sources --------------------------------------------------------------------------
    def collect_sources(self, ctx: CheckContext, findings: List[Finding]) -> None:
        start = time.perf_counter()
        py_files: List[str] = []
        notebooks: List[str] = []
        if self.options.scan:
            venvs = tuple(i.prefix for i in ctx.interpreters.values() if i.prefix)
            files = walk_project(self.root, self.config.exclude, self.config.max_files, venvs)
            py_files, notebooks = files.py_files, files.notebooks
            if files.truncated:
                findings.append(
                    catalog.make(
                        "EL391",
                        title="Large project: checked %d of %d files." % (self.config.max_files, files.total_found),
                    )
                )
            ctx.has_notebooks = bool(notebooks)
        elif self.is_notebook:
            notebooks = [self.target_path]
            ctx.has_notebooks = True
        elif self.is_file and self.target_path.endswith(".py"):
            py_files = [self.target_path]
            ctx.has_notebooks = _has_notebooks(self.root)
        else:
            ctx.has_notebooks = _has_notebooks(self.root)
        default_ctx = ["RC-RUN"] if "RC-RUN" in self.options.hints else ["RC-CLI"]
        for path in py_files:
            try:
                source = read_source(path, MAX_PY_BYTES)
            except (OSError, ValueError) as exc:
                findings.append(catalog.make("EL395", location=Location(file=path), evidence=[str(exc)]))
                continue
            pep723 = read_pep723(path, source)
            if pep723 is not None:
                ctx.manifests.manifests.append(pep723)
            ctx.sources.append(
                SourceFile(path, extract_imports(source, path), target_ref=self.primary_ref, contexts=default_ctx)
            )
            if not self.options.scan:
                hint = shebang_context(path, source)
                if hint and (sys.platform != "win32" or (hint.python and os.path.isabs(hint.python))):
                    self.registry.add(hint.python)
                    self.hints.append(hint)
        for path in notebooks:
            nb = load_notebook(path)
            if nb.error:
                findings.append(
                    catalog.make(
                        "EL395",
                        title="This notebook file is damaged or too large.",
                        location=Location(file=path),
                        evidence=[nb.error],
                    )
                )
                continue
            ctx.notebooks.append(nb)
            target = self._notebook_target(path, nb)
            for cell in nb.cells:
                if cell.ignored:
                    continue
                ctx.sources.append(
                    SourceFile(
                        path,
                        cell.imports,
                        notebook=nb,
                        cell_index=cell.cell_index,
                        target_ref=target,
                        contexts=["RC-NB"],
                    )
                )
        self._phase("analyse", start)

    def _notebook_target(self, path: str, nb: object) -> Optional[str]:
        nb_hint = next((h for h in self.hints if h.context == "RC-NB"), None)
        if nb_hint is not None and os.path.abspath(path) == self.target_path:
            return self.registry.add(nb_hint.python)
        return self.primary_ref

    # -- main -----------------------------------------------------------------------------
    def run(self) -> Report:
        total = time.perf_counter()
        rulepack = load_rulepack(self.config.rules, self.root, use_updates=self.config.rule_updates)
        self.errors.extend(rulepack.errors)
        report = Report(
            engine_version=__version__,
            rulepack_version=rulepack.version,
            run_id=uuid.uuid4().hex[:12],
            mode=Mode.FULL.value,
            root=self.root,
            project_name=os.path.basename(self.root),
        )
        meta = self.resolve_contexts()
        kernelspecs = []
        if self.is_notebook and "RC-NB" not in self.options.hints:
            nb = load_notebook(self.target_path)
            kernelspecs = list_kernelspecs(self._env_prefixes(), self.environ)
            hint, _ = notebook_kernel_hint(nb.metadata, kernelspecs)
            if hint and hint.python:
                self.registry.add(hint.python, self._env_name(hint.python))
                self.hints.append(hint)
        self.primary_ref = self._choose_primary()
        ctx = CheckContext(
            root=self.root,
            config=self.config,
            rulepack=rulepack,
            environ=self.environ,
            project_ref=self.project_ref,
            primary_ref=self.primary_ref,
            workspace=cast(WorkspaceEnvs, meta["workspace"]),
            scan=self.options.scan,
            editor=self.options.editor,
        )
        start = time.perf_counter()
        ctx.manifests = load_project(self.root)
        ctx.first_party = first_party(self.root, self.config.extra_paths)
        self._phase("manifests", start)
        findings: List[Finding] = []
        pre_sources: List[Finding] = []
        self.collect_sources(ctx, pre_sources)  # may add shebang interpreters
        ctx.interpreters = self.inspect(rulepack.version)
        ctx.contexts = self.build_contexts()
        if self.options.include_kernelspecs or self.options.scan:
            ctx.kernelspecs = kernelspecs or list_kernelspecs(self._env_prefixes(), self.environ)
        if self.options.remote_kernel:
            ctx.extras["remote_kernel"] = self.options.remote_kernel
        self._run_deep(ctx)
        start = time.perf_counter()
        findings += pre_sources
        if not ctx.interpreters:
            findings.append(catalog.make("EL001", data={"fix": []}))
        findings += evaluate(ctx)
        findings += [catalog.make("EL394", evidence=[w]) for w in self.config.warnings]
        findings += [catalog.make("EL920", title="Local rule %s" % c, severity="info") for c in rulepack.conflicts]
        self._phase("rules", start)
        report.findings = self._apply_config(findings, ctx)
        report.interpreters = [ctx.interpreters[r] for r in self.registry.order if r in ctx.interpreters]
        report.contexts = ctx.contexts
        report.errors = self.errors
        report.mode = self._mode(ctx)
        report.analysis = {
            "managers": meta["managers"],
            "project_ref": self.project_ref,
            "primary_ref": self.primary_ref,
            "files_analysed": len({s.path for s in ctx.sources}),
            "kernelspecs": [k.to_dict() for k in ctx.kernelspecs],
            "config_sources": self.config.sources,
            "uninspectable": self._uninspectable(ctx),
        }
        attach_plans(report, self.root, self.config.manager, self.environ)
        report.sort()
        self.timings["total"] = (time.perf_counter() - total) * 1000
        report.timings = dict(self.timings)
        return report

    def _env_prefixes(self) -> List[str]:
        out = []
        for ref in self.registry.order:
            path = self.registry.paths[ref]
            out.append(
                os.path.dirname(os.path.dirname(path))
                if os.path.basename(os.path.dirname(path)).lower() in ("bin", "scripts")
                else os.path.dirname(path)
            )
        out.append(sys.prefix)
        return out

    def _choose_primary(self) -> Optional[str]:
        order = (
            ["RC-NB", "RC-RUN", "RC-CLI", "RC-PROJECT"]
            if self.is_notebook
            else ["RC-RUN", "RC-CLI", "RC-PROJECT", "RC-NB"]
        )
        for cid in order:
            for hint in self.hints:
                if hint.context == cid and hint.python:
                    return self.registry.add(hint.python)
        return self.registry.order[0] if self.registry.order else None

    def _run_deep(self, ctx: CheckContext) -> None:
        enabled = self.options.deep if self.options.deep is not None else self.config.deep
        if not enabled or self.options.static:
            return
        start = time.perf_counter()
        modules = self.config.deep_packages or DEFAULT_PACKAGES
        for ref in {r for r in (self.primary_ref, self.project_ref) if r}:
            interp = ctx.interpreters.get(ref)
            if interp is None or interp.health != "ok":
                continue
            present = [m for m in modules if m in interp.importable]
            ctx.deep[ref] = test_imports(interp.path, present)
        self._phase("deep", start)

    def _apply_config(self, findings: List[Finding], ctx: CheckContext) -> List[Finding]:
        by_file = {}
        for src in ctx.sources:
            key = (os.path.normcase(src.notebook.path if src.notebook else src.path), src.cell_index)
            by_file[key] = src.imports
        out = []
        for f in findings:
            if not self.config.is_enabled(f.id):
                continue
            override = self.config.severity_overrides.get(f.id)
            if override:
                f.severity = override
            if f.location is not None:
                imports = by_file.get((os.path.normcase(f.location.file), f.location.cell_index))
                if imports is not None and imports.suppressed(f.id, f.location.line):
                    f.suppressed = True
            out.append(f)
        return out

    def _mode(self, ctx: CheckContext) -> str:
        primary = ctx.interpreters.get(self.primary_ref or "")
        if primary is None or primary.mode == Mode.LIMITED.value:
            return Mode.LIMITED.value
        if any(i.mode == Mode.STATIC.value for i in ctx.interpreters.values()):
            return Mode.STATIC.value
        return Mode.FULL.value

    def _uninspectable(self, ctx: CheckContext) -> bool:
        primary = ctx.interpreters.get(self.primary_ref or "")
        return (
            primary is not None
            and primary.mode == Mode.LIMITED.value
            and primary.kind != "store-stub"
            and not primary.distributions
        )


def _has_notebooks(root: str) -> bool:
    for directory, dirs, files in os.walk(root):
        depth = directory[len(root) :].count(os.sep)
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("node_modules", "venv", "env")]
        if any(f.endswith(".ipynb") for f in files):
            return True
        if depth >= 2:
            dirs[:] = []
    return False


def check(path: str = ".", options: Optional[EngineOptions] = None, config: Optional[Config] = None) -> Report:
    return Engine(path, options, config).run()


def scan(path: str = ".", options: Optional[EngineOptions] = None, config: Optional[Config] = None) -> Report:
    options = options or EngineOptions()
    options.scan = True
    return Engine(path, options, config).run()
