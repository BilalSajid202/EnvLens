"""Fix planning and safe execution (FR-FIX)."""

from .executor import Executor, FixOutcome
from .planner import Planner, attach_plans
from .safety import EnvLock, LockBusy, classify_failure, processes_using, write_snapshot
from .shells import detect_shell, render, render_all

__all__ = [
    "EnvLock",
    "Executor",
    "FixOutcome",
    "LockBusy",
    "Planner",
    "attach_plans",
    "classify_failure",
    "detect_shell",
    "processes_using",
    "render",
    "render_all",
    "write_snapshot",
]
