"""Layered configuration (FR-CFG-001..004).

Precedence, lowest to highest: built-in defaults → user config →
``pyproject.toml [tool.envlens]`` → ``envlens.toml`` → editor settings → CLI flags.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from typing import Any, Dict, List, Optional

from .manifests import toml
from .paths import user_config_file

#: Finding IDs that are reported only when explicitly selected.
DEFAULT_OFF = frozenset({"EL306", "EL396"})
FAIL_ON = ("error", "warning", "info", "never")


class ConfigError(ValueError):
    """Unparseable configuration (X-39): CLI exits 2, the editor uses defaults."""


@dataclass
class Config:
    select: List[str] = field(default_factory=list)
    ignore: List[str] = field(default_factory=list)
    severity_overrides: Dict[str, str] = field(default_factory=dict)
    fail_on: str = "error"
    exclude: List[str] = field(default_factory=list)
    extra_paths: List[str] = field(default_factory=list)
    import_map: Dict[str, str] = field(default_factory=dict)
    rules: List[str] = field(default_factory=list)
    deep: bool = False
    deep_packages: List[str] = field(default_factory=list)
    timeout: float = 10.0
    project_env: str = ""
    manager: str = "auto"
    max_files: int = 5000
    rule_updates: bool = False  # FR-RULE-005: use a downloaded, signature-verified rule pack
    # Provenance and problems, not user keys.
    sources: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    base_dir: str = "."

    def is_enabled(self, finding_id: str) -> bool:
        def hit(patterns: List[str]) -> bool:
            return any(finding_id == p or (p and finding_id.startswith(p)) for p in patterns)

        if self.ignore and hit(self.ignore):
            return False
        if self.select:
            return hit(self.select)
        return finding_id not in DEFAULT_OFF

    def explicitly_selected(self, finding_id: str) -> bool:
        return any(finding_id == p or finding_id.startswith(p) for p in self.select)


_KEYS = {f.name for f in fields(Config)} - {"sources", "warnings", "base_dir"}
_LIST_KEYS = {"select", "ignore", "exclude", "extra_paths", "rules", "deep_packages"}
_DICT_KEYS = {"severity_overrides", "import_map"}


def _coerce_list(value: Any) -> Any:
    if isinstance(value, str):
        value = [v.strip() for v in value.split(",") if v.strip()]
    if not isinstance(value, list):
        raise TypeError("expected a list")
    return [str(v) for v in value]


def _coerce_dict(key: str, value: Any) -> Any:
    if not isinstance(value, dict):
        raise TypeError("expected a table")
    out = {str(k): str(v) for k, v in value.items()}
    if key == "severity_overrides" and any(v not in ("error", "warning", "info") for v in out.values()):
        raise TypeError("severity must be error, warning or info")
    return out


def _coerce_scalar(key: str, value: Any) -> Any:
    if key == "fail_on":
        if value not in FAIL_ON:
            raise TypeError("fail_on must be one of %s" % ", ".join(FAIL_ON))
        return value
    if key in ("deep", "rule_updates"):
        if not isinstance(value, bool):
            raise TypeError("expected true or false")
        return value
    if key == "timeout":
        value = float(value)
        if not 0.5 <= value <= 600:
            raise TypeError("timeout must be between 0.5 and 600 seconds")
        return value
    if key == "max_files":
        value = int(value)
        if value < 1:
            raise TypeError("max_files must be positive")
        return value
    return str(value)


def _coerce(key: str, value: Any, origin: str, cfg: Config) -> Any:
    if key in _LIST_KEYS:
        return _coerce_list(value)
    if key in _DICT_KEYS:
        return _coerce_dict(key, value)
    return _coerce_scalar(key, value)


def apply_mapping(cfg: Config, data: Dict[str, Any], origin: str, merge_lists: bool = False) -> None:
    for raw_key, value in data.items():
        key = raw_key.replace("-", "_")
        if key not in _KEYS:
            cfg.warnings.append("%s: unknown key '%s' ignored (EL394)" % (origin, raw_key))
            continue
        try:
            coerced = _coerce(key, value, origin, cfg)
        except (TypeError, ValueError) as exc:
            cfg.warnings.append("%s: invalid value for '%s': %s (EL394)" % (origin, raw_key, exc))
            continue
        if key in _DICT_KEYS:
            merged = dict(getattr(cfg, key))
            merged.update(coerced)
            coerced = merged
        elif merge_lists and key in ("rules", "extra_paths"):
            coerced = list(getattr(cfg, key)) + [v for v in coerced if v not in getattr(cfg, key)]
        setattr(cfg, key, coerced)
    cfg.sources.append(origin)


def _load_toml(path: str) -> Dict[str, Any]:
    try:
        data, _ = toml.load_file(path)
        return data
    except toml.TOMLDecodeError as exc:
        raise ConfigError("%s line %d: %s" % (path, exc.lineno, exc.msg)) from None
    except OSError as exc:
        raise ConfigError("%s: %s" % (path, exc)) from None


def load_config(
    root: str,
    explicit: Optional[str] = None,
    overrides: Optional[Dict[str, Any]] = None,
    editor_settings: Optional[Dict[str, Any]] = None,
    strict: bool = True,
) -> Config:
    """Build the effective configuration for project ``root``.

    With ``strict=False`` (the editor), parse errors become warnings and
    defaults are used, instead of raising :class:`ConfigError`.
    """
    cfg = Config(base_dir=root)

    def layer(path: str, extract: Any = None, origin: str = "", manifest: bool = False) -> None:
        if not os.path.isfile(path):
            return
        try:
            data = _load_toml(path)
        except ConfigError as exc:
            if manifest:
                return  # a broken pyproject.toml is a manifest problem (EL393, FR-MAN-007), not a config error
            if strict:
                raise
            cfg.warnings.append("%s (EL394)" % exc)
            return
        if extract is not None:
            data = extract(data)
        if data:
            apply_mapping(cfg, data, origin or path)

    layer(user_config_file(), origin="user config")

    def from_pyproject(data: Dict[str, Any]) -> Dict[str, Any]:
        tool = data.get("tool", {}) if isinstance(data.get("tool"), dict) else {}
        if isinstance(tool.get("envlens"), dict):
            return tool["envlens"]  # type: ignore[no-any-return]
        return {}

    layer(os.path.join(root, "pyproject.toml"), from_pyproject, "pyproject.toml [tool.envlens]", manifest=True)
    layer(os.path.join(root, "envlens.toml"), origin="envlens.toml")
    if explicit:
        if not os.path.isfile(explicit):
            raise ConfigError("config file not found: %s" % explicit)
        layer(explicit, origin=explicit)
    if editor_settings:
        apply_mapping(cfg, editor_settings, "editor settings")
    if overrides:
        apply_mapping(cfg, {k: v for k, v in overrides.items() if v is not None}, "command line")
    return cfg
