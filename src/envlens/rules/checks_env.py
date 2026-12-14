"""Interpreter health checks: EL010–EL072, EL250, EL330/331, rule-pack EL2xx, deep EL260."""

from __future__ import annotations

import datetime
import os
import platform
import sys
from typing import Dict, List, Tuple

from .. import catalog
from ..discovery import windows_long_paths_enabled
from ..inspect.static import venv_recorded_prefix
from ..models import Distribution, Finding, Interpreter
from ..paths import is_within, same_path
from ..versioning import SpecifierSet, canonicalize_name, environment_from_facts, evaluate_marker
from ..versioning.requirements import InvalidRequirement, parse_requirement
from .context import CheckContext
from .rulepack import match_rule

#: End-of-life dates (first day after support ends).
EOL = {
    (3, 8): (2024, 10, 7),
    (3, 9): (2025, 10, 31),
    (3, 10): (2026, 10, 31),
    (3, 11): (2027, 10, 31),
    (3, 12): (2028, 10, 31),
    (3, 13): (2029, 10, 31),
}
_SYNC_DIRS = ("onedrive", "dropbox", "icloud drive", "mobile documents", "google drive", "box sync")


def _f(fid: str, interp: Interpreter, ctx: CheckContext, **kw: object) -> Finding:
    finding = catalog.make(fid, interpreter_ref=interp.ref, contexts=ctx.contexts_for(interp.ref), **kw)  # type: ignore[arg-type]
    return finding


def check_interpreter(interp: Interpreter, ctx: CheckContext, today: datetime.date) -> List[Finding]:
    out: List[Finding] = []
    facts = interp.facts
    if interp.kind == "store-stub":
        out.append(
            _f("EL012", interp, ctx, evidence=["Path: %s" % interp.path], data={"fix": [{"action": "install_python"}]})
        )
        return out
    if interp.health == "missing":
        is_env = os.path.isfile(os.path.join(interp.prefix, "pyvenv.cfg")) or interp.kind == "conda"
        out.append(
            _f(
                "EL010",
                interp,
                ctx,
                evidence=["Missing: %s" % interp.path],
                title=None if is_env else "This Python doesn't exist: %s" % interp.path,
                data={"fix": [{"action": "recreate", "target": interp.ref}] if is_env else []},
            )
        )
        return out
    cfg = facts.get("pyvenv_cfg") or {}
    if not cfg and interp.kind == "venv":
        from ..inspect.static import read_pyvenv_cfg

        cfg = read_pyvenv_cfg(interp.prefix)
    out += _venv_base_checks(interp, ctx, cfg)
    out += _version_checks(interp, ctx, today)
    out += _arch_checks(interp, ctx)
    out += _pip_checks(interp, ctx)
    out += _metadata_checks(interp, ctx)
    out += _location_checks(interp, ctx)
    out += _conda_checks(interp, ctx)
    return out


def _venv_base_checks(interp: Interpreter, ctx: CheckContext, cfg: Dict[str, str]) -> List[Finding]:
    out: List[Finding] = []
    if not cfg:
        return out
    home = cfg.get("home", "")
    if home and not os.path.isdir(home):
        out.append(
            _f(
                "EL010",
                interp,
                ctx,
                evidence=["pyvenv.cfg home = %s (missing)" % home],
                data={"fix": [{"action": "recreate", "target": interp.ref}]},
            )
        )
    recorded_version = cfg.get("version_info") or cfg.get("version") or ""
    if recorded_version and interp.health == "ok" and interp.version:
        rec = recorded_version.split(".")[:2]
        cur = interp.version.split(".")[:2]
        if rec != cur:
            out.append(
                _f(
                    "EL011",
                    interp,
                    ctx,
                    evidence=["Created with Python %s; now starts Python %s" % (recorded_version, interp.version)],
                    data={"fix": [{"action": "recreate", "target": interp.ref}]},
                )
            )
    recorded = venv_recorded_prefix(interp.prefix)
    if recorded and not same_path(recorded, interp.prefix):
        out.append(
            _f(
                "EL014",
                interp,
                ctx,
                evidence=["Created at: %s" % recorded, "Now at: %s" % interp.prefix],
                data={"fix": [{"action": "recreate", "target": interp.ref}]},
            )
        )
    return out


