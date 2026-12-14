"""Rule engine: bundled/local rule packs plus built-in checks (FR-RULE)."""

from __future__ import annotations

import datetime
from typing import List, Optional

from ..models import Finding
from .checks_contexts import check_contexts, check_kernelspecs, check_notebook_specific
from .checks_env import check_deep, check_global_env, check_interpreter, check_rulepack
from .checks_imports import ImportChecker, check_manifests, import_to_distribution
from .context import CheckContext, SourceFile
from .rulepack import RulePack, load_rulepack, validate_pack

__all__ = [
    "CheckContext",
    "RulePack",
    "SourceFile",
    "evaluate",
    "import_to_distribution",
    "load_rulepack",
    "validate_pack",
]


def evaluate(ctx: CheckContext, today: Optional[datetime.date] = None) -> List[Finding]:
    """Run every check. Each check is isolated: one failure becomes EL999 data, not a crash."""
    today = today or datetime.date.today()
    findings: List[Finding] = []

    def guarded(name: str, func, *args):  # type: ignore[no-untyped-def]
        try:
            findings.extend(func(*args))
        except Exception as exc:  # noqa: BLE001 - §5.2: one fault, one place
            from .. import catalog

            findings.append(
                catalog.make(
                    "EL999",
                    title="Check '%s' failed internally." % name,
                    evidence=["%s: %s" % (type(exc).__name__, exc)],
                )
            )

    for interp in sorted(ctx.interpreters.values(), key=lambda i: i.ref):
        guarded("interpreter", check_interpreter, interp, ctx, today)
        if interp.distributions:
            before = len(findings)
            guarded("rulepack", check_rulepack, interp, ctx)
            guarded("deep", check_deep, interp, ctx, findings[before:])
    guarded("environment", check_global_env, ctx)
    guarded("contexts", check_contexts, ctx)
    guarded("notebooks", check_notebook_specific, ctx)
    if ctx.kernelspecs:
        guarded("kernelspecs", check_kernelspecs, ctx)
    checker = ImportChecker(ctx)
    guarded("imports", checker.run)
    guarded("manifests", check_manifests, ctx, checker)
    return _dedupe(findings)


def _dedupe(findings: List[Finding]) -> List[Finding]:
    seen = set()
    out: List[Finding] = []
    for f in findings:
        key = (f.id, f.title, f.interpreter_ref, f.location.sort_key() if f.location else None)
        if key in seen:
            continue
        seen.add(key)
        out.append(f)
    return out
