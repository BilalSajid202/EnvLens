"""Reporters (FR-REP)."""

from __future__ import annotations

from typing import Optional

from ..models import Report
from .formats import render_json, render_junit, render_markdown, render_sarif
from .redact import Redactor
from .text import render_text

FORMATS = ("text", "json", "sarif", "markdown", "junit")

__all__ = [
    "FORMATS",
    "Redactor",
    "render",
    "render_json",
    "render_junit",
    "render_markdown",
    "render_sarif",
    "render_text",
]


def render(
    report: Report,
    fmt: str,
    *,
    color: bool = False,
    verbose: bool = False,
    quiet: bool = False,
    fail_on: str = "error",
    exit_code: Optional[int] = None,
) -> str:
    if fmt == "json":
        return render_json(report)
    if fmt == "sarif":
        return render_sarif(report)
    if fmt == "markdown":
        return render_markdown(report)
    if fmt == "junit":
        return render_junit(report, fail_on)
    return render_text(report, color=color, verbose=verbose, quiet=quiet, exit_code=exit_code)
