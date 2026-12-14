"""Discovery, run contexts, kernelspecs, cache and deep mode (FR-DISC, FR-NB-003, FR-INSP-005/006)."""

import json
import os
import sys
import unittest

from tests.helpers import TempDirTestCase, make_venv, write
from envlens.discovery import (
    conda_env_dirs,
    debug_contexts,
    detect_managers,
    discover_all,
    find_project_root,
    find_venvs,
    jupyter_data_dirs,
    list_kernelspecs,
    notebook_kernel_hint,
    pyenv_versions,
    read_kernelspec,
    resolve_python_version_file,
    shebang_context,
    terminal_context,
    vscode_settings_interpreter,
)
from envlens.engine import EngineOptions, scan
from envlens.inspect import InspectOptions, inspect_interpreter
from envlens.inspect.cache import ProbeCache
from envlens.inspect.deep import test_imports as deep_imports


class WorkspaceDiscoveryTests(TempDirTestCase):
    def test_venv_layouts_and_env_file(self):
        make_venv(self.tmp, ".venv")
        make_venv(self.path("sub"), "venv")
        make_venv(self.path("a", "b"), "custom")  # depth 2: found
        make_venv(self.path("a", "b", "c"), "deep")  # depth 3: ignored
        write(self.path(".env"), "SECRET=1\n")  # a .env *file* is never an environment
        make_venv(self.path("node_modules"), ".venv")
        names = sorted(c.name for c in find_venvs(self.tmp))
        self.assertEqual(names, [".venv", "a/b/custom", "sub/venv"])
        self.assertEqual(detect_managers(self.tmp).project_env().name, ".venv")

    def test_managers(self):
        make_venv(self.tmp, ".venv")
        write(self.path("uv.lock"), "version = 1\n")
        write(self.path("pyproject.toml"), '[tool.poetry]\nname = "Demo App"\n[tool.hatch.envs]\n[tool.pixi.project]\n')
        write(self.path("Pipfile"), "[packages]\n")
        write(self.path(".pdm-python"), os.path.join(self.tmp, ".venv", "bin", "python") + "\n")
        write(self.path("environment.yml"), "name: sci\n")
        write(self.path(".python-version"), "3.12.4\n")
        ws = detect_managers(self.tmp, environ={})
        self.assertEqual(sorted(ws.managers), ["conda", "hatch", "pdm", "pipenv", "pixi", "poetry", "uv"])
        self.assertEqual(ws.python_version_file, "3.12.4")
        self.assertEqual(ws.project_env().source, ".pdm-python")

    def test_uv_project_environment_and_poetry_cache(self):
        make_venv(self.path("envs"), "custom")
        write(self.path("uv.lock"), "")
        cache = self.path("poetry-cache")
        make_venv(cache, "demo-abc123-py3.12")
        write(self.path("poetry.lock"), "")
        write(self.path("pyproject.toml"), 'name = "demo"\n')
        ws = detect_managers(
            self.tmp, environ={"UV_PROJECT_ENVIRONMENT": "envs/custom", "POETRY_VIRTUALENVS_PATH": cache}
        )
        sources = {c.source for c in ws.candidates}
        self.assertIn("UV_PROJECT_ENVIRONMENT", sources)
        self.assertIn("Poetry env", sources)
        self.assertEqual(ws.project_env().source, "UV_PROJECT_ENVIRONMENT")

    def test_project_root(self):
        write(self.path("pyproject.toml"), "")
        write(self.path("pkg", "deep", "mod.py"), "")
        self.assertEqual(find_project_root(self.path("pkg", "deep", "mod.py")), self.tmp)


