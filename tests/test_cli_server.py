"""CLI contract (exit codes, formats, aliases) and JSON-RPC server tests."""

import contextlib
import io
import json
import os
import sys
import threading
import unittest
import xml.etree.ElementTree as ET

from tests.helpers import TempDirTestCase, make_venv, write
from envlens import cli
from envlens.server import Server, encode_message, read_message


class _FakeStdin(io.StringIO):
    def __init__(self, text="", tty=False):
        super().__init__(text)
        self._tty = tty

    def isatty(self):
        return self._tty


def run_cli(*argv, stdin_text="", tty=False):
    """Run the CLI with a controlled stdin (never the real console)."""
    out, err = io.StringIO(), io.StringIO()
    saved = sys.stdin
    sys.stdin = _FakeStdin(stdin_text, tty)
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
    finally:
        sys.stdin = saved
    return code, out.getvalue(), err.getvalue()


class CliTests(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.exe = make_venv(self.tmp, dists={"numpy": "2.1.0", "pandas": "2.1.4"})
        write(self.path("app.py"), "import cv2\n")

    def test_exit_codes_and_fail_on(self):
        code, out, _ = run_cli("check", self.tmp, "--static", "--python", self.exe, "--no-cache")
        self.assertEqual(code, 1)
        self.assertIn("EL201", out)
        code, _, _ = run_cli("check", self.tmp, "--static", "--python", self.exe, "--fail-on", "never")
        self.assertEqual(code, 0)
        code, _, _ = run_cli("check", self.tmp, "--static", "--python", self.exe, "--ignore", "EL2,EL0,EL3,EL1")
        self.assertEqual(code, 0)

    def test_flags_before_command(self):
        code, out, _ = run_cli("--format", "json", "--static", "--python", self.exe, "check", self.tmp)
        self.assertEqual(json.loads(out)["schema"], "envlens.report/1")

    def test_usage_errors(self):
        self.assertEqual(run_cli("check", "--bogus")[0], 2)
        self.assertEqual(run_cli("check", self.path("missing"))[0], 2)
        self.assertEqual(run_cli("explain", "EL000")[0], 2)
        write(self.path("bad.toml"), "a = \n")
        self.assertEqual(run_cli("check", self.tmp, "--config", self.path("bad.toml"))[0], 2)

    def test_json_only_on_stdout(self):
        code, out, _ = run_cli("scan", self.tmp, "--static", "--python", self.exe, "--format", "json", "--debug")
        data = json.loads(out)
        self.assertEqual(data["schema"], "envlens.report/1")
        for key in (
            "engine_version",
            "rulepack_version",
            "run_id",
            "mode",
            "contexts",
            "interpreters",
            "findings",
            "fix_plans",
            "errors",
            "timings",
        ):
            self.assertIn(key, data)

    def test_sarif_and_junit(self):
        _, out, _ = run_cli("scan", self.tmp, "--static", "--python", self.exe, "--format", "sarif")
        sarif = json.loads(out)
        self.assertEqual(sarif["version"], "2.1.0")
        results = sarif["runs"][0]["results"]
        rule_ids = {r["id"] for r in sarif["runs"][0]["tool"]["driver"]["rules"]}
        self.assertTrue(all(r["ruleId"] in rule_ids for r in results))
        located = [r for r in results if r["ruleId"] == "EL301"][0]
        self.assertEqual(located["locations"][0]["physicalLocation"]["artifactLocation"]["uri"], "app.py")
        _, out, _ = run_cli("scan", self.tmp, "--static", "--python", self.exe, "--format", "junit")
        root = ET.fromstring(out)
        self.assertEqual(root.tag, "testsuites")

    def test_output_file_is_written(self):
        target = self.path("out", "report.md")
        run_cli("check", self.tmp, "--static", "--python", self.exe, "--format", "markdown", "--output", target)
        with open(target, encoding="utf-8") as fh:
            self.assertIn("# EnvLens report", fh.read())

    def test_demo_explain_rules_version(self):
        before = set(os.listdir(os.getcwd()))
        for scenario in ("phantom-venv", "numpy-abi", "missing-ipykernel", "shadowing", "pep668", "wrong-terminal"):
            code, out, _ = run_cli("demo", scenario, "--no-color")
            self.assertEqual(code, 0)
            self.assertIn("SIMULATED", out)
        self.assertEqual(before, set(os.listdir(os.getcwd())))  # no writes
        self.assertIn("Who runs what", run_cli("explain", "el101")[1])
        self.assertIn("EL201", run_cli("rules", "list")[1])
        self.assertEqual(run_cli("rules", "validate", self.path("missing.json"))[0], 1)
        self.assertIn("engine", run_cli("version")[1])

    def test_fix_refuses_without_tty_or_flags(self):
        code, out, err = run_cli("fix", self.tmp, "--static", "--python", self.exe)
        self.assertEqual(code, 4, out + err)
        self.assertIn("nothing has changed yet", out.lower())
        code, out, err = run_cli("fix", self.tmp, "--static", "--python", self.exe, "--yes")
        self.assertEqual(code, 4, out[-800:] + err)
        self.assertIn("--non-interactive", err)

    def test_interactive_default_is_no(self):
        code, out, _ = run_cli("fix", self.tmp, "--static", "--python", self.exe, stdin_text="\n", tty=True)
        self.assertEqual(code, 4)
        self.assertIn("[y/N]", out)
        code, _, _ = run_cli("fix", self.tmp, "--static", "--python", self.exe, stdin_text="nope\n", tty=True)
        self.assertEqual(code, 4)

    def test_yes_non_interactive_runs_and_reports_failure_with_undo(self):
        # The fake venv's python.exe is not runnable, so the step fails: exit 5 + undo printed.
        code, out, _ = run_cli(
            "fix", self.tmp, "--static", "--python", self.exe, "--id", "EL201", "--yes", "--non-interactive"
        )
        self.assertEqual(code, 5)
        self.assertIn("Undo:", out)

    def test_fix_dry_run(self):
        code, out, _ = run_cli("fix", self.tmp, "--static", "--python", self.exe, "--dry-run", "--id", "EL201")
        self.assertEqual(code, 0)
        self.assertIn("pandas>=2.2.2", out)
        self.assertIn("Dry run", out)

    def test_no_color_env(self):
        os.environ["NO_COLOR"] = "1"
        try:
            _, out, _ = run_cli("demo", "pep668")
        finally:
            del os.environ["NO_COLOR"]
        self.assertNotIn("\033[", out)


class _Pipe:
    """A blocking in-memory byte pipe."""

    def __init__(self):
        self.buf = bytearray()
        self.cond = threading.Condition()
        self.closed = False

    def write(self, data):
        with self.cond:
            self.buf.extend(data)
            self.cond.notify_all()

    def flush(self):
        pass

    def close(self):
        with self.cond:
            self.closed = True
            self.cond.notify_all()

    def _wait(self, pred):
        with self.cond:
            while not pred() and not self.closed:
                self.cond.wait(timeout=30)

    def readline(self):
        self._wait(lambda: b"\n" in self.buf)
        with self.cond:
            idx = self.buf.find(b"\n")
            if idx < 0:
                out, self.buf[:] = bytes(self.buf), b""
                return out
            out = bytes(self.buf[: idx + 1])
            del self.buf[: idx + 1]
            return out

    def read(self, n):
        self._wait(lambda: len(self.buf) >= n)
        with self.cond:
            out = bytes(self.buf[:n])
            del self.buf[:n]
            return out


class ServerTests(TempDirTestCase):
    def setUp(self):
        super().setUp()
        self.inp, self.out = _Pipe(), _Pipe()
        self.server = Server(self.inp, self.out)
        self.thread = threading.Thread(target=self.server.serve, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.inp.write(encode_message({"jsonrpc": "2.0", "method": "exit"}))
        self.thread.join(timeout=10)
        super().tearDown()

    def call(self, method, params, msg_id):
        self.inp.write(encode_message({"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params}))
        while True:
            msg = read_message(self.out)
            if msg.get("id") == msg_id:
                return msg

    def test_session(self):
        init = self.call("initialize", {"protocolVersion": "1.0"}, 1)["result"]
        self.assertTrue(init["compatible"])
        exe = make_venv(self.tmp, dists={"numpy": "2.1.0", "pandas": "2.1.4"})
        report = self.call(
            "check",
            {"path": self.tmp, "pythons": [exe], "static": True, "cache": False, "contexts": {"RC-RUN": exe}},
            2,
        )["result"]
        self.assertEqual(report["schema"], "envlens.report/1")
        el201 = next(f for f in report["findings"] if f["id"] == "EL201")
        plan = self.call("planFix", {"run_id": report["run_id"], "plan_ref": el201["fix_plan_ref"]}, 3)["result"]
        self.assertEqual(plan["plan"]["ref"], el201["fix_plan_ref"])
        refused = self.call("applyFix", {"run_id": report["run_id"], "plan_ref": el201["fix_plan_ref"]}, 4)["result"]
        self.assertEqual(refused["finding_id"], "EL932")
        self.assertIn("text", self.call("explain", {"id": "EL304"}, 5)["result"])
        err = self.call("nope", {}, 6)
        self.assertEqual(err["error"]["code"], -32601)
        bad = self.call("planFix", {"run_id": "missing", "plan_ref": "x"}, 7)
        self.assertEqual(bad["error"]["code"], -32602)


if __name__ == "__main__":
    unittest.main()
