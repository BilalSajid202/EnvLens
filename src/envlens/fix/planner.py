"""Fix planner (FR-FIX-001, -002, -009, -013, §5.4).

Findings carry *fix intents* (``finding.data["fix"]``): structured, never free
text. The planner turns each intent into a :class:`FixPlan` whose commands
target the exact interpreter by absolute path, through the manager that owns
the environment. Bare ``pip install`` is never produced.
"""

from __future__ import annotations

import os
import shutil
import sys
from typing import Any, Dict, List, Optional

from ..models import Finding, FixPlan, FixStep, Interpreter, Report
from ..paths import venv_python
from ..versioning import canonicalize_name, is_valid_name, parse_requirement
from .shells import render_all


class UnsafeFix(ValueError):
    """A package spec failed PEP 508 validation (§9 tampering/injection)."""


def _validated(packages: List[str]) -> List[str]:
    out = []
    for spec in packages:
        req = parse_requirement(spec)  # raises InvalidRequirement for anything odd
        if req.url or req.marker or not is_valid_name(req.name):
            raise UnsafeFix("refusing package spec %r" % spec)
        out.append(req.pip_spec())
    return out


def _step(description: str, argv: List[str], **kw: Any) -> FixStep:
    return FixStep(description=description, argv=argv, shell_rendered=render_all(argv), **kw)


