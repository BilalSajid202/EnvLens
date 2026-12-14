"""Finding catalogue (Appendix A) and helpers to build findings from it."""

from __future__ import annotations

import functools
import json
import pkgutil
from typing import Any, Dict, List, Optional

from .models import Confidence, Finding, Location


@functools.lru_cache(maxsize=None)
def load_data(name: str) -> Any:
    """Load a bundled JSON data file from ``envlens/data``."""
    raw = pkgutil.get_data("envlens", "data/" + name)
    if raw is None:  # pragma: no cover - packaging error
        raise FileNotFoundError(name)
    return json.loads(raw.decode("utf-8"))


def catalog() -> Dict[str, Dict[str, str]]:
    return load_data("catalog.json")["findings"]  # type: ignore[no-any-return]


def entry(finding_id: str) -> Dict[str, str]:
    data = catalog().get(finding_id)
    if data is None:
        if finding_id.startswith("EL2"):
            return {"title": "Known-bad package combination.", "severity": "warning"}
        raise KeyError(finding_id)
    return data


def known_ids() -> List[str]:
    return sorted(catalog())


def make(
    finding_id: str,
    *,
    title: Optional[str] = None,
    severity: Optional[str] = None,
    explain: Optional[str] = None,
    sign: Optional[str] = None,
    confidence: str = Confidence.CERTAIN.value,
    evidence: Optional[List[str]] = None,
    location: Optional[Location] = None,
    contexts: Optional[List[str]] = None,
    interpreter_ref: Optional[str] = None,
    data: Optional[Dict[str, Any]] = None,
) -> Finding:
    """Build a :class:`Finding` using catalogue defaults for any field not given."""
    base = entry(finding_id)
    return Finding(
        id=finding_id,
        severity=severity or base.get("severity", "warning"),
        title=title or base.get("title", finding_id),
        explain=explain if explain is not None else base.get("explain", ""),
        sign=sign if sign is not None else base.get("sign", ""),
        confidence=confidence,
        evidence=list(evidence or []),
        location=location,
        contexts=list(contexts or []),
        interpreter_ref=interpreter_ref,
        data=dict(data or {}),
    )