class SystemDiscoveryTests(TempDirTestCase):
    def test_conda_from_environments_txt_without_conda(self):
        env = self.path("miniconda", "envs", "sci")
        os.makedirs(os.path.join(env, "conda-meta"))
        home = self.path("home")
        write(os.path.join(home, ".conda", "environments.txt"), env + "\n" + self.path("missing") + "\n")
        old = os.environ.get("USERPROFILE"), os.environ.get("HOME")
        os.environ["USERPROFILE"] = os.environ["HOME"] = home
        try:
            dirs = conda_env_dirs({"PATH": ""})
        finally:
            for key, value in zip(("USERPROFILE", "HOME"), old):
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        self.assertEqual([os.path.normcase(d) for d in dirs], [os.path.normcase(env)])

    def test_pyenv_and_python_version(self):
        root = self.path("pyenv")
        for version in ("3.12.4", "3.12.7", "3.11.9"):
            exe = os.path.join(root, "versions", version, "python.exe" if sys.platform == "win32" else "bin/python")
            write(exe, "")
        env = {"PYENV_ROOT": root}
        self.assertEqual(sorted(pyenv_versions(env)), ["3.11.9", "3.12.4", "3.12.7"])
        self.assertIn("3.12.4", resolve_python_version_file("3.12.4", env))
        self.assertIn("3.12.7", resolve_python_version_file("3.12", env))
        self.assertIsNone(resolve_python_version_file("3.9", env))

    def test_discover_all_dedupes_and_finds_active(self):
        found = discover_all({"PATH": os.path.dirname(sys.executable), "VIRTUAL_ENV": ""})
        reals = [os.path.normcase(os.path.realpath(f.python)) for f in found]
        self.assertEqual(len(reals), len(set(reals)))


class ContextTests(TempDirTestCase):
    def test_terminal_context(self):
        self.assertEqual(terminal_context({"VIRTUAL_ENV": self.tmp}).source, "VIRTUAL_ENV")
        self.assertEqual(terminal_context({"CONDA_PREFIX": self.tmp}).source, "CONDA_PREFIX")
        self.assertIsNone(terminal_context({"PATH": ""}))

    def test_launch_json_with_comments(self):
        write(
            self.path(".vscode", "launch.json"),
            """{
  // comment
  "configurations": [
    {"name": "Run", "type": "debugpy", "request": "launch", "python": "${workspaceFolder}/old/bin/python",},
    {"name": "Node", "type": "node"},
    /* block */
    {"name": "Cmd", "type": "python", "python": "${command:python.interpreterPath}"}
  ]
}""",
        )
        hints = debug_contexts(self.tmp)
        self.assertEqual(len(hints), 1)
        self.assertTrue(hints[0].python.startswith(self.tmp))
        self.assertEqual(hints[0].location.line, 4)

    def test_settings_interpreter(self):
        write(self.path(".vscode", "settings.json"), '{"python.defaultInterpreterPath": "${workspaceFolder}/.venv/x"}')
        self.assertTrue(vscode_settings_interpreter(self.tmp).python.startswith(self.tmp))

    def test_shebangs(self):
        self.assertIsNone(shebang_context("a.py", "import os\n"))
        direct = shebang_context("a.py", "#!/usr/bin/python3\n")
        self.assertEqual(direct.python, "/usr/bin/python3")
        env = shebang_context("a.py", "#!/usr/bin/env -S python3 -u\n")
        self.assertEqual(env.source, "shebang (env python3)")

    def test_notebook_kernel_hint(self):
        spec = type("Spec", (), {"name": "myenv", "python": "/x/python", "language": "python"})()
        hint, lang = notebook_kernel_hint({"kernelspec": {"name": "MyEnv", "language": "python"}}, [spec])
        self.assertEqual((hint.python, lang), ("/x/python", "python"))
        hint, lang = notebook_kernel_hint({"language_info": {"name": "R"}}, [spec])
        self.assertEqual((hint, lang), (None, "R"))