class Planner:
    def __init__(
        self, report: Report, root: str, manager_pref: str = "auto", environ: Optional[Dict[str, str]] = None
    ) -> None:
        self.report = report
        self.root = root
        self.manager_pref = manager_pref
        self.environ = dict(os.environ if environ is None else environ)
        self.counter = 0
        self.project_managers: List[str] = list(report.analysis.get("managers", []))
        self.project_ref: Optional[str] = report.analysis.get("project_ref")

    # -- helpers -----------------------------------------------------------------------
    def _ref(self) -> str:
        self.counter += 1
        return "fix-%03d" % self.counter

    def _which(self, name: str) -> Optional[str]:
        return shutil.which(name, path=self.environ.get("PATH", ""))

    def _restarts(self, interp: Optional[Interpreter]) -> List[str]:
        if interp is None:
            return []
        ctxs = {c.id for c in self.report.contexts if c.interpreter_ref == interp.ref}
        out = []
        if "RC-NB" in ctxs or interp.ref == self.project_ref:
            out.append("kernel")
        if ctxs & {"RC-RUN", "RC-DBG", "RC-TEST", "RC-CLI"}:
            out.append("program")
        return out

    def _manager(self, interp: Interpreter) -> str:
        if self.manager_pref and self.manager_pref != "auto":
            return self.manager_pref
        if interp.ref == self.project_ref:
            for m in ("poetry", "pdm", "pixi"):
                if m in self.project_managers:
                    return m
        return interp.manager or "pip"

    def _unsafe_target(self, interp: Interpreter) -> bool:
        return bool(interp.facts.get("externally_managed")) or interp.facts.get("purelib_writable") is False

    def _undo_and_verify(self, interp: Interpreter, specs: List[str]) -> "tuple[List[str], Dict[str, str]]":
        index = interp.dist_index()
        restore, remove, verify = [], [], {}
        for spec in specs:
            req = parse_requirement(spec)
            verify[req.name] = str(req.specifier) or "present"
            dist = index.get(canonicalize_name(req.name))
            if dist:
                restore.append("%s==%s" % (dist.name, dist.version))
            else:
                remove.append(req.name)
        undo: List[str] = []
        if restore:
            undo = [interp.path, "-m", "pip", "install"] + restore
        elif remove:
            undo = [interp.path, "-m", "pip", "uninstall", "-y"] + remove
        return undo, verify

    # -- install -----------------------------------------------------------------------
    def install_argv(self, interp: Interpreter, specs: List[str], manager: str) -> List[str]:
        if manager == "uv" and self._which("uv"):
            return [self._which("uv") or "uv", "pip", "install", "--python", interp.path] + specs
        if manager == "conda":
            conda = self.environ.get("CONDA_EXE") or self._which("mamba") or self._which("conda")
            if conda:
                return [conda, "install", "-y", "-p", interp.prefix] + specs
        if manager in ("poetry", "pdm", "pixi") and self._which(manager):
            return [self._which(manager) or manager, "add"] + specs
        return [interp.path, "-m", "pip", "install"] + specs

    def plan_install(
        self, interp: Interpreter, packages: List[str], finding: Finding, label: str = "", alternative: bool = False
    ) -> List[FixPlan]:
        specs = _validated(packages)
        if self._unsafe_target(interp):
            return [self.plan_create_venv(interp, finding, then_install=specs)]
        manager = self._manager(interp)
        undo, verify = self._undo_and_verify(interp, specs)
        argv = self.install_argv(interp, specs, manager)
        used = "pip" if argv[:3] == [interp.path, "-m", "pip"] else manager
        cwd = self.root if used in ("poetry", "pdm", "pixi") else None
        title = label or "Install %s into %s" % (", ".join(specs), interp.name or interp.path)
        plan = FixPlan(
            ref=self._ref(),
            target_interpreter_ref=interp.ref,
            title=title,
            steps=[_step(title, argv, cwd=cwd, undo_argv=undo, verify=verify)],
            requires_restart=self._restarts(interp),
            manager=used,
            finding_ids=[finding.id],
            alternative=alternative,
        )
        if interp.kind == "conda" and used == "pip":
            plan.note = "pip into a conda environment (EL330): prefer conda packages when they exist."
        if used in ("poetry", "pdm", "pixi"):
            plan.note = "Also records the dependency in your project manifest."
            quick = self.plan_install_pip(interp, specs, finding)
            quick.note = "Quick, not saved to project."
            return [plan, quick]
        if interp.kind == "system" and sys.platform != "win32":
            plan.risk = "medium"
            plan.note = "This is a system Python; a project environment is safer."
        return [plan]

    def plan_install_pip(self, interp: Interpreter, specs: List[str], finding: Finding) -> FixPlan:
        undo, verify = self._undo_and_verify(interp, specs)
        argv = [interp.path, "-m", "pip", "install"] + specs
        return FixPlan(
            ref=self._ref(),
            target_interpreter_ref=interp.ref,
            title="Install %s with pip" % ", ".join(specs),
            steps=[_step("pip install", argv, undo_argv=undo, verify=verify)],
            requires_restart=self._restarts(interp),
            manager="pip",
            finding_ids=[finding.id],
            alternative=True,
        )

    def plan_reinstall(self, interp: Interpreter, packages: List[str], finding: Finding) -> FixPlan:
        specs = _validated(packages)
        undo, verify = self._undo_and_verify(interp, specs)
        steps = [
            _step("Uninstall %s" % ", ".join(specs), [interp.path, "-m", "pip", "uninstall", "-y"] + specs),
            _step(
                "Install %s once" % ", ".join(specs),
                [interp.path, "-m", "pip", "install", "--force-reinstall", "--no-deps"] + specs,
                undo_argv=undo,
                verify=verify,
            ),
        ]
        return FixPlan(
            ref=self._ref(),
            target_interpreter_ref=interp.ref,
            title="Reinstall %s cleanly" % ", ".join(specs),
            steps=steps,
            requires_restart=self._restarts(interp),
            risk="medium",
            finding_ids=[finding.id],
        )

    # -- environments --------------------------------------------------------------------
    def _base_python(self, interp: Interpreter) -> str:
        home = (interp.facts.get("pyvenv_cfg") or {}).get("home")
        candidates = []
        if home:
            candidates += [
                os.path.join(home, "python.exe"),
                os.path.join(home, "python3"),
                os.path.join(home, "python"),
            ]
        if interp.health == "ok" and not interp.facts.get("in_venv"):
            candidates.insert(0, interp.path)
        for c in candidates:
            if os.path.isfile(c):
                return c
        return self._which("python3") or self._which("python") or sys.executable

    def plan_create_venv(
        self,
        interp: Optional[Interpreter],
        finding: Finding,
        then_install: Optional[List[str]] = None,
        python_spec: str = "",
    ) -> FixPlan:
        prefix = os.path.join(self.root, ".venv")
        new_python = venv_python(prefix)
        uv = self._which("uv")
        base = self._base_python(interp) if interp else sys.executable
        if uv:
            argv = [uv, "venv", prefix] + (["--python", python_spec] if python_spec else ["--python", base])
        else:
            argv = [base, "-m", "venv", prefix]
        steps = [_step("Create a project environment at .venv", argv, verify={"__env__": new_python})]
        if then_install:
            install = (
                [uv, "pip", "install", "--python", new_python] + then_install
                if uv
                else [new_python, "-m", "pip", "install"] + then_install
            )
            steps.append(
                _step(
                    "Install %s into .venv" % ", ".join(then_install),
                    install,
                    verify={
                        parse_requirement(s).name: str(parse_requirement(s).specifier) or "present"
                        for s in then_install
                    },
                )
            )
        steps.append(
            FixStep(
                description="Select .venv as the interpreter",
                kind="editor",
                editor_action="selectInterpreter",
                builtin_args={"python": new_python},
            )
        )
        return FixPlan(
            ref=self._ref(),
            target_interpreter_ref=interp.ref if interp else None,
            title="Create a project venv (.venv)" + (" and install there" if then_install else ""),
            steps=steps,
            risk="low",
            manager="uv" if uv else "venv",
            finding_ids=[finding.id],
            note="Never uses --break-system-packages or sudo." if interp and self._unsafe_target(interp) else "",
            after="Select .venv as your interpreter / kernel.",
        )

    def plan_recreate(self, interp: Interpreter, finding: Finding) -> FixPlan:
        """§5.4 #5: export requirements first, then rebuild the env in place."""
        base = self._base_python(interp)
        req_file = os.path.join(self.root, ".envlens-requirements-backup.txt")
        steps = [
            FixStep(
                description="Save the current package list to %s" % os.path.basename(req_file),
                kind="builtin",
                builtin_action="export_requirements",
                builtin_args={"interpreter": interp.ref, "path": req_file},
            ),
        ]
        if interp.kind == "conda":
            steps.append(
                FixStep(description="Recreate the conda environment manually", kind="editor", editor_action="manual")
            )
        else:
            steps.append(
                _step(
                    "Recreate the environment",
                    [base, "-m", "venv", "--clear", interp.prefix],
                    verify={"__env__": interp.path},
                )
            )
            steps.append(
                _step("Reinstall saved packages", [venv_python(interp.prefix), "-m", "pip", "install", "-r", req_file])
            )
        return FixPlan(
            ref=self._ref(),
            target_interpreter_ref=interp.ref,
            title="Recreate %s" % (interp.name or interp.prefix),
            steps=steps,
            requires_restart=self._restarts(interp),
            risk="high",
            finding_ids=[finding.id],
            after="Select the recreated environment and restart kernels.",
        )

    # -- dispatch ------------------------------------------------------------------------
    def plans_for(self, finding: Finding) -> List[FixPlan]:
        intents = finding.data.get("fix") or []
        plans: List[FixPlan] = []
        for i, intent in enumerate(intents):
            try:
                plans.extend(self._plan_intent(intent, finding, alternative=i > 0))
            except (ValueError, UnsafeFix):
                continue  # invalid data never becomes a command
        return plans

    def _plan_intent(self, intent: Dict[str, Any], finding: Finding, alternative: bool) -> List[FixPlan]:
        action = intent.get("action")
        interp = self.report.interpreter(intent.get("target") or finding.interpreter_ref)
        if action == "install" and interp and intent.get("packages"):
            plans = self.plan_install(interp, list(intent["packages"]), finding, intent.get("label", ""), alternative)
            for p in plans:
                if intent.get("when"):
                    p.note = (p.note + " " if p.note else "") + "Prefer this when %s." % intent["when"]
            return plans
        if action == "reinstall" and interp and intent.get("packages"):
            return [self.plan_reinstall(interp, list(intent["packages"]), finding)]
        if action == "ensurepip" and interp:
            argv = [interp.path, "-m", "ensurepip", "--upgrade"]
            return [
                FixPlan(
                    ref=self._ref(),
                    target_interpreter_ref=interp.ref,
                    title="Repair pip with ensurepip",
                    steps=[_step("Install pip from Python's bundled copy", argv, verify={"pip": "present"})],
                    finding_ids=[finding.id],
                    note="If ensurepip is missing, install your OS package python3-venv / python3-pip.",
                )
            ]
        if action == "create_venv":
            if intent.get("python_spec") and not self._which("uv"):
                title = "Install a Python matching %s, then create the project environment" % intent["python_spec"]
                return [
                    FixPlan(
                        ref=self._ref(),
                        target_interpreter_ref=None,
                        title=title,
                        steps=[
                            FixStep(
                                description=title,
                                kind="editor",
                                editor_action="installPython",
                                builtin_args={"spec": str(intent["python_spec"])},
                            )
                        ],
                        finding_ids=[finding.id],
                    )
                ]
            return [self.plan_create_venv(interp, finding, python_spec=intent.get("python_spec", ""))]
        if action == "recreate" and interp:
            return [self.plan_recreate(interp, finding)]
        return self._plan_other(action, intent, interp, finding, alternative)

    def _plan_other(
        self, action: Any, intent: Dict[str, Any], interp: Optional[Interpreter], finding: Finding, alternative: bool
    ) -> List[FixPlan]:
        if action in ("select_interpreter", "select_kernel", "activate") and interp:
            editor = {
                "select_interpreter": "selectInterpreter",
                "select_kernel": "selectKernel",
                "activate": "activateInTerminal",
            }[action]
            title = {
                "selectInterpreter": "Select %s as the interpreter",
                "selectKernel": "Switch the kernel to %s",
                "activateInTerminal": "Use %s in the terminal",
            }[editor] % (interp.name or interp.path)
            return [
                FixPlan(
                    ref=self._ref(),
                    target_interpreter_ref=interp.ref,
                    title=title,
                    steps=[
                        FixStep(
                            description=title, kind="editor", editor_action=editor, builtin_args={"python": interp.path}
                        )
                    ],
                    finding_ids=[finding.id],
                    alternative=alternative,
                )
            ]
        if action == "remove_kernelspec" and intent.get("path"):
            name = str(intent.get("kernel", ""))
            jupyter = ["jupyter", "kernelspec", "remove", "-y", name]
            step = FixStep(
                description="Remove kernelspec '%s'" % name,
                kind="builtin",
                builtin_action="remove_kernelspec",
                builtin_args={"path": str(intent["path"]), "kernel": name},
                shell_rendered=render_all(jupyter),
            )
            return [
                FixPlan(
                    ref=self._ref(),
                    target_interpreter_ref=None,
                    title="Remove stale kernel '%s'" % name,
                    steps=[step],
                    risk="low",
                    finding_ids=[finding.id],
                )
            ]
        if action == "sync" and interp:
            manager = intent.get("manager", "uv")
            exe = self._which(manager)
            if not exe:
                return []
            argv = [exe, "sync"] if manager == "uv" else [exe, "install", "--sync"]
            return [
                FixPlan(
                    ref=self._ref(),
                    target_interpreter_ref=interp.ref,
                    title="Re-sync the environment with the lock file (%s)" % manager,
                    steps=[_step("%s %s" % (manager, " ".join(argv[1:])), argv, cwd=self.root)],
                    manager=manager,
                    risk="medium",
                    finding_ids=[finding.id],
                    requires_restart=self._restarts(interp),
                )
            ]
        if action == "add_dependency" and intent.get("packages"):
            pkgs = _validated(list(intent["packages"]))
            for manager in ("uv", "poetry", "pdm", "pixi"):
                if manager in self.project_managers and self._which(manager):
                    argv = [self._which(manager) or manager, "add"] + pkgs
                    return [
                        FixPlan(
                            ref=self._ref(),
                            target_interpreter_ref=interp.ref if interp else None,
                            title="Add %s to the project" % ", ".join(pkgs),
                            steps=[_step("%s add" % manager, argv, cwd=self.root)],
                            manager=manager,
                            finding_ids=[finding.id],
                        )
                    ]
            return [
                FixPlan(
                    ref=self._ref(),
                    target_interpreter_ref=None,
                    title="Add %s to your manifest" % ", ".join(pkgs),
                    steps=[
                        FixStep(
                            description="Add %s to pyproject.toml / requirements.txt" % ", ".join(pkgs),
                            kind="editor",
                            editor_action="addDependency",
                            builtin_args={"packages": ",".join(pkgs)},
                        )
                    ],
                    finding_ids=[finding.id],
                )
            ]
        return []


def attach_plans(
    report: Report, root: str, manager_pref: str = "auto", environ: Optional[Dict[str, str]] = None
) -> None:
    planner = Planner(report, root, manager_pref, environ)
    for finding in report.findings:
        if finding.suppressed:
            continue
        plans = planner.plans_for(finding)
        if not plans:
            continue
        report.fix_plans.extend(plans)
        primary = next((p for p in plans if not p.alternative), plans[0])
        finding.fix_plan_ref = primary.ref
        finding.alternative_plan_refs = [p.ref for p in plans if p is not primary]