def _version_checks(interp: Interpreter, ctx: CheckContext, today: datetime.date) -> List[Finding]:
    vt = interp.version_tuple
    if len(vt) < 2 or vt == (0,):
        return []
    if vt[:2] < (3, 8):
        return [
            _f(
                "EL020",
                interp,
                ctx,
                severity="error",
                title="This is Python %s; most packages no longer support it." % interp.version,
                evidence=["Python %s" % interp.version],
                data={"fix": [{"action": "install_python"}]},
            )
        ]
    eol = EOL.get((vt[0], vt[1]))
    if eol and today >= datetime.date(*eol):
        return [
            _f(
                "EL020",
                interp,
                ctx,
                severity="warning",
                title="Python %d.%d reached end of life on %04d-%02d-%02d." % (vt[0], vt[1], *eol),
                evidence=["Python %s" % interp.version],
                data={"fix": [{"action": "install_python"}]},
            )
        ]
    return []


def _arch_checks(interp: Interpreter, ctx: CheckContext) -> List[Finding]:
    facts = interp.facts
    out: List[Finding] = []
    machine = str(facts.get("machine") or "").lower()
    host_machine = platform.machine().lower()
    os_64 = (
        host_machine in ("amd64", "x86_64", "arm64", "aarch64")
        or os.environ.get("PROCESSOR_ARCHITEW6432", "").lower() == "amd64"
    )
    if facts.get("pointer_bits") == 32 and os_64:
        out.append(
            _f(
                "EL040",
                interp,
                ctx,
                evidence=["%s, 32-bit pointers" % (facts.get("machine") or "?")],
                data={"fix": [{"action": "install_python"}]},
            )
        )
    arm_host = host_machine in ("arm64", "aarch64")
    if arm_host and machine in ("x86_64", "amd64", "i386", "x86"):
        out.append(
            _f(
                "EL041",
                interp,
                ctx,
                evidence=["Computer: %s; this Python: %s" % (host_machine, machine)],
                data={"fix": [{"action": "install_python"}]},
            )
        )
    return out


def _pip_checks(interp: Interpreter, ctx: CheckContext) -> List[Finding]:
    status = interp.facts.get("pip_status")
    out: List[Finding] = []
    if interp.facts.get("externally_managed"):
        out.append(
            _f(
                "EL050",
                interp,
                ctx,
                evidence=["EXTERNALLY-MANAGED marker present"],
                data={"fix": [{"action": "create_venv", "target": interp.ref}]},
            )
        )
    if status == "missing" and interp.kind not in ("conda",):
        out.append(_f("EL051", interp, ctx, data={"fix": [{"action": "ensurepip", "target": interp.ref}]}))
    elif status == "broken":
        missing = interp.facts.get("pip_missing_files") or []
        out.append(
            _f(
                "EL052",
                interp,
                ctx,
                evidence=["Missing pip files: %s" % ", ".join(missing)] if missing else [],
                data={"fix": [{"action": "ensurepip", "target": interp.ref}]},
            )
        )
    if interp.facts.get("purelib_writable") is False and not interp.facts.get("externally_managed"):
        out.append(
            _f(
                "EL072",
                interp,
                ctx,
                evidence=["Site-packages is read-only for this user"],
                data={"fix": [{"action": "create_venv", "target": interp.ref}]},
            )
        )
    return out


