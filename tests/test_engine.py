"""End-to-end engine scenarios on fixture workspaces (static mode, no real interpreters needed)."""

import datetime
import json
import os
import sys
import unittest

from tests.helpers import TempDirTestCase, add_dist, make_venv, site_packages, write
from envlens.config import load_config
from envlens.engine import EngineOptions, check, scan


def ids(report, include_suppressed=False):
    return sorted({f.id for f in report.visible_findings(include_suppressed)})


class EngineTests(TempDirTestCase):
    def opts(self, **kw):
        base = dict(static=True, use_cache=False, environ={"PATH": ""})
        base.update(kw)
        return EngineOptions(**base)

    def test_phantom_venv_and_missing_ipykernel(self):
        project = make_venv(self.tmp, dists={"pandas": "2.2.3"})
        other = make_venv(self.path("elsewhere"), name="venv", dists={"numpy": "2.1.0"})
        nb = self.notebook("analysis.ipynb", [["import pandas as pd\n"]])
        report = check(nb, self.opts(hints={"RC-NB": other}, editor=True))
        found = ids(report)
        self.assertIn("EL101", found)
        self.assertIn("EL102", found)
        self.assertIn("EL301", found)  # pandas is not in the kernel's env
        el301 = next(f for f in report.findings if f.id == "EL301")
        self.assertEqual((el301.location.cell_index, el301.location.line), (0, 1))
        el102 = next(f for f in report.findings if f.id == "EL102")
        plan = report.plan(el102.fix_plan_ref)
        self.assertEqual(plan.steps[0].argv[:4], [project, "-m", "pip", "install"])

    def test_selected_interpreter_differs(self):
        make_venv(self.tmp)
        other = make_venv(self.path("x"), name="venv")
        write(self.path("app.py"), "import os\n")
        report = check(self.path("app.py"), self.opts(hints={"RC-RUN": other}, editor=True))
        self.assertIn("EL110", ids(report))

    def test_imports_manifests_and_shadowing(self):
        exe = make_venv(self.tmp, dists={"requests": "2.31.0", "pandas": "1.5.3"})
        site = site_packages(os.path.dirname(os.path.dirname(exe)))
        add_dist(site, "scikit-learn", "1.5.0", top_level="sklearn")
        write(
            self.path("pyproject.toml"),
            '[project]\nname="demo"\nrequires-python=">=3.13"\ndependencies=["pandas>=2.2", "rich", "requests"]\n',
        )
        write(
            self.path("app.py"),
            "import requests\nimport sklearn\nimport cv2\nimport foo_bar\nimport tomllib\n"
            "import numpy\nfrom mypkg import util\ntry:\n    import ujson\nexcept ImportError:\n    pass\n",
        )
        write(self.path("src", "mypkg", "__init__.py"), "")
        write(self.path("src", "mypkg", "util.py"), "")
        write(self.path("numpy.py"), "")
        write(self.path("random.py"), "")
        report = scan(self.tmp, self.opts(pythons=[exe]))
        found = ids(report)
        for expected in ("EL301", "EL302", "EL304", "EL305", "EL320", "EL321"):
            self.assertIn(expected, found)
        missing = {f.data.get("module"): f for f in report.findings if f.id == "EL301"}
        self.assertIn("cv2", missing)
        self.assertNotIn("mypkg", missing)
        self.assertNotIn("ujson", missing)  # optional import never errors
        self.assertEqual(missing["cv2"].data["distribution"], "opencv-python")
        self.assertIsNone(missing["foo_bar"].data["distribution"])  # never guess
        self.assertIsNone(missing["foo_bar"].fix_plan_ref)
        self.assertNotIn("EL303", found)  # tomllib exists in 3.12
        shadow = {f.data.get("module") for f in report.findings if f.id == "EL304"}
        self.assertEqual(shadow, {"random"})  # numpy is not installed here
        undeclared = {f.data.get("package") for f in report.findings if f.id == "EL302"}
        self.assertEqual(undeclared, {"scikit-learn"})

    def test_el303_old_python(self):
        exe = make_venv(self.tmp, version="3.10.4")
        write(self.path("app.py"), "import tomllib\n")
        report = check(self.path("app.py"), self.opts(pythons=[exe]))
        el303 = [f for f in report.findings if f.id == "EL303"]
        self.assertEqual(len(el303), 1)
        self.assertEqual(report.plan(el303[0].fix_plan_ref).steps[0].argv[-1], "tomli")

    def test_rulepack_numpy_abi(self):
        exe = make_venv(self.tmp, dists={"numpy": "2.1.0", "pandas": "2.1.4"})
        report = check(self.tmp, self.opts(pythons=[exe]))
        el201 = next(f for f in report.findings if f.id == "EL201")
        self.assertEqual(el201.source, "rulepack")
        plans = [report.plan(el201.fix_plan_ref)] + [report.plan(r) for r in el201.alternative_plan_refs]
        self.assertEqual([p.steps[0].argv[-1] for p in plans], ["pandas>=2.2.2", "numpy<2"])

    def test_broken_venv_base_and_moved(self):
        exe = make_venv(self.tmp, home=self.path("gone"))
        write(os.path.join(os.path.dirname(exe), "activate"), 'VIRTUAL_ENV="/old/place/.venv"\nexport VIRTUAL_ENV\n')
        report = check(self.tmp, self.opts(pythons=[exe]))
        self.assertIn("EL010", ids(report))
        self.assertIn("EL014", ids(report))

    def test_duplicates_and_broken_requirements(self):
        exe = make_venv(self.tmp)
        site = site_packages(os.path.dirname(os.path.dirname(exe)))
        add_dist(site, "numpy", "1.26.4")
        add_dist(site, "numpy", "2.1.0", module=False)
        add_dist(site, "pandas", "2.2.3", requires=["numpy>=1.22", "pytz", 'tzdata; extra == "x"'])
        report = check(self.tmp, self.opts(pythons=[exe]))
        self.assertIn("EL060", ids(report))
        el250 = [f.title for f in report.findings if f.id == "EL250"]
        self.assertTrue(any("pytz" in t for t in el250))
        self.assertFalse(any("tzdata" in t for t in el250))

    def test_no_bare_pip_in_any_plan(self):
        exe = make_venv(self.tmp, dists={"numpy": "2.1.0", "pandas": "2.1.4"})
        write(self.path("requirements.txt"), "rich\n")
        write(self.path("a.py"), "import cv2\n")
        report = scan(self.tmp, self.opts(pythons=[exe]))
        self.assertTrue(report.fix_plans)
        for plan in report.fix_plans:
            for step in plan.steps:
                if step.argv and "pip" in step.argv:
                    self.assertTrue(os.path.isabs(step.argv[0]), step.argv)
                for rendered in step.shell_rendered.values():
                    self.assertFalse(rendered.startswith("pip "), rendered)

    def test_determinism(self):
        exe = make_venv(self.tmp, dists={"numpy": "2.1.0", "pandas": "2.1.4"})
        write(self.path("a.py"), "import cv2\nimport sklearn\n")

        def doc():
            d = scan(self.tmp, self.opts(pythons=[exe])).to_dict()
            d.pop("run_id")
            d.pop("timings")
            return json.dumps(d, sort_keys=True)

        self.assertEqual(doc(), doc())

    def test_suppression_and_config(self):
        exe = make_venv(self.tmp)
        write(self.path("a.py"), "import cv2  # envlens: ignore[EL301]\nimport skimage\n")
        write(self.path("pyproject.toml"), '[tool.envlens]\nseverity_overrides = {EL301 = "warning"}\nbogus = 1\n')
        config = load_config(self.tmp)
        report = check(self.path("a.py"), self.opts(pythons=[exe]), config)
        el301 = [f for f in report.findings if f.id == "EL301"]
        self.assertEqual(sorted((f.suppressed, f.severity) for f in el301), [(False, "warning"), (True, "warning")])
        self.assertIn("EL394", ids(report))

    def test_syntax_error_does_not_stop_scan(self):
        exe = make_venv(self.tmp)
        write(self.path("bad.py"), "def x(:\n")
        write(self.path("good.py"), "import cv2\n")
        report = scan(self.tmp, self.opts(pythons=[exe]))
        self.assertIn("EL390", ids(report))
        self.assertIn("EL301", ids(report))

    def test_file_limit_partial_results(self):
        exe = make_venv(self.tmp)
        for i in range(5):
            write(self.path("m%d.py" % i), "import os\n")
        config = load_config(self.tmp, overrides={"max_files": 3})
        report = scan(self.tmp, self.opts(pythons=[exe]), config)
        self.assertIn("EL391", ids(report))
        self.assertEqual(report.analysis["files_analysed"], 3)

    def test_eol_warning(self):
        from envlens.models import Interpreter
        from envlens.rules.checks_env import _version_checks

        interp = Interpreter(ref="py1", path="p", version="3.9.18")

        class Ctx:
            def contexts_for(self, ref):
                return []

        found = _version_checks(interp, Ctx(), datetime.date(2026, 12, 14))
        self.assertEqual(found[0].severity, "warning")
        old = Interpreter(ref="py1", path="p", version="2.7.18")
        self.assertEqual(_version_checks(old, Ctx(), datetime.date(2026, 12, 14))[0].severity, "error")