class KernelspecTests(TempDirTestCase):
    def spec(self, name, argv, display="Python 3", language="python"):
        path = self.path("jupyter", "kernels", name)
        write(
            os.path.join(path, "kernel.json"), json.dumps({"argv": argv, "display_name": display, "language": language})
        )
        return path

    def test_specs(self):
        self.spec("good", [sys.executable, "-m", "ipykernel_launcher", "-f", "{connection_file}"])
        self.spec("stale", [self.path("gone", "python"), "-m", "ipykernel_launcher"])
        self.spec("conda", ["conda", "run", "-p", self.path("env"), "python", "-m", "ipykernel"])
        self.spec("uv", ["uv", "run", "--directory", self.tmp, "python"])
        self.spec("ir", ["R", "--slave"], display="R", language="R")
        write(self.path("jupyter", "kernels", "broken", "kernel.json"), "{nope")
        specs = {s.name: s for s in list_kernelspecs(environ={"JUPYTER_PATH": self.path("jupyter")})}
        self.assertTrue(specs["good"].interpreter_exists)
        self.assertFalse(specs["stale"].interpreter_exists)
        self.assertEqual(specs["conda"].wrapper, "conda")
        self.assertTrue(specs["uv"].python.startswith(self.tmp))
        self.assertFalse(specs["ir"].is_python)
        self.assertTrue(specs["broken"].error)
        self.assertIn(self.path("jupyter"), jupyter_data_dirs(environ={"JUPYTER_PATH": self.path("jupyter")}))

    def test_scan_reports_stale_and_mismatch(self):
        self.spec("stale", [self.path("gone", "python"), "-m", "ipykernel_launcher"])
        self.spec("mismatch", [sys.executable, "-m", "ipykernel"], display="Python 2.7 (old)")
        self.spec("wrapped", ["pipenv", "run", "python"], display="Pipenv")
        old = os.environ.get("JUPYTER_PATH")
        os.environ["JUPYTER_PATH"] = self.path("jupyter")
        try:
            report = scan(self.tmp, EngineOptions(pythons=[sys.executable], use_cache=False, environ=dict(os.environ)))
        finally:
            if old is None:
                os.environ.pop("JUPYTER_PATH")
            else:
                os.environ["JUPYTER_PATH"] = old
        ids = {f.id for f in report.findings}
        self.assertTrue({"EL103", "EL104", "EL106"} <= ids, ids)
        el103 = next(f for f in report.findings if f.id == "EL103")
        plan = report.plan(el103.fix_plan_ref)
        self.assertEqual(plan.steps[0].builtin_action, "remove_kernelspec")
        self.assertIn("jupyter kernelspec remove -y stale", plan.steps[0].shell_rendered["posix"])
        self.assertEqual(read_kernelspec(self.path("jupyter", "kernels", "stale")).name, "stale")


class CacheAndDeepTests(TempDirTestCase):
    def test_cache_round_trip_and_invalidation(self):
        cache = ProbeCache(self.path("cache"))
        opts = InspectOptions(cache=cache, rulepack_version="r1")
        first = inspect_interpreter(sys.executable, "py1", opts)
        self.assertNotIn("cached", first.notes)
        second = inspect_interpreter(sys.executable, "py1", opts)
        self.assertIn("cached", second.notes)
        self.assertEqual(first.version, second.version)
        self.assertIsNone(cache.get(sys.executable, "other", "x", "r1"))
        disabled = ProbeCache(self.path("cache2"), enabled=False)
        disabled.put("a", "b", "c", "d", {})
        self.assertIsNone(disabled.get("a", "b", "c", "d"))

    def test_deep_imports(self):
        results = {r.module: r for r in deep_imports(sys.executable, ["json", "definitely_not_a_module_xyz"])}
        self.assertTrue(results["json"].ok)
        self.assertFalse(results["definitely_not_a_module_xyz"].ok)
        self.assertEqual(results["definitely_not_a_module_xyz"].error_type, "ModuleNotFoundError")

    def test_real_probe_engine_check(self):
        report = scan(self.tmp, EngineOptions(pythons=[sys.executable], use_cache=False, deep=True))
        self.assertEqual(report.mode, "full")
        self.assertEqual(report.interpreters[0].health, "ok")


if __name__ == "__main__":
    unittest.main()
