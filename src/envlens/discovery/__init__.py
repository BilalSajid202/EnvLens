"""Environment discovery and run-context resolution (FR-DISC, §3.3)."""

from .contexts import (
    ContextHint,
    debug_contexts,
    notebook_kernel_hint,
    shebang_context,
    terminal_context,
    vscode_settings_interpreter,
)
from .kernels import KernelSpec, jupyter_data_dirs, list_kernelspecs, read_kernelspec
from .system import (
    FoundInterpreter,
    conda_env_dirs,
    discover_all,
    pyenv_versions,
    resolve_python_version_file,
    windows_long_paths_enabled,
)
from .workspace import EnvCandidate, WorkspaceEnvs, detect_managers, find_project_root, find_venvs

__all__ = [
    "ContextHint",
    "EnvCandidate",
    "FoundInterpreter",
    "KernelSpec",
    "WorkspaceEnvs",
    "conda_env_dirs",
    "debug_contexts",
    "detect_managers",
    "discover_all",
    "find_project_root",
    "find_venvs",
    "jupyter_data_dirs",
    "list_kernelspecs",
    "notebook_kernel_hint",
    "pyenv_versions",
    "read_kernelspec",
    "resolve_python_version_file",
    "shebang_context",
    "terminal_context",
    "vscode_settings_interpreter",
    "windows_long_paths_enabled",
]
