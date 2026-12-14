"""Run-context checks: notebook kernels (EL101–EL106, EL190) and scripts (EL110–EL113)."""

from __future__ import annotations

import os
import re
import shutil
from typing import List, Optional

from .. import catalog
from ..models import Context, Finding, Location
from ..paths import same_path
from .context import CheckContext


def _differs(ctx: CheckContext, a: Optional[Context], b: Optional[Context]) -> bool:
    if a is None or b is None or not a.interpreter_ref or not b.interpreter_ref:
        return False
    ia, ib = ctx.interp(a.interpreter_ref), ctx.interp(b.interpreter_ref)
    if ia is None or ib is None:
        return False
    return not same_path(ia.real_path or ia.path, ib.real_path or ib.path) and not same_path(ia.prefix, ib.prefix)


def _label(ctx: CheckContext, ref: Optional[str]) -> str:
    interp = ctx.interp(ref)
    if interp is None:
        return "(unknown)"
    return "%s (Python %s)" % (interp.path, interp.version or "?")


def check_contexts(ctx: CheckContext) -> List[Finding]:
    out: List[Finding] = []
    project = ctx.context("RC-PROJECT")
    run = ctx.context("RC-RUN")
    nb = ctx.context("RC-NB")
    term = ctx.context("RC-TERM")
    project_label = _label(ctx, project.interpreter_ref) if project else ""

    if nb and project and _differs(ctx, nb, project):
        out.append(
            catalog.make(
                "EL101",
                contexts=["RC-NB", "RC-PROJECT"],
                interpreter_ref=nb.interpreter_ref,
                evidence=[
                    "Notebook kernel : %s" % _label(ctx, nb.interpreter_ref),
                    "Project env     : %s" % project_label,
                ],
                confidence=nb.confidence,
                data={
                    "fix": [
                        {"action": "select_kernel", "target": project.interpreter_ref},
                        {
                            "action": "install",
                            "target": project.interpreter_ref,
                            "packages": ["ipykernel"],
                            "label": "Install ipykernel so the env is offered",
                        },
                    ]
                },
            )
        )
    if run and project and _differs(ctx, run, project):
        out.append(
            catalog.make(
                "EL110",
                contexts=["RC-RUN", "RC-PROJECT"],
                interpreter_ref=run.interpreter_ref,
                evidence=[
                    "Selected interpreter: %s" % _label(ctx, run.interpreter_ref),
                    "Project env         : %s" % project_label,
                ],
                confidence=run.confidence,
                data={"fix": [{"action": "select_interpreter", "target": project.interpreter_ref}]},
            )
        )
    out += _debug_checks(ctx, run)
    if term and run and _differs(ctx, term, run):
        out.append(
            catalog.make(
                "EL112",
                contexts=["RC-TERM", "RC-RUN"],
                interpreter_ref=term.interpreter_ref,
                evidence=[
                    "Terminal: %s (%s)" % (_label(ctx, term.interpreter_ref), term.source),
                    "Run     : %s" % _label(ctx, run.interpreter_ref),
                ],
                confidence="likely",
                data={"fix": [{"action": "activate", "target": run.interpreter_ref}]},
            )
        )
    out += _shebang_checks(ctx, project)
    out += _project_kernel_checks(ctx)
    return out


def _debug_checks(ctx: CheckContext, run: Optional[Context]) -> List[Finding]:
    out: List[Finding] = []
    for dbg in [c for c in ctx.contexts if c.id == "RC-DBG"]:
        loc = (
            Location(file=dbg.path, line=int(dbg.detail.split(":")[-1]) if dbg.detail.split(":")[-1].isdigit() else 1)
            if dbg.path
            else None
        )
        interp = ctx.interp(dbg.interpreter_ref)
        if interp is None or interp.health == "missing":
            out.append(
                catalog.make(
                    "EL111",
                    contexts=["RC-DBG"],
                    location=loc,
                    title="A debug configuration points to a Python that doesn't exist.",
                    evidence=["launch.json python: %s" % (interp.path if interp else dbg.source)],
                )
            )
        elif run and _differs(ctx, dbg, run):
            out.append(
                catalog.make(
                    "EL111",
                    contexts=["RC-DBG", "RC-RUN"],
                    location=loc,
                    interpreter_ref=dbg.interpreter_ref,
                    evidence=[
                        "Debug: %s" % _label(ctx, dbg.interpreter_ref),
                        "Run  : %s" % _label(ctx, run.interpreter_ref),
                    ],
                )
            )
    return out