def _metadata_checks(interp: Interpreter, ctx: CheckContext) -> List[Finding]:
    out: List[Finding] = []
    user_site = set(interp.facts.get("user_site_distributions") or [])
    by_dir: Dict[Tuple[str, str], List[Distribution]] = {}
    for dist in interp.distributions:
        if dist.normalized in user_site and is_within(dist.location, str(interp.facts.get("user_site") or "~nope")):
            continue
        by_dir.setdefault((os.path.normcase(dist.location), dist.normalized), []).append(dist)
    for (_, _name), dists in sorted(by_dir.items()):
        if len(dists) > 1:
            out.append(
                _f(
                    "EL060",
                    interp,
                    ctx,
                    title="Two versions of %s are installed on top of each other." % dists[0].name,
                    evidence=[os.path.basename(d.metadata_dir) for d in dists],
                    data={
                        "package": dists[0].name,
                        "fix": [
                            {
                                "action": "reinstall",
                                "target": interp.ref,
                                "packages": [dists[0].name],
                                "versions": [d.version for d in dists],
                            }
                        ],
                    },
                )
            )
    for err in interp.facts.get("distribution_errors") or []:
        path = str(err.get("path", ""))
        out.append(
            _f(
                "EL910",
                interp,
                ctx,
                title="Package information is damaged: %s" % os.path.basename(path),
                evidence=[str(err.get("error", ""))],
            )
        )
    overlap = interp.facts.get("user_site_overlap") or []
    if overlap:
        out.append(
            _f(
                "EL061",
                interp,
                ctx,
                evidence=["User site: %s" % interp.facts.get("user_site"), "Overlapping: %s" % ", ".join(overlap[:10])],
                data={"packages": overlap},
            )
        )
    out += _broken_requirements(interp, ctx)
    return out


def _broken_requirements(interp: Interpreter, ctx: CheckContext) -> List[Finding]:
    out: List[Finding] = []
    index = interp.dist_index()
    env = environment_from_facts(interp.facts)
    for dist in sorted(interp.distributions, key=lambda d: d.normalized):
        for raw in dist.requires:
            try:
                req = parse_requirement(raw)
            except InvalidRequirement:
                continue
            if req.marker and not evaluate_marker(req.marker, env):
                continue
            dep = index.get(req.key)
            if dep is None:
                out.append(
                    _f(
                        "EL250",
                        interp,
                        ctx,
                        severity="error",
                        title="%s needs %s, which is not installed." % (dist.name, req.name),
                        evidence=["%s %s requires %s" % (dist.name, dist.version, raw)],
                        data={
                            "package": dist.name,
                            "fix": [{"action": "install", "target": interp.ref, "packages": [req.pip_spec()]}],
                        },
                    )
                )
            elif req.specifier and not req.specifier.contains(dep.version):
                out.append(
                    _f(
                        "EL250",
                        interp,
                        ctx,
                        severity="warning",
                        confidence="likely",
                        title="%s needs %s%s, but %s is installed." % (dist.name, req.name, req.specifier, dep.version),
                        evidence=["%s %s requires %s" % (dist.name, dist.version, raw)],
                        data={
                            "package": dist.name,
                            "fix": [{"action": "install", "target": interp.ref, "packages": [req.pip_spec()]}],
                        },
                    )
                )
    return out


def check_global_env(ctx: CheckContext) -> List[Finding]:
    """EL062: variables that affect every interpreter, reported once."""
    env = ctx.environ
    out: List[Finding] = []
    if env.get("PYTHONHOME"):
        out.append(
            catalog.make(
                "EL062",
                severity="error",
                title="PYTHONHOME is set, which breaks other Pythons.",
                evidence=["PYTHONHOME=%s" % env["PYTHONHOME"]],
            )
        )
    if env.get("PYTHONPATH"):
        out.append(
            catalog.make(
                "EL062",
                severity="warning",
                title="PYTHONPATH is set, so Python also looks in other folders.",
                evidence=["PYTHONPATH=%s" % env["PYTHONPATH"]],
            )
        )
    return out


