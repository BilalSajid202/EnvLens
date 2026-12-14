"""Interpreter inspection: probe first, static mode on any failure (§3.2 #3)."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..models import Distribution, EngineError, Interpreter, Mode
from ..paths import prefix_of, real
from .cache import ProbeCache
from .probe import DEFAULT_TIMEOUT, run_probe
from .static import inspect_static, read_pyvenv_cfg

__all__ = ["InspectOptions", "inspect_interpreter", "classify_kind", "is_store_stub"]


@dataclass
class InspectOptions:
    static: bool = False
    timeout: float = DEFAULT_TIMEOUT
    use_cache: bool = True
    rulepack_version: str = ""
    cache: Optional[ProbeCache] = None
    environ: Optional[Dict[str, str]] = None
    errors: List[EngineError] = field(default_factory=list)


def is_store_stub(path: str) -> bool:
    """X-07: Windows App Execution Alias that only opens the Microsoft Store."""
    if sys.platform != "win32" and "WindowsApps" not in path:
        return False
    norm = path.replace("/", "\\").lower()
    if "\\microsoft\\windowsapps\\" not in norm:
        return False
    parent = os.path.dirname(path)
    if os.path.basename(parent).lower() != "windowsapps":
        return False  # inside a PythonSoftwareFoundation.* package folder: a real Store Python
    try:
        siblings = os.listdir(parent)
    except OSError:
        siblings = []
    has_store_python = any(s.lower().startswith("pythonsoftwarefoundation.python") for s in siblings)
    return not has_store_python


def classify_kind(python: str, prefix: str) -> "tuple[str, str]":
    """Return (kind, manager) for an interpreter from files alone."""
    norm = python.replace("\\", "/").lower()
    if is_store_stub(python):
        return "store-stub", "pip"
    if os.path.isdir(os.path.join(prefix, "conda-meta")):
        return "conda", "conda"
    cfg = read_pyvenv_cfg(prefix)
    if cfg:
        if "uv" in cfg:
            return "venv", "uv"
        if "/pypoetry/virtualenvs/" in norm or "/pypoetry/cache/virtualenvs/" in norm:
            return "venv", "poetry"
        if "/.pixi/envs/" in norm:
            return "venv", "pixi"
        if "/hatch/env/" in norm:
            return "venv", "hatch"
        return "venv", "pip"
    if "/.pixi/envs/" in norm:
        return "conda", "pixi"
    if "/.pyenv/" in norm or "/pyenv-win/" in norm:
        return "pyenv", "pip"
    if "/windowsapps/pythonsoftwarefoundation" in norm:
        return "store", "pip"
    return "system", "pip"


def _arch(facts: Dict[str, Any]) -> str:
    machine = str(facts.get("machine", "") or "")
    bits = facts.get("pointer_bits")
    if machine and bits:
        return "%s (%s-bit)" % (machine, bits)
    return machine


def _apply_facts(interp: Interpreter, facts: Dict[str, Any]) -> None:
    interp.facts = facts
    interp.version = str(facts.get("version") or interp.version or "")
    interp.implementation = str(facts.get("implementation") or interp.implementation or "")
    interp.arch = _arch(facts) or interp.arch
    interp.prefix = str(facts.get("prefix") or interp.prefix)
    interp.base_prefix = str(facts.get("base_prefix") or interp.base_prefix)
    interp.distributions = [Distribution.from_dict(d) for d in facts.get("distributions") or []]
    interp.importable = list(facts.get("importable") or [])
    _merge_user_site(interp, facts)


def _merge_user_site(interp: Interpreter, facts: Dict[str, Any]) -> None:
    """-I hides the user site from the probe; add it back as data when Python would load it."""
    from . import probe_script

    user_site = str(facts.get("user_site") or "")
    parent_env = facts.get("parent_env") or {}
    if (
        not user_site
        or not facts.get("user_site_would_be_enabled")
        or parent_env.get("PYTHONNOUSERSITE")
        or not os.path.isdir(user_site)
    ):
        return
    dists, _ = probe_script.scan_distributions([user_site])
    names = {d.normalized for d in interp.distributions}
    overlap = []
    for raw in dists:
        dist = Distribution.from_dict(raw)
        if dist.normalized in names:
            overlap.append(dist.name)
        interp.distributions.append(dist)
    interp.importable = sorted(set(interp.importable) | set(probe_script.scan_importable([user_site])))
    facts["user_site_distributions"] = [d["normalized"] for d in dists]
    facts["user_site_overlap"] = sorted(overlap)


def inspect_interpreter(python: str, ref: str, options: Optional[InspectOptions] = None, name: str = "") -> Interpreter:
    options = options or InspectOptions()
    python = os.path.abspath(python)
    prefix = prefix_of(python)
    kind, manager = classify_kind(python, prefix)
    interp = Interpreter(
        ref=ref, path=python, real_path=real(python), kind=kind, manager=manager, prefix=prefix, name=name
    )

    if kind == "store-stub":
        interp.health = "not-analysed"
        interp.mode = Mode.LIMITED.value
        interp.notes.append("Microsoft Store alias stub; not used as a target.")
        return interp

    exists = os.path.exists(python)
    if not exists:
        # X-01 / X-03: static mode if the prefix still holds packages.
        interp.health = "missing"
        if os.path.isdir(prefix) and (
            os.path.isfile(os.path.join(prefix, "pyvenv.cfg")) or os.path.isdir(os.path.join(prefix, "conda-meta"))
        ):
            _apply_facts(interp, inspect_static(python, prefix))
            interp.mode = Mode.STATIC.value
        else:
            interp.mode = Mode.LIMITED.value
        return interp

    cache = options.cache
    if options.use_cache and cache is None:
        cache = options.cache = ProbeCache()
    if options.static:
        _apply_facts(interp, inspect_static(python, prefix))
        interp.health, interp.mode = "static", Mode.STATIC.value
        return interp

    if options.use_cache and cache is not None:
        cached = cache.get(python, interp.real_path, prefix, options.rulepack_version)
        if cached is not None:
            _apply_facts(interp, cached)
            interp.health, interp.mode = "ok", Mode.FULL.value
            interp.notes.append("cached")
            return interp

    result = run_probe(python, timeout=options.timeout, environ=options.environ)
    if result.ok:
        _apply_facts(interp, result.facts)
        interp.health, interp.mode = "ok", Mode.FULL.value
        for warning in result.warnings:
            options.errors.append(EngineError(warning, "Some interpreter output was not UTF-8.", interpreter_ref=ref))
        if options.use_cache and cache is not None and not result.facts.get("errors"):
            cache.put(python, interp.real_path, prefix, options.rulepack_version, result.facts)
        return interp

    options.errors.append(EngineError(result.error_id or "EL901", result.error, result.detail[-1000:], ref))
    _apply_facts(interp, inspect_static(python, prefix))
    interp.health, interp.mode = "broken", Mode.STATIC.value
    interp.notes.append("probe failed (%s); static mode" % result.error)
    return interp
