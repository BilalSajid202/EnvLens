"""Everything a check can look at, gathered once per run."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..analysis import FileImports, FirstParty, Notebook
from ..config import Config
from ..discovery import KernelSpec, WorkspaceEnvs
from ..inspect.deep import DeepResult
from ..manifests import ProjectManifests
from ..models import Context, Interpreter
from .rulepack import RulePack


@dataclass
class SourceFile:
    path: str
    imports: FileImports
    notebook: Optional[Notebook] = None
    cell_index: Optional[int] = None
    target_ref: Optional[str] = None  # interpreter that runs this file
    contexts: List[str] = field(default_factory=list)


@dataclass
class CheckContext:
    root: str
    config: Config
    rulepack: RulePack
    environ: Dict[str, str]
    interpreters: Dict[str, Interpreter] = field(default_factory=dict)
    contexts: List[Context] = field(default_factory=list)
    project_ref: Optional[str] = None
    primary_ref: Optional[str] = None
    workspace: Optional[WorkspaceEnvs] = None
    manifests: ProjectManifests = field(default_factory=ProjectManifests)
    kernelspecs: List[KernelSpec] = field(default_factory=list)
    sources: List[SourceFile] = field(default_factory=list)
    notebooks: List[Notebook] = field(default_factory=list)
    first_party: Optional[FirstParty] = None
    deep: Dict[str, List[DeepResult]] = field(default_factory=dict)
    scan: bool = False
    has_notebooks: bool = False
    editor: bool = False
    extras: Dict[str, Any] = field(default_factory=dict)

    def interp(self, ref: Optional[str]) -> Optional[Interpreter]:
        return self.interpreters.get(ref) if ref else None

    def context(self, cid: str) -> Optional[Context]:
        for ctx in self.contexts:
            if ctx.id == cid:
                return ctx
        return None

    def contexts_for(self, ref: Optional[str]) -> List[str]:
        return sorted({c.id for c in self.contexts if c.interpreter_ref == ref})

    @property
    def project(self) -> Optional[Interpreter]:
        return self.interp(self.project_ref)

    @property
    def primary(self) -> Optional[Interpreter]:
        return self.interp(self.primary_ref)
