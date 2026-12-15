"""Run-context findings (EL105, EL111, EL112, EL113, EL190) and remaining CLI commands."""

import json
import os
import sys
import unittest

from tests.helpers import TempDirTestCase, make_venv, write
from tests.test_cli_server import run_cli
from envlens.engine import EngineOptions, check
from envlens.fix.safety import EnvLock, processes_using, prune_snapshots, write_snapshot
from envlens.models import Distribution, Interpreter
from envlens.paths import (
    atomic_write,
    is_within,
    prefix_of,
    same_path,
    user_cache_dir,
    user_config_file,
    user_state_dir,
)


def ids(report):
    return {f.id for f in report.visible_findings()}


class ContextFindingTests(TempDirTestCase):
    def opts(self, **kw):
        base = dict(static=True, use_cache=False, editor=True)
        base.update(kw)
        return EngineOptions(**base)

    def test_bang_pip_and_terminal_mismatch(self):
        run = make_venv(self.tmp)
        other = make_venv(self.path("o"), name="venv")
        nb = self.notebook("n.ipynb", [["!pip install requests\n", "import os"]])
        environ = {"PATH": "", "VIRTUAL_ENV": os.path.dirname(os.path.dirname(other))}
        report = check(nb, self.opts(hints={"RC-NB": run, "RC-RUN": run}, environ=environ))
        found = ids(report)
        self.assertIn("EL105", found)
        self.assertIn("EL112", found)
        el105 = next(f for f in report.findings if f.id == "EL105")
        self.assertEqual(el105.data["replacement"], "%pip install requests")
        self.assertEqual((el105.location.cell_index, el105.location.line), (0, 1))

    def test_non_python_notebook_and_remote_kernel(self):
        make_venv(self.tmp)
        nb = self.notebook("r.ipynb", [["library(x)"]], kernel="ir", language="R")
        report = check(nb, self.opts(environ={"PATH": ""}))
        self.assertIn("EL190", ids(report))
        self.assertNotIn("EL301", ids(report))
        py_nb = self.notebook("p.ipynb", [["import os"]])
        remote = check(py_nb, self.opts(environ={"PATH": ""}, remote_kernel="https://hub.example/user/x"))
        self.assertIn("EL190", ids(remote))

    def test_debug_config_missing_and_different(self):
        run = make_venv(self.tmp)
        other = make_venv(self.path("dbg"), name="venv")
        write(
            self.path(".vscode", "launch.json"),
            json.dumps(
                {
                    "configurations": [
                        {"name": "a", "type": "debugpy", "python": other},
                        {"name": "b", "type": "debugpy", "python": self.path("nope", "python")},
                    ]
                }
            ),
        )
        report = check(self.tmp, self.opts(hints={"RC-RUN": run}, environ={"PATH": ""}))
        el111 = [f for f in report.findings if f.id == "EL111"]
        self.assertEqual(len(el111), 2)
        self.assertTrue(all(f.location and f.location.file.endswith("launch.json") for f in el111))

    @unittest.skipIf(sys.platform == "win32", "shebangs are a POSIX feature")
    def test_shebang(self):
        make_venv(self.tmp)
        write(self.path("tool.py"), "#!/no/such/python3\nimport os\n")
        report = check(self.path("tool.py"), self.opts(environ={"PATH": ""}))
        self.assertIn("EL113", ids(report))

    def test_store_stub_target(self):
        stub_dir = self.path("Microsoft", "WindowsApps")
        write(os.path.join(stub_dir, "python.exe"), "")
        report = check(self.tmp, EngineOptions(pythons=[os.path.join(stub_dir, "python.exe")], use_cache=False))
        self.assertIn("EL012", ids(report))


