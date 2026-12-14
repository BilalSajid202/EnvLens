"""Fix executor (FR-FIX-004..012, X-24..X-29, X-45, §5.4).

Order of operations for every plan:

1. Preconditions: state dir writable (snapshot is mandatory), plan has runnable
   steps, target exists.
2. Lock the environment (EL939 if busy).
3. Warn about processes using the interpreter (EL904) — caller confirms.
4. Snapshot the environment and compute the undo command.
5. For each step: skip if already satisfied (idempotent), run as an argument
   array (never a shell), verify, stop at the first failure and classify it.
6. Return a structured :class:`FixOutcome`; the caller re-runs the check.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from ..inspect.static import inspect_static
from ..models import Distribution, FixPlan, FixStep, Interpreter
from ..versioning import SpecifierSet, canonicalize_name
from .safety import (
    EnvLock,
    LockBusy,
    classify_failure,
    state_writable,
    tail,
    undo_from_snapshot,
    write_snapshot,
)
from .shells import render_all

ProgressFn = Callable[[str, Dict[str, object]], None]


@dataclass
class StepOutcome:
    description: str
    status: str  # ok | skipped | failed | cancelled | editor
    returncode: Optional[int] = None
    stderr_tail: str = ""
    duration_ms: float = 0.0


@dataclass
class FixOutcome:
    status: str  # ok | failed | aborted | cancelled | nothing-to-do
    finding_id: Optional[str] = None  # EL93x on failure
    message: str = ""
    steps: List[StepOutcome] = field(default_factory=list)
    snapshot: Optional[str] = None
    undo_argv: List[str] = field(default_factory=list)
    undo_rendered: Dict[str, str] = field(default_factory=dict)
    editor_actions: List[Dict[str, object]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, object]:
        return {
            "status": self.status,
            "finding_id": self.finding_id,
            "message": self.message,
            "steps": [s.__dict__ for s in self.steps],
            "snapshot": self.snapshot,
            "undo_argv": self.undo_argv,
            "undo_rendered": self.undo_rendered,
            "editor_actions": self.editor_actions,
        }


class Cancelled(Exception):
    pass


def verify_step(step: FixStep, interp: Optional[Interpreter]) -> bool:
    """True if everything in ``step.verify`` already holds (re-read from disk)."""
    if not step.verify:
        return False
    for name, spec in step.verify.items():
        if name == "__env__":
            if not os.path.exists(spec):
                return False
            continue
        if interp is None:
            return False
        facts = inspect_static(interp.path, interp.prefix)
        index = {canonicalize_name(d["name"]): d["version"] for d in facts.get("distributions", [])}
        version = index.get(canonicalize_name(name))
        if version is None:
            return False
        if spec not in ("present", "") and not SpecifierSet(spec).contains(version):
            return False
    return True


class Executor:
    def __init__(
        self,
        state_dir: Optional[str] = None,
        progress: Optional[ProgressFn] = None,
        is_cancelled: Optional[Callable[[], bool]] = None,
        step_timeout: float = 1800.0,
    ) -> None:
        self.state_dir = state_dir
        self.progress = progress or (lambda event, data: None)
        self.is_cancelled = is_cancelled or (lambda: False)
        self.step_timeout = step_timeout
        self.current: Optional["subprocess.Popen[bytes]"] = None

    def run(
        self, plan: FixPlan, interp: Optional[Interpreter], interpreters: Optional[Dict[str, Interpreter]] = None
    ) -> FixOutcome:
        if not plan.runnable:
            return FixOutcome(
                "nothing-to-do",
                message="This fix is an editor action; nothing to run.",
                editor_actions=self._editor_actions(plan),
            )
        if not state_writable(self.state_dir):
            return FixOutcome("aborted", "EL940", "Can't save a backup, so fixes are disabled.")
        if (
            interp is not None
            and interp.health == "missing"
            and not any(s.builtin_action == "export_requirements" for s in plan.steps)
        ):
            return FixOutcome("aborted", "EL932", "The target interpreter does not exist.")
        lock = EnvLock(interp.prefix if interp else "__global__", self.state_dir)
        try:
            lock.acquire()
        except LockBusy as exc:
            return FixOutcome("aborted", "EL939", str(exc))
        try:
            return self._run_locked(plan, interp, interpreters or {})
        finally:
            lock.release()

    def _editor_actions(self, plan: FixPlan) -> List[Dict[str, object]]:
        return [
            {"action": s.editor_action, "args": s.builtin_args, "description": s.description}
            for s in plan.steps
            if s.kind == "editor"
        ]

    def _run_locked(
        self, plan: FixPlan, interp: Optional[Interpreter], interpreters: Dict[str, Interpreter]
    ) -> FixOutcome:
        outcome = FixOutcome("ok", editor_actions=self._editor_actions(plan))
        if interp is not None and interp.distributions:
            try:
                outcome.snapshot = write_snapshot(interp, self.state_dir)
            except OSError as exc:
                return FixOutcome("aborted", "EL940", "Snapshot failed: %s" % exc)
            outcome.undo_argv = undo_from_snapshot(outcome.snapshot)
            outcome.undo_rendered = render_all(outcome.undo_argv)
            self.progress("snapshot", {"path": outcome.snapshot})
        total = len(plan.steps)
        for number, step in enumerate(plan.steps, start=1):
            if self.is_cancelled():
                outcome.status, outcome.finding_id = "cancelled", "EL931"
                outcome.message = "Stopped before step %d of %d." % (number, total)
                return outcome
            self.progress("step", {"index": number, "total": total, "description": step.description})
            if step.kind == "editor":
                outcome.steps.append(StepOutcome(step.description, "editor"))
                continue
            if step.kind == "builtin":
                result = self._builtin(step, interpreters)
            elif verify_step(step, interp):
                result = StepOutcome(step.description, "skipped", stderr_tail="already satisfied")
            else:
                try:
                    result = self._command(step)
                except Cancelled:
                    outcome.steps.append(StepOutcome(step.description, "cancelled"))
                    outcome.status, outcome.finding_id = "cancelled", "EL931"
                    outcome.message = "Stopped during step %d of %d." % (number, total)
                    return outcome
                if result.status == "ok" and step.verify and not verify_step(step, interp):
                    result.status = "failed"
                    result.stderr_tail = (result.stderr_tail + "\nVerification failed: %s" % step.verify).strip()
            outcome.steps.append(result)
            self.progress("step-done", {"index": number, "status": result.status})
            if result.status == "failed":
                fid, label = classify_failure(result.stderr_tail)
                outcome.status, outcome.finding_id = "failed", fid
                outcome.message = "Step %d of %d failed (%s)." % (number, total, label)
                return outcome
        if all(s.status in ("skipped", "editor") for s in outcome.steps):
            outcome.message = "Already satisfied; nothing changed."
        return outcome

    def _command(self, step: FixStep) -> StepOutcome:
        start = time.perf_counter()
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if sys.platform == "win32" else 0
        try:
            proc = subprocess.Popen(  # noqa: S603 - argv array, no shell (FR-FIX-004)
                step.argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=step.cwd or None, creationflags=flags
            )
        except OSError as exc:
            return StepOutcome(step.description, "failed", None, str(exc))
        self.current = proc
        lines: List[str] = []
        try:
            assert proc.stdout is not None
            for raw in iter(proc.stdout.readline, b""):
                line = raw.decode("utf-8", "replace").rstrip()
                lines.append(line)
                lines[:] = lines[-400:]
                self.progress("output", {"line": line})
                if self.is_cancelled():
                    self._terminate(proc)
                    raise Cancelled()
            proc.wait(timeout=self.step_timeout)
        except KeyboardInterrupt:
            self._terminate(proc)
            raise
        except subprocess.TimeoutExpired:
            self._terminate(proc)
            return StepOutcome(step.description, "failed", None, "timed out", (time.perf_counter() - start) * 1000)
        finally:
            self.current = None
            if proc.stdout is not None:
                proc.stdout.close()
        status = "ok" if proc.returncode == 0 else "failed"
        return StepOutcome(
            step.description, status, proc.returncode, tail("\n".join(lines)), (time.perf_counter() - start) * 1000
        )

    @staticmethod
    def _terminate(proc: "subprocess.Popen[bytes]") -> None:
        """X-28: give the step 5 s to stop gracefully, then kill it."""
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.kill()
            except OSError:
                pass

    def _builtin(self, step: FixStep, interpreters: Dict[str, Interpreter]) -> StepOutcome:
        args = step.builtin_args
        try:
            if step.builtin_action == "remove_kernelspec":
                path = args["path"]
                if not os.path.isfile(os.path.join(path, "kernel.json")):
                    return StepOutcome(step.description, "skipped", stderr_tail="already removed")
                shutil.rmtree(path)
                return StepOutcome(step.description, "ok")
            if step.builtin_action == "export_requirements":
                interp = interpreters.get(args["interpreter"])
                dists: List[Distribution] = interp.distributions if interp else []
                lines = sorted(
                    "%s==%s" % (d.name, d.version)
                    for d in dists
                    if not d.editable and d.normalized not in ("pip", "setuptools", "wheel")
                )
                with open(args["path"], "w", encoding="utf-8") as fh:
                    fh.write("# Saved by EnvLens before recreating the environment\n" + "\n".join(lines) + "\n")
                return StepOutcome(step.description, "ok")
        except (OSError, KeyError) as exc:
            return StepOutcome(step.description, "failed", None, str(exc))
        return StepOutcome(step.description, "failed", None, "unknown builtin action")
