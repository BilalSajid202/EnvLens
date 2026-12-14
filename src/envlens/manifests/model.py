"""Manifest model shared by all manifest readers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from ..models import Location
from ..versioning import Requirement


@dataclass
class ManifestIssue:
    finding_id: str  # EL392 / EL393 / EL394
    message: str
    location: Optional[Location] = None


@dataclass
class Manifest:
    """Dependencies declared by one file."""

    path: str
    kind: str  # pyproject | poetry | requirements | environment.yml | pipfile | setup.cfg | pep723
    requirements: List[Requirement] = field(default_factory=list)
    requires_python: str = ""
    project_name: str = ""
    conda_env_name: str = ""
    conda_packages: List[str] = field(default_factory=list)
    issues: List[ManifestIssue] = field(default_factory=list)
    tool_config: Dict[str, object] = field(default_factory=dict)
    managers: List[str] = field(default_factory=list)
    script: Optional[str] = None  # PEP 723: applies to this script only

    def runtime_requirements(self) -> List[Requirement]:
        return [r for r in self.requirements if r.group == "main"]


@dataclass
class LockFile:
    path: str
    kind: str  # uv | poetry
    packages: Dict[str, str] = field(default_factory=dict)  # canonical name -> version
    issues: List[ManifestIssue] = field(default_factory=list)


@dataclass
class ProjectManifests:
    manifests: List[Manifest] = field(default_factory=list)
    locks: List[LockFile] = field(default_factory=list)

    @property
    def issues(self) -> List[ManifestIssue]:
        out: List[ManifestIssue] = []
        for m in self.manifests:
            out.extend(m.issues)
        for lock in self.locks:
            out.extend(lock.issues)
        return out

    def project_manifests(self) -> List[Manifest]:
        return [m for m in self.manifests if m.script is None]

    def all_requirements(self, script: Optional[str] = None) -> List[Requirement]:
        """Declared requirements; PEP 723 headers replace project deps for their script."""
        if script is not None:
            for m in self.manifests:
                if m.script == script:
                    return list(m.requirements)
        out: List[Requirement] = []
        for m in self.project_manifests():
            out.extend(m.requirements)
        return out

    def requires_python(self) -> str:
        for m in self.project_manifests():
            if m.requires_python:
                return m.requires_python
        return ""

    def declared_names(self, script: Optional[str] = None) -> Set[str]:
        names = {r.key for r in self.all_requirements(script)}
        for m in self.project_manifests():
            names.update(m.conda_packages)
        return names

    @property
    def has_any(self) -> bool:
        return bool(self.project_manifests())