class MoreCliTests(TempDirTestCase):
    def test_envs_and_kernels(self):
        make_venv(self.tmp)
        code, out, _ = run_cli("envs", self.tmp, "--format", "json")
        data = json.loads(out)
        self.assertEqual(code, 0)
        self.assertTrue(any(e["project"] for e in data["environments"]))
        code, out, _ = run_cli("envs", self.tmp)
        self.assertIn("project environment", out)
        old = os.environ.get("JUPYTER_PATH")
        os.environ["JUPYTER_PATH"] = self.path("jupyter")
        write(
            self.path("jupyter", "kernels", "stale", "kernel.json"),
            json.dumps({"argv": [self.path("gone", "python")], "display_name": "Old", "language": "python"}),
        )
        try:
            code, out, _ = run_cli("kernels")
            self.assertIn("STALE", out)
            code, out, _ = run_cli("kernels", "--format", "json")
            self.assertTrue(any(not k["healthy"] for k in json.loads(out)["kernelspecs"]))
            code, _, _ = run_cli("kernels", "--prune")  # no TTY → refused
            self.assertEqual(code, 4)
            self.assertTrue(os.path.exists(self.path("jupyter", "kernels", "stale")))
            code, out, _ = run_cli("kernels", "--prune", "--yes", "--non-interactive")
            self.assertEqual(code, 0)
            self.assertFalse(os.path.exists(self.path("jupyter", "kernels", "stale")))
        finally:
            if old is None:
                os.environ.pop("JUPYTER_PATH")
            else:
                os.environ["JUPYTER_PATH"] = old

    def test_init_dry_run_and_existing(self):
        write(self.path("requirements.txt"), "rich>=13\n")
        self.notebook("a.ipynb", [["import rich"]])
        code, out, _ = run_cli("init", self.tmp, "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("rich>=13", out)
        self.assertIn("ipykernel", out)
        make_venv(self.tmp)
        code, out, _ = run_cli("init", self.tmp)
        self.assertIn("already exists", out)

    def test_report_bundle(self):
        make_venv(self.tmp)
        target = self.path("bundle.json")
        code, _, _ = run_cli("report", self.tmp, "--static", "--output", target)
        self.assertEqual(code, 4)  # needs confirmation
        self.assertFalse(os.path.exists(target))
        code, _, _ = run_cli("report", self.tmp, "--static", "--output", target, "--yes", "--non-interactive")
        self.assertEqual(code, 0)
        with open(target, encoding="utf-8") as fh:
            bundle = json.load(fh)
        self.assertEqual(bundle["schema"], "envlens.bundle/1")
        self.assertNotIn(os.path.expanduser("~"), json.dumps(bundle))

    def test_rules_show_and_validate_ok(self):
        self.assertIn('"EL201"', run_cli("rules", "show", "el201")[1])
        src = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "envlens", "data", "rulepack.json"
        )
        self.assertEqual(run_cli("rules", "validate", src)[0], 0)
        write(self.path("bad.json"), json.dumps({"rules": [{"id": "X"}]}))
        self.assertEqual(run_cli("rules", "validate", self.path("bad.json"))[0], 1)

    def test_check_fix_alias_and_quiet_verbose(self):
        exe = make_venv(self.tmp, dists={"numpy": "2.1.0", "pandas": "2.1.4"})
        code, out, _ = run_cli("check", self.tmp, "--fix", "--static", "--python", exe, "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("Dry run", out)
        _, verbose, _ = run_cli("check", self.tmp, "--static", "--python", exe, "--verbose", "--no-color")
        _, quiet, _ = run_cli("check", self.tmp, "--static", "--python", exe, "--quiet", "--no-color")
        self.assertGreater(len(verbose), len(quiet))

    def test_help_and_no_command(self):
        self.assertEqual(run_cli()[0], 2)
        self.assertEqual(run_cli("--help")[0], 0)
        self.assertEqual(run_cli("--version")[0], 0)


class SafetyAndPathsTests(TempDirTestCase):
    def test_snapshot_pruning(self):
        interp = Interpreter(ref="py1", path=sys.executable, prefix=self.tmp)
        interp.distributions = [Distribution(name="a", version="1")]
        paths = [write_snapshot(interp, self.tmp) for _ in range(3)]
        directory = os.path.dirname(paths[0])
        import envlens.fix.safety as safety

        old = safety.SNAPSHOT_MAX_COUNT
        safety.SNAPSHOT_MAX_COUNT = 1
        try:
            prune_snapshots(directory)
        finally:
            safety.SNAPSHOT_MAX_COUNT = old
        self.assertEqual(len(os.listdir(directory)), 1)

    def test_lock_context_manager_and_process_scan(self):
        with EnvLock(self.tmp, self.tmp) as lock:
            self.assertTrue(lock.held)
        self.assertFalse(lock.held)
        self.assertIsInstance(processes_using(self.path("not-running-python")), list)

    def test_paths(self):
        self.assertTrue(is_within(self.path("a", "b"), self.tmp))
        self.assertFalse(is_within(self.tmp + "x", self.tmp))
        self.assertTrue(same_path(self.tmp, self.tmp + os.sep))
        self.assertEqual(prefix_of(os.path.join(self.tmp, "bin", "python")), self.tmp)
        target = self.path("o", "f.txt")
        atomic_write(target, "x")
        with open(target, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "x")
        for func in (user_cache_dir, user_state_dir, user_config_file):
            self.assertTrue(func())


if __name__ == "__main__":
    unittest.main()


class CorpusRegressionTests(TempDirTestCase):
    """Bugs found by scripts/corpus.py."""

    def test_local_file_shadowing_an_installed_package(self):
        from tests.helpers import make_venv as mk

        exe = mk(self.tmp, dists={"numpy": "1.26.4"})
        write(self.path("numpy.py"), "")
        write(self.path("calc.py"), "import numpy\n")
        from envlens.engine import scan

        report = scan(self.tmp, EngineOptions(pythons=[exe], static=True, use_cache=False, environ={"PATH": ""}))
        el304 = [f for f in report.findings if f.id == "EL304"]
        self.assertEqual([f.data["module"] for f in el304], ["numpy"])

    def test_broken_pyproject_is_a_manifest_issue_not_a_config_error(self):
        exe = make_venv(self.tmp)
        write(self.path("pyproject.toml"), "[project\nname = 1\n")
        code, out, _ = run_cli("check", self.tmp, "--static", "--python", exe, "--format", "json")
        self.assertNotEqual(code, 2)
        found = {f["id"] for f in json.loads(out)["findings"]}
        self.assertIn("EL393", found)
        self.assertNotIn("EL394", found)

    def test_package_submodules_and_namespace_dirs_do_not_shadow(self):
        exe = make_venv(self.tmp)
        write(self.path("mypkg", "__init__.py"), "")
        write(self.path("mypkg", "types.py"), "import types\n")  # imported as mypkg.types
        write(self.path("mypkg", "json.py"), "import json\n")
        write(self.path("tests", "typing", "check_x.py"), "import typing\n")  # namespace dir
        write(self.path("tests", "test_a.py"), "import typing\n")
        from envlens.engine import scan

        report = scan(self.tmp, EngineOptions(pythons=[exe], static=True, use_cache=False, environ={"PATH": ""}))
        self.assertEqual([f for f in report.findings if f.id == "EL304"], [])
