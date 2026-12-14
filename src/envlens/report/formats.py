"""Machine formats: JSON (report.v1), SARIF 2.1.0, Markdown, JUnit XML (FR-REP-002/003)."""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List
from xml.sax.saxutils import escape, quoteattr

from .. import catalog
from .._version import __version__
from ..models import Finding, Report

SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"
_SARIF_LEVEL = {"error": "error", "warning": "warning", "info": "note"}


def render_json(report: Report) -> str:
    return json.dumps(report.to_dict(), indent=2, sort_keys=False, ensure_ascii=False) + "\n"


def _uri(path: str, root: str) -> Dict[str, Any]:
    try:
        rel = os.path.relpath(path, root)
    except ValueError:
        rel = path
    if rel.startswith(".."):
        return {"uri": "file:///" + path.replace("\\", "/").lstrip("/")}
    return {"uri": rel.replace("\\", "/"), "uriBaseId": "%SRCROOT%"}


def render_sarif(report: Report) -> str:
    rules: Dict[str, Dict[str, Any]] = {}
    results: List[Dict[str, Any]] = []
    for f in report.visible_findings():
        if f.id not in rules:
            entry = catalog.catalog().get(f.id, {})
            rules[f.id] = {
                "id": f.id,
                "name": f.id,
                "shortDescription": {"text": entry.get("title", f.title)},
                "fullDescription": {"text": entry.get("explain", f.explain) or f.title},
                "help": {"text": entry.get("long", f.explain) or f.explain},
                "helpUri": "https://github.com/envlens/envlens/blob/main/docs/findings.md#%s" % f.id.lower(),
                "defaultConfiguration": {"level": _SARIF_LEVEL.get(entry.get("severity", f.severity), "warning")},
            }
        result: Dict[str, Any] = {
            "ruleId": f.id,
            "level": _SARIF_LEVEL.get(f.severity, "warning"),
            "message": {"text": f.title + (" " + "; ".join(f.evidence[:3]) if f.evidence else "")},
            "properties": {"confidence": f.confidence, "contexts": f.contexts},
        }
        if f.location:
            region: Dict[str, Any] = {"startLine": f.location.line, "startColumn": f.location.column + 1}
            if f.location.end_column is not None and f.location.end_column > f.location.column:
                region["endColumn"] = f.location.end_column + 1
            result["locations"] = [
                {"physicalLocation": {"artifactLocation": _uri(f.location.file, report.root), "region": region}}
            ]
        else:
            result["locations"] = [
                {
                    "physicalLocation": {
                        "artifactLocation": _uri(
                            os.path.join(report.root, "pyproject.toml")
                            if os.path.exists(os.path.join(report.root, "pyproject.toml"))
                            else report.root,
                            report.root,
                        )
                    }
                }
            ]
        plan = report.plan(f.fix_plan_ref)
        if plan is not None:
            result["fixes"] = [
                {
                    "description": {
                        "text": plan.title
                        + ": "
                        + " && ".join(s.shell_rendered.get("posix", s.description) for s in plan.steps)
                    }
                }
            ]
        results.append(result)
    doc = {
        "$schema": SARIF_SCHEMA,
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "EnvLens",
                        "version": __version__,
                        "semanticVersion": __version__,
                        "informationUri": "https://github.com/envlens/envlens",
                        "rules": [rules[k] for k in sorted(rules)],
                    }
                },
                "automationDetails": {"id": "envlens/%s" % report.run_id},
                "originalUriBaseIds": {
                    "%SRCROOT%": {"uri": "file:///" + report.root.replace("\\", "/").lstrip("/") + "/"}
                },
                "results": results,
            }
        ],
    }
    return json.dumps(doc, indent=2) + "\n"


def _md_escape(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_markdown(report: Report) -> str:
    counts = report.counts()
    lines = ["# EnvLens report", ""]
    if report.simulated:
        lines += ["> **SIMULATED** — demo data; nothing was inspected or changed.", ""]
    lines += [
        "- Project: `%s`" % report.project_name,
        "- Mode: %s" % report.mode,
        "- Summary: %d error(s), %d warning(s), %d info" % (counts["error"], counts["warning"], counts["info"]),
        "",
        "## Interpreters",
        "",
        "| Context | Interpreter | Source |",
        "|---|---|---|",
    ]
    for ctx in report.contexts:
        interp = report.interpreter(ctx.interpreter_ref)
        lines.append(
            "| %s | `%s` | %s |" % (ctx.id, _md_escape(interp.display_name if interp else "-"), _md_escape(ctx.source))
        )
    lines += ["", "## Findings", ""]
    if not report.visible_findings():
        lines.append("No problems found.")
    for f in report.visible_findings():
        lines.append("### %s `%s` — %s" % (f.severity.upper(), f.id, _md_escape(f.title)))
        if f.location:
            lines.append(
                "*%s:%d*"
                % (
                    os.path.relpath(f.location.file, report.root)
                    if not os.path.relpath(f.location.file, report.root).startswith("..")
                    else f.location.file,
                    f.location.line,
                )
            )
        lines.append("")
        for e in f.evidence:
            lines.append("- %s" % e)
        if f.explain:
            lines += ["", "**Why:** %s" % f.explain]
        if f.sign:
            lines += ["", "**How you'd notice:** `%s`" % f.sign]
        plan = report.plan(f.fix_plan_ref)
        if plan is not None:
            lines += ["", "**Fix:** %s" % plan.title, "", "```"]
            lines += [s.shell_rendered.get("posix", "") for s in plan.steps if s.shell_rendered]
            lines += ["```"]
        lines.append("")
    return "\n".join(lines) + "\n"


def render_junit(report: Report, fail_on: str = "error") -> str:
    order = {"error": 0, "warning": 1, "info": 2, "never": -1}
    threshold = order.get(fail_on, 0)
    by_id: Dict[str, List[Finding]] = {}
    for f in report.visible_findings():
        by_id.setdefault(f.id, []).append(f)
    cases = []
    failures = 0
    for fid in sorted(set(catalog.known_ids()) | set(by_id)):
        found = by_id.get(fid, [])
        name = "%s %s" % (fid, catalog.catalog().get(fid, {}).get("title", ""))
        if not found:
            continue
        failing = [f for f in found if threshold >= 0 and order.get(f.severity, 2) <= threshold]
        body = ""
        if failing:
            failures += 1
            text = "\n".join("%s %s %s" % (f.severity, f.title, f.location.file if f.location else "") for f in found)
            body = "<failure message=%s type=%s>%s</failure>" % (
                quoteattr(failing[0].title),
                quoteattr(failing[0].severity),
                escape(text),
            )
        else:
            body = "<system-out>%s</system-out>" % escape("\n".join(f.title for f in found))
        cases.append('    <testcase classname="envlens" name=%s>%s</testcase>' % (quoteattr(name.strip()), body))
    cases.insert(0, '    <testcase classname="envlens" name="environment check completed"/>')
    total_ms = report.timings.get("total", 0.0) / 1000.0
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<testsuites>\n  <testsuite name="EnvLens" tests="%d" failures="%d" time="%.3f">\n%s\n  </testsuite>\n'
        "</testsuites>\n"
    ) % (len(cases), failures, total_ms, "\n".join(cases))
