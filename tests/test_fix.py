"""Executor safety: confirmation lives in the CLI; here we test snapshot, lock, verify,
idempotency, failure classification and cancellation (FR-FIX-006..011)."""

import os
import sys
import tempfile
import threading
import unittest

from tests.helpers import TempDirTestCase, make_venv, write
from envlens.fix.executor import Executor
from envlens.fix.safety import EnvLock, LockBusy, classify_failure, undo_from_snapshot
from envlens.fix.shells import render_all
from envlens.models import Distribution, FixPlan, FixStep, Interpreter


def step(code, verify=None, description="step"):
    argv = [sys.executable, "-c", code]
    return FixStep(description=description, argv=argv, shell_rendered=render_all(argv), verify=verify or {})


class ExecutorTests(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.state = tempfile.mkdtemp(prefix="envlens-state-")
        exe = make_venv(self.tmp, dists={"numpy": "1.26.4"})
        self.interp = Interpreter(ref="py1", path=exe, prefix=os.path.dirname(os.path.dirname(exe)), health="ok")
        self.interp.distributions = [Distribution(name="numpy", version="1.26.4")]

    def plan(self, *steps):
        return FixPlan(ref="fix-001", target_interpreter_ref="py1", title="test", steps=list(steps))

    def test_success_writes_snapshot_and_undo(self):
        outcome = Executor(self.state).run(self.plan(step("print('ok')")), self.interp)
        self.assertEqual(outcome.status, "ok")
        self.assertTrue(os.path.isfile(outcome.snapshot))
        self.assertIn("numpy==1.26.4", undo_from_snapshot(outcome.snapshot))
        self.assertIn("pwsh", outcome.undo_rendered)

    def test_failure_stops_and_classifies(self):
        bad = step("import sys; print('ERROR: No space left on device'); sys.exit(1)")
        never = step("open(r'%s','w').write('ran')" % self.path("marker"))
        outcome = Executor(self.state).run(self.plan(bad, never), self.interp)
        self.assertEqual((outcome.status, outcome.finding_id), ("failed", "EL935"))
        self.assertFalse(os.path.exists(self.path("marker")))  # stop at first failure
        self.assertIn("No space left", outcome.steps[0].stderr_tail)

    def test_idempotent_when_already_satisfied(self):
        satisfied = step("raise SystemExit(1)", verify={"numpy": ">=1.20"})
        outcome = Executor(self.state).run(self.plan(satisfied), self.interp)
        self.assertEqual(outcome.status, "ok")
        self.assertEqual(outcome.steps[0].status, "skipped")
        self.assertIn("Already satisfied", outcome.message)

    def test_verification_failure_fails_step(self):
        outcome = Executor(self.state).run(self.plan(step("pass", verify={"pandas": ">=2"})), self.interp)
        self.assertEqual(outcome.status, "failed")

    def test_lock_contention(self):
        lock = EnvLock(self.interp.prefix, self.state, wait=0.5)
        lock.acquire()
        try:
            with self.assertRaises(LockBusy):
                EnvLock(self.interp.prefix, self.state, wait=0.5).acquire()
            ex = Executor(self.state)
            import envlens.fix.executor as mod

            original = mod.EnvLock
            mod.EnvLock = lambda prefix, state=None: original(prefix, state, wait=0.5)
            try:
                outcome = ex.run(self.plan(step("pass")), self.interp)
            finally:
                mod.EnvLock = original
            self.assertEqual(outcome.finding_id, "EL939")
        finally:
            lock.release()

    def test_stale_lock_is_cleared(self):
        lock_dir = os.path.join(self.state, "locks")
        lock = EnvLock(self.interp.prefix, self.state, wait=0.5)
        write(lock.path, '{"pid": 999999999, "time": 0}')
        self.assertTrue(os.path.isdir(lock_dir))
        lock.acquire()
        lock.release()

    def test_state_dir_not_writable_disables_fixes(self):
        blocked = self.path("file-not-dir")
        write(blocked, "")
        outcome = Executor(os.path.join(blocked, "sub")).run(self.plan(step("pass")), self.interp)
        self.assertEqual(outcome.finding_id, "EL940")

    def test_cancellation(self):
        flag = threading.Event()
        ex = Executor(self.state, is_cancelled=flag.is_set)
        slow = step("import time\nfor i in range(100):\n    print(i, flush=True); time.sleep(0.05)")
        threading.Timer(0.3, flag.set).start()
        outcome = ex.run(self.plan(slow, step("pass")), self.interp)
        self.assertEqual((outcome.status, outcome.finding_id), ("cancelled", "EL931"))

    def test_builtin_remove_kernelspec(self):
        spec = self.path("kernels", "old")
        write(os.path.join(spec, "kernel.json"), "{}")
        plan = FixPlan(
            ref="k",
            target_interpreter_ref=None,
            title="rm",
            steps=[
                FixStep(
                    description="rm", kind="builtin", builtin_action="remove_kernelspec", builtin_args={"path": spec}
                )
            ],
        )
        self.assertEqual(Executor(self.state).run(plan, None).status, "ok")
        self.assertFalse(os.path.exists(spec))
        again = Executor(self.state).run(plan, None)
        self.assertEqual(again.steps[0].status, "skipped")

    def test_editor_only_plan_runs_nothing(self):
        plan = FixPlan(
            ref="e",
            target_interpreter_ref="py1",
            title="select",
            steps=[FixStep(description="select", kind="editor", editor_action="selectInterpreter")],
        )
        outcome = Executor(self.state).run(plan, self.interp)
        self.assertEqual(outcome.status, "nothing-to-do")
        self.assertEqual(outcome.editor_actions[0]["action"], "selectInterpreter")


class ClassifierTests(unittest.TestCase):
    def test_classes(self):
        cases = {
            "ERROR: Could not install packages due to an OSError: [WinError 32] The process cannot access": "EL934",
            "PermissionError: [Errno 13] Permission denied: '/usr/lib'": "EL933",
            "WARNING: Retrying ... ConnectionError: Max retries exceeded": "EL936",
            "ERROR: ResolutionImpossible: for help visit": "EL937",
            "Failed building wheel for numpy": "EL938",
            "something else": "EL930",
        }
        for text, fid in cases.items():
            self.assertEqual(classify_failure(text)[0], fid, text)


if __name__ == "__main__":
    unittest.main()
