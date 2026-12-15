"""Rule packs: loading, validation (FR-RULE-001), local overrides (FR-RULE-004),
and evaluation (FR-RULE-003)."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .._version import RULEPACK_SCHEMA
from ..catalog import load_data
from ..models import EngineError, Interpreter
from ..versioning import (
    InvalidRequirement,
    InvalidSpecifier,
    SpecifierSet,
    canonicalize_name,
    parse_requirement,
)

_ID_RE = re.compile(r"^EL2\d\d$")
_SEVERITIES = ("error", "warning", "info")
_CONFIDENCES = ("certain", "likely", "possible")
_ACTIONS = ("install", "uninstall", "recreate")
_REQUIRED = ("id", "title", "severity", "applies_when", "explain", "fix")
_ALLOWED = set(_REQUIRED) | {
    "confidence",
    "sign",
    "deep_sign",
    "deep_module",
    "references",
    "added_in",
    "last_reviewed",
    "platform",
}


class RuleError(ValueError):
    def __init__(self, path: str, message: str) -> None:
        super().__init__("%s: %s" % (path, message))
        self.path = path
        self.message = message


@dataclass
class Rule:
    data: Dict[str, Any]
    source: str = "bundled"  # bundled | local

    @property
    def id(self) -> str:
        return str(self.data["id"])


@dataclass
class RulePack:
    version: str
    rules: List[Rule] = field(default_factory=list)
    import_map: Dict[str, str] = field(default_factory=dict)
    errors: List[EngineError] = field(default_factory=list)
    conflicts: List[str] = field(default_factory=list)

    def rule(self, rule_id: str) -> Optional[Rule]:
        for rule in self.rules:
            if rule.id == rule_id:
                return rule
        return None


def _validate_specs(where: str, packages: Any) -> None:
    if not isinstance(packages, dict):
        raise RuleError(where, "must be an object of {package: specifier}")
    for name, spec in packages.items():
        if not isinstance(name, str) or not re.match(r"^[A-Za-z0-9][A-Za-z0-9._-]*$", name):
            raise RuleError(where + "." + str(name), "invalid package name")
        try:
            SpecifierSet(str(spec))
        except InvalidSpecifier as exc:
            raise RuleError(where + "." + name, str(exc)) from None


def validate_rule(rule: Any, path: str) -> None:
    """Raise :class:`RuleError` with a JSON path to the bad field."""
    _validate_header(rule, path)
    _validate_when(rule["applies_when"], path + ".applies_when")
    _validate_fixes(rule["fix"], path + ".fix")


def _validate_header(rule: Any, path: str) -> None:
    if not isinstance(rule, dict):
        raise RuleError(path, "rule must be an object")
    for key in _REQUIRED:
        if key not in rule:
            raise RuleError(path + "." + key, "required field missing")
    unknown = set(rule) - _ALLOWED
    if unknown:
        raise RuleError(path + "." + sorted(unknown)[0], "unknown field")
    if not _ID_RE.match(str(rule["id"])):
        raise RuleError(path + ".id", "rule ids must look like EL2xx")
    if rule["severity"] not in _SEVERITIES:
        raise RuleError(path + ".severity", "must be one of %s" % ", ".join(_SEVERITIES))
    if rule.get("confidence", "likely") not in _CONFIDENCES:
        raise RuleError(path + ".confidence", "must be one of %s" % ", ".join(_CONFIDENCES))
    if len(re.findall(r"[.!?](\s|$)", str(rule["explain"]))) > 3:
        raise RuleError(path + ".explain", "at most 3 sentences")


def _validate_when(when: Any, path: str) -> None:
    if not isinstance(when, dict):
        raise RuleError(path, "must be an object")
    if "python" in when:
        try:
            SpecifierSet(str(when["python"]))
        except InvalidSpecifier as exc:
            raise RuleError(path + ".python", str(exc)) from None
    if "platform" in when and not isinstance(when["platform"], list):
        raise RuleError(path + ".platform", "must be a list")
    for key in ("packages", "any_package"):
        if key in when:
            _validate_specs(path + "." + key, when[key])


def _validate_fixes(fixes: Any, path: str) -> None:
    if not isinstance(fixes, list) or not fixes:
        raise RuleError(path, "must be a non-empty list")
    for i, fix in enumerate(fixes):
        fpath = "%s[%d]" % (path, i)
        if not isinstance(fix, dict):
            raise RuleError(fpath, "must be an object")
        if set(fix) - {"label", "action", "packages", "when"}:
            raise RuleError(fpath, "only label/action/packages/when allowed (no free-form commands)")
        if fix.get("action") not in _ACTIONS:
            raise RuleError(fpath + ".action", "must be one of %s" % ", ".join(_ACTIONS))
        for j, pkg in enumerate(fix.get("packages", []) or []):
            try:
                req = parse_requirement(str(pkg))
            except InvalidRequirement as exc:
                raise RuleError("%s.packages[%d]" % (fpath, j), str(exc)) from None
            if req.url or req.marker:
                raise RuleError("%s.packages[%d]" % (fpath, j), "URLs and markers are not allowed")


def validate_pack(data: Any) -> List[RuleError]:
    errors: List[RuleError] = []
    if not isinstance(data, dict):
        return [RuleError("$", "rule pack must be a JSON object")]
    schema = data.get("schema")
    if schema not in (RULEPACK_SCHEMA, None):
        errors.append(RuleError("$.schema", "unsupported schema %r (expected %s)" % (schema, RULEPACK_SCHEMA)))
        return errors
    rules = data.get("rules", [])
    if not isinstance(rules, list):
        return [RuleError("$.rules", "must be a list")]
    seen = set()
    for i, rule in enumerate(rules):
        try:
            validate_rule(rule, "rules[%d]" % i)
            if rule["id"] in seen:
                raise RuleError("rules[%d].id" % i, "duplicate id %s" % rule["id"])
            seen.add(rule["id"])
        except RuleError as exc:
            errors.append(exc)
    imap = data.get("import_map", {})
    if not isinstance(imap, dict):
        errors.append(RuleError("$.import_map", "must be an object"))
    return errors


def load_rulepack(local_files: Optional[List[str]] = None, base_dir: str = ".", use_updates: bool = False) -> RulePack:
    bundled = load_data("rulepack.json")
    if use_updates:  # FR-RULE-005: a verified, newer downloaded pack replaces the bundled one
        from .updates import UpdateError, load_stored

        try:
            bundled = load_stored()
        except UpdateError as exc:
            note = EngineError("EL922", "Using bundled rules: %s" % exc)
            pack = load_rulepack(local_files, base_dir, use_updates=False)
            pack.errors.append(note)
            return pack
    pack = RulePack(version=str(bundled.get("version", "")), import_map=dict(bundled.get("import_map", {})))
    for i, data in enumerate(bundled.get("rules", [])):
        try:
            validate_rule(data, "bundled.rules[%d]" % i)
            pack.rules.append(Rule(data, "bundled"))
        except RuleError as exc:
            pack.errors.append(EngineError("EL920", str(exc)))
    for file_ in local_files or []:
        path = file_ if os.path.isabs(file_) else os.path.join(base_dir, file_)
        _load_local(pack, path)
    return pack


def _load_local(pack: RulePack, path: str) -> None:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        pack.errors.append(EngineError("EL920", "cannot read rule file %s: %s" % (path, exc)))
        return
    schema = data.get("schema") if isinstance(data, dict) else None
    if isinstance(schema, str) and schema.startswith("envlens.rulepack/") and schema != RULEPACK_SCHEMA:
        pack.errors.append(EngineError("EL921", "%s needs schema %s; bundled rules used" % (path, schema)))
        return
    for i, rule in enumerate(data.get("rules", []) if isinstance(data, dict) else []):
        try:
            validate_rule(rule, "%s:rules[%d]" % (os.path.basename(path), i))
        except RuleError as exc:
            pack.errors.append(EngineError("EL920", str(exc)))
            continue
        existing = pack.rule(rule["id"])
        if existing is not None:
            pack.conflicts.append("%s overrides bundled %s" % (path, rule["id"]))
            pack.rules.remove(existing)
        pack.rules.append(Rule(rule, "local"))
    if isinstance(data, dict) and isinstance(data.get("import_map"), dict):
        pack.import_map.update({str(k): str(v) for k, v in data["import_map"].items()})


def _platform_matches(when: Dict[str, Any], interp: Interpreter) -> bool:
    platforms = when.get("platform")
    if not platforms:
        return True
    current = str(interp.facts.get("platform") or (interp.facts.get("markers") or {}).get("sys_platform", ""))
    return any(current.startswith(p) for p in platforms)


def match_rule(rule: Rule, interp: Interpreter) -> Optional[Tuple[List[str], List[str]]]:
    """Return (evidence, matched package names) if ``rule`` applies to ``interp``."""
    when = rule.data["applies_when"]
    evidence: List[str] = []
    if not _platform_matches(when, interp):
        return None
    if "python" in when:
        if not interp.version or not SpecifierSet(str(when["python"])).contains(interp.version):
            return None
        evidence.append("Python %s matches %s" % (interp.version, when["python"]))
    index = interp.dist_index()
    matched: List[str] = []
    for name, spec in (when.get("packages") or {}).items():
        dist = index.get(canonicalize_name(name))
        if dist is None or not SpecifierSet(str(spec)).contains(dist.version):
            return None
        evidence.append("%s %s installed (rule: %s)" % (dist.name, dist.version, spec))
        matched.append(dist.name)
    any_pkgs = when.get("any_package") or {}
    if any_pkgs:
        hit = False
        for name, spec in any_pkgs.items():
            dist = index.get(canonicalize_name(name))
            if dist is not None and SpecifierSet(str(spec)).contains(dist.version):
                evidence.append("%s %s installed (rule: %s)" % (dist.name, dist.version, spec))
                matched.append(dist.name)
                hit = True
        if not hit:
            return None
    if not matched and "python" not in when:
        return None
    return evidence, matched