def _location_checks(interp: Interpreter, ctx: CheckContext) -> List[Finding]:
    out: List[Finding] = []
    prefix = interp.prefix or ""
    lower = prefix.replace("\\", "/").lower()
    sync_roots = [os.environ.get(k, "") for k in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")]
    in_sync = any(r and is_within(prefix, r) for r in sync_roots) or any("/%s" % d in lower for d in _SYNC_DIRS)
    if in_sync and interp.kind in ("venv", "conda"):
        out.append(_f("EL070", interp, ctx, evidence=["Environment: %s" % prefix]))
    if sys.platform == "win32" and interp.kind in ("venv", "conda") and len(prefix) > 120:
        if windows_long_paths_enabled() is False:
            out.append(_f("EL071", interp, ctx, evidence=["Prefix is %d characters long" % len(prefix)]))
    return out


def _conda_checks(interp: Interpreter, ctx: CheckContext) -> List[Finding]:
    out: List[Finding] = []
    if interp.kind != "conda":
        return out
    pip_installed = sorted(d.name for d in interp.distributions if d.installer.strip() == "pip")
    if pip_installed:
        out.append(_f("EL330", interp, ctx, evidence=["Installed with pip: %s" % ", ".join(pip_installed[:12])]))
    if sys.platform == "win32":
        active = (interp.facts.get("parent_env") or ctx.environ).get("CONDA_PREFIX", "")
        dll_failure = any("DLL load failed" in r.message for r in ctx.deep.get(interp.ref, []))
        if dll_failure or (active and not same_path(active, interp.prefix)):
            out.append(
                _f(
                    "EL331",
                    interp,
                    ctx,
                    confidence="certain" if dll_failure else "possible",
                    evidence=["Active conda env: %s" % (active or "(none)")],
                    data={"fix": [{"action": "select_interpreter", "target": interp.ref}]},
                )
            )
    return out


def check_rulepack(interp: Interpreter, ctx: CheckContext) -> List[Finding]:
    out: List[Finding] = []
    deep = {r.module: r for r in ctx.deep.get(interp.ref, [])}
    for rule in ctx.rulepack.rules:
        match = match_rule(rule, interp)
        if match is None:
            continue
        evidence, _ = match
        data = rule.data
        confidence = str(data.get("confidence", "likely"))
        module = data.get("deep_module")
        if module and module in deep:
            result = deep[module]
            signs = data.get("deep_sign") or []
            if not result.ok and any(s in result.message for s in signs):
                confidence = "certain"
                evidence.append("Deep check: import %s → %s: %s" % (module, result.error_type, result.message))
            elif result.ok:
                continue  # it actually imports; the rule does not bite here
        fixes = [dict(f, target=interp.ref) for f in data["fix"]]
        finding = Finding(
            id=rule.id,
            rule_id=rule.id,
            severity=str(data["severity"]),
            title=str(data["title"]),
            explain=str(data["explain"]),
            sign=str(data.get("sign", "")),
            confidence=confidence,
            evidence=evidence,
            interpreter_ref=interp.ref,
            contexts=ctx.contexts_for(interp.ref),
            source="local" if rule.source == "local" else "rulepack",
            data={"fix": fixes, "references": data.get("references", [])},
        )
        out.append(finding)
    return out


def check_deep(interp: Interpreter, ctx: CheckContext, rule_hits: List[Finding]) -> List[Finding]:
    """EL260 for deep import failures not already explained by a rule."""
    out: List[Finding] = []
    explained = {
        str(m)
        for f in rule_hits
        for m in [ctx.rulepack.rule(f.id).data.get("deep_module")]  # type: ignore[union-attr]
        if ctx.rulepack.rule(f.id) is not None and f.confidence == "certain"
    }
    for result in ctx.deep.get(interp.ref, []):
        if result.ok or result.module in explained:
            continue
        dist = ctx.rulepack.import_map.get(result.module, result.module)
        out.append(
            _f(
                "EL260",
                interp,
                ctx,
                title="'%s' fails to import in this environment." % result.module,
                sign="%s: %s" % (result.error_type, result.message),
                evidence=["import %s → %s: %s" % (result.module, result.error_type, result.message)],
                data={"fix": [{"action": "reinstall", "target": interp.ref, "packages": [dist]}]},
            )
        )
    return out


def installed_satisfies(interp: Interpreter, name: str, spec: str = "") -> bool:
    dist = interp.dist_index().get(canonicalize_name(name))
    return dist is not None and (not spec or SpecifierSet(spec).contains(dist.version))
