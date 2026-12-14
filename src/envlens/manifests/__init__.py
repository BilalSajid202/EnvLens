"""Manifest and lock-file awareness (FR-MAN)."""

from __future__ import annotations

import os

from .model import LockFile, Manifest, ManifestIssue, ProjectManifests
from .readers import (
    find_manifest_files,
    read_environment_yml,
    read_lock,
    read_pep723,
    read_pipfile,
    read_pyproject,
    read_requirements,
    read_setup_cfg,
)

__all__ = [
    "LockFile",
    "Manifest",
    "ManifestIssue",
    "ProjectManifests",
    "load_project",
    "read_environment_yml",
    "read_lock",
    "read_pep723",
    "read_pipfile",
    "read_pyproject",
    "read_requirements",
    "read_setup_cfg",
]


def _group_for_requirements(path: str) -> str:
    name = os.path.basename(path).lower()
    if any(tag in name for tag in ("dev", "test", "lint", "doc", "ci")):
        return "group:" + name.rsplit(".", 1)[0]
    return "main"


def load_project(root: str) -> ProjectManifests:
    """Read every manifest and lock file at ``root``."""
    project = ProjectManifests()
    for kind, path in find_manifest_files(root):
        if kind == "pyproject":
            manifest = read_pyproject(path)
            # A pyproject used only for tool config should not count as a manifest.
            if manifest.requirements or manifest.project_name or manifest.issues:
                project.manifests.append(manifest)
            else:
                manifest.kind = "pyproject-tools"
                project.manifests.append(manifest)
        elif kind == "requirements":
            project.manifests.append(read_requirements(path, _group_for_requirements(path)))
        elif kind == "setup.cfg":
            manifest = read_setup_cfg(path)
            if manifest.requirements or manifest.issues or manifest.requires_python:
                project.manifests.append(manifest)
        elif kind == "pipfile":
            project.manifests.append(read_pipfile(path))
        elif kind == "environment.yml":
            project.manifests.append(read_environment_yml(path))
        elif kind == "uv.lock":
            project.locks.append(read_lock(path, "uv"))
        elif kind == "poetry.lock":
            project.locks.append(read_lock(path, "poetry"))
    return project
