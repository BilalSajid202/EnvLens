"""Human text output following the message style guide (FR-REP-001, Appendix B)."""

from __future__ import annotations

import os
from typing import List, Optional

from .. import catalog
from ..fix.shells import detect_shell
from ..models import Finding, Report

_COLORS = {
    "error": "\033[31;1m",
    "warning": "\033[33;1m",
    "info": "\033[36m",
    "dim": "\033[2m",
    "bold": "\033[1m",
    "green": "\033[32;1m",
    "reset": "\033[0m",
}


class _Painter:
    def __init__(self, color: bool) -> None:
        self.color = color

    def __call__(self, text: str, style: str) -> str:
        return "%s%s%s" % (_COLORS[style], text, _COLORS["reset"]) if self.color else text


def _rel(path: str, root: str) -> str:
    try:
        rel = os.path.relpath(path, root)
        return path if rel.startswith("..") else rel
    except ValueError:
        return path


def _where(f: Finding, root: str) -> str:
    if not f.location:
        return ""
    loc = f.location
    cell = " cell %d" % (loc.cell_index + 1) if loc.cell_index is not None else ""
    return "%s%s:%d" % (_rel(loc.file, root), cell, loc.line)


def render_finding(f: Finding, report: Report, paint: _Painter, shell: str, verbose: bool) -> List[str]:
    label = {"error": "[ERROR]", "warning": "[WARN] ", "info": "[INFO] "}.get(f.severity, "[?]")
    lines = ["%s %s  %s" % (paint(label, f.severity), paint(f.id, "bold"), f.title)]
    if f.suppressed:
        lines[0] += paint("  (suppressed)", "dim")
    where = _where(f, report.root)
    if where:
        lines.append("  Where : %s" % where)
    for item in f.evidence[: (20 if verbose else 4)]:
        lines.append("  %s" % item if ":" in item[:20] else "  - %s" % item)
    if f.explain:
        lines.append("  Why   : %s" % f.explain)
    if f.sign:
        lines.append("  Sign  : %s" % f.sign)
    plan = report.plan(f.fix_plan_ref)
    if plan is not None:
        lines += _plan_lines("Fix", plan, shell)
        for ref in f.alternative_plan_refs[:1]:
            alt = report.plan(ref)
            if alt is not None:
                lines += _plan_lines("Alt", alt, shell)
    after = (plan.after if plan and plan.after else "") or catalog.catalog().get(f.id, {}).get("after", "")
    if after:
        lines.append("  After : %s" % after)
    if verbose and f.confidence != "certain":
        lines.append("  Confidence: %s" % f.confidence)
    return lines


def _plan_lines(label: str, plan: object, shell: str) -> List[str]:
    lines = ["  %-6s: %s" % (label, getattr(plan, "title"))]
    for step in getattr(plan, "steps"):
        rendered = step.shell_rendered.get(shell) if step.shell_rendered else ""
        if rendered:
            lines.append("          %s" % rendered)
    note = getattr(plan, "note", "")
    if note:
        lines.append("          (%s)" % note)
    return lines


def render_text(
    report: Report,
    *,
    color: bool = False,
    verbose: bool = False,
    quiet: bool = False,
    shell: Optional[str] = None,
    exit_code: Optional[int] = None,
) -> str:
    paint = _Painter(color)
    shell = shell or detect_shell()
    out: List[str] = []
    header = "EnvLens %s  ·  project: %s  ·  mode: %s" % (report.engine_version, report.project_name, report.mode)
    if report.simulated:
        header = (
            paint("SIMULATED — demo data, nothing on this computer was inspected or changed", "bold") + "\n" + header
        )
    out.append(header)
    if not quiet:
        for ctx in report.contexts:
            interp = report.interpreter(ctx.interpreter_ref)
            target = interp.display_name if interp else "(not resolved)"
            out.append(paint("  %-10s %s  [%s]" % (ctx.id, target, ctx.source), "dim"))
    out.append("")
    shown = report.visible_findings(include_suppressed=verbose)
    if not shown:
        out.append(paint("Env OK — no problems found.", "green"))
    for f in shown:
        if quiet and f.severity == "info":
            continue
        out.extend(render_finding(f, report, paint, shell, verbose))
        out.append("")
    if verbose and report.errors:
        out.append("EnvLens notes:")
        for err in report.errors:
            out.append("  %s %s %s" % (err.id, err.message, err.detail[:200]))
        out.append("")
    counts = report.counts()
    summary = "%d error%s, %d warning%s, %d info" % (
        counts["error"],
        "" if counts["error"] == 1 else "s",
        counts["warning"],
        "" if counts["warning"] == 1 else "s",
        counts["info"],
    )
    if exit_code is not None:
        summary += "  ·  exit code %d" % exit_code
    out.append(summary)
    return "\n".join(out) + "\n"