class PlannerTests(TempDirTestCase):
    def test_pep668_creates_venv_never_breaks_system(self):
        from envlens.fix.planner import Planner
        from envlens.models import Finding, Interpreter, Report

        interp = Interpreter(ref="py1", path=sys.executable, version="3.12.1", kind="system", health="ok")
        interp.facts = {"externally_managed": True}
        report = Report("1", "r", "x", "full", root=self.tmp, interpreters=[interp])
        finding = Finding(
            id="EL301",
            severity="error",
            title="t",
            interpreter_ref="py1",
            data={"fix": [{"action": "install", "target": "py1", "packages": ["requests"]}]},
        )
        plans = Planner(report, self.tmp, environ={"PATH": ""}).plans_for(finding)
        argv = [a for p in plans for s in p.steps for a in s.argv]
        self.assertIn("venv", argv)
        self.assertNotIn("--break-system-packages", argv)
        self.assertNotIn("sudo", argv)

    def test_injection_in_package_names_is_refused(self):
        from envlens.fix.planner import Planner
        from envlens.models import Finding, Interpreter, Report

        interp = Interpreter(ref="py1", path=sys.executable, version="3.12.1", kind="venv", health="ok")
        report = Report("1", "r", "x", "full", root=self.tmp, interpreters=[interp])
        for bad in ["x; rm -rf /", "x && calc", "$(whoami)", "x @ https://evil", "-e git+x"]:
            finding = Finding(
                id="EL301",
                severity="error",
                title="t",
                interpreter_ref="py1",
                data={"fix": [{"action": "install", "target": "py1", "packages": [bad]}]},
            )
            self.assertEqual(Planner(report, self.tmp, environ={"PATH": ""}).plans_for(finding), [], bad)


if __name__ == "__main__":
    unittest.main()