def _shebang_checks(ctx: CheckContext, project: Optional[Context]) -> List[Finding]:
    out: List[Finding] = []
    for sb in [c for c in ctx.contexts if c.id == "RC-SHEBANG"]:
        loc = Location(file=sb.path, line=1, column=0, end_column=len(sb.detail))
        interp = ctx.interp(sb.interpreter_ref)
        if interp is None or interp.health == "missing":
            if os.name == "nt":
                continue  # shebangs are only honoured by the py launcher on Windows
            out.append(
                catalog.make(
                    "EL113",
                    contexts=["RC-SHEBANG"],
                    location=loc,
                    title="This script's '#!' line points to a Python that doesn't exist.",
                    evidence=[sb.detail],
                )
            )
        elif project and _differs(ctx, sb, project) and sb.source == "shebang":
            out.append(
                catalog.make(
                    "EL113",
                    contexts=["RC-SHEBANG", "RC-PROJECT"],
                    location=loc,
                    interpreter_ref=sb.interpreter_ref,
                    evidence=[sb.detail, "Project env: %s" % _label(ctx, project.interpreter_ref)],
                )
            )
    return out


def _project_kernel_checks(ctx: CheckContext) -> List[Finding]:
    """EL102: the project env cannot be used as a kernel."""
    out: List[Finding] = []
    project = ctx.project
    if project is None or not ctx.has_notebooks or project.health in ("missing", "not-analysed"):
        return out
    if "ipykernel" not in project.dist_index():
        out.append(
            catalog.make(
                "EL102",
                contexts=["RC-NB", "RC-PROJECT"],
                interpreter_ref=project.ref,
                evidence=["%s has no ipykernel" % project.path],
                data={"fix": [{"action": "install", "target": project.ref, "packages": ["ipykernel"]}]},
            )
        )
    return out


def check_notebook_specific(ctx: CheckContext) -> List[Finding]:
    """EL105 (!pip targets another Python) and EL190 (not analysed)."""
    out: List[Finding] = []
    nb_ctx = ctx.context("RC-NB")
    kernel = ctx.interp(nb_ctx.interpreter_ref) if nb_ctx else None
    for nb in ctx.notebooks:
        if nb.language and nb.language != "python":
            out.append(
                catalog.make(
                    "EL190",
                    location=Location(file=nb.path),
                    title="This %s notebook was not analysed (EnvLens checks Python only)." % nb.language.capitalize(),
                    evidence=["Kernel language: %s" % nb.language],
                )
            )
            continue
        if ctx.extras.get("remote_kernel"):
            out.append(
                catalog.make(
                    "EL190",
                    location=Location(file=nb.path),
                    title="This kernel runs on another machine; checks are limited.",
                    evidence=[str(ctx.extras.get("remote_kernel"))],
                )
            )
        path_pip = shutil.which("pip", path=ctx.environ.get("PATH", ""))
        for pip in nb.pip_lines:
            if pip.kind != "!" or kernel is None:
                continue
            pip_prefix = os.path.dirname(os.path.dirname(path_pip)) if path_pip else ""
            if path_pip and same_path(pip_prefix, kernel.prefix):
                continue
            out.append(
                catalog.make(
                    "EL105",
                    contexts=["RC-NB"],
                    interpreter_ref=kernel.ref,
                    confidence="likely",
                    location=Location(
                        file=nb.path, cell_index=pip.cell_index, line=pip.line, column=0, end_column=len(pip.text)
                    ),
                    evidence=[
                        "'!pip' resolves to: %s" % (path_pip or "(not on PATH)"),
                        "Kernel Python      : %s" % kernel.path,
                    ],
                    data={"replacement": re.sub(r"^!\s*", "%", pip.text)},
                )
            )
    return out


def check_kernelspecs(ctx: CheckContext) -> List[Finding]:
    """EL103 (stale), EL104 (name mismatch), EL106 (wrapper). Run by `kernels` and `scan`."""
    out: List[Finding] = []
    for spec in ctx.kernelspecs:
        loc = Location(file=os.path.join(spec.path, "kernel.json"))
        if not spec.is_python:
            continue
        if spec.wrapper and spec.wrapper not in ("python",):
            out.append(
                catalog.make(
                    "EL106",
                    location=loc,
                    title="Kernel '%s' starts Python through '%s'." % (spec.display_name, spec.wrapper),
                    evidence=[" ".join(spec.argv[:6])],
                )
            )
            if spec.python is None:
                continue
        if spec.python is None or not os.path.exists(spec.python):
            out.append(
                catalog.make(
                    "EL103",
                    location=loc,
                    title="Kernel '%s' points to a Python that no longer exists." % spec.display_name,
                    evidence=["argv[0]: %s" % (spec.argv[0] if spec.argv else "?"), "Folder : %s" % spec.path],
                    data={
                        "kernel": spec.name,
                        "fix": [{"action": "remove_kernelspec", "kernel": spec.name, "path": spec.path}],
                    },
                )
            )
            continue
        match = re.search(r"(\d)\.(\d{1,2})", spec.display_name)
        interp = next((i for i in ctx.interpreters.values() if same_path(i.path, spec.python)), None)
        if match and interp and interp.version and not interp.version.startswith("%s.%s" % match.groups()):
            out.append(
                catalog.make(
                    "EL104",
                    location=loc,
                    title="Kernel '%s' actually starts Python %s." % (spec.display_name, interp.version),
                    evidence=["kernel.json argv[0]: %s" % spec.python],
                )
            )
    return out
