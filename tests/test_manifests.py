import unittest

from tests.helpers import TempDirTestCase, write
from envlens.manifests import load_project, read_pep723, read_requirements
from envlens.manifests.toml import TOMLDecodeError, loads


class TomlTests(unittest.TestCase):
    DOC = '''
# comment
title = "x"   # trailing
[project]
name = 'demo'
dependencies = [
  "requests>=2",  # inline
  "pandas",
]
nums = [1, 2.5, -3, 0x1F, 1e3, true, false]
inline = { a = 1, "b c" = "d" }
date = 2024-01-02T03:04:05Z
multi = """
line1 \\
  line2"""
literal = 'C:\\path'
[[tool.items]]
k = 1
[[tool.items]]
k = 2
[a.b.c]
d.e = "f"
'''

    def test_vendored_matches_stdlib(self):
        vendored = loads(self.DOC, force_vendored=True)
        self.assertEqual(vendored["project"]["dependencies"], ["requests>=2", "pandas"])
        self.assertEqual(vendored["project"]["nums"], [1, 2.5, -3, 31, 1000.0, True, False])
        self.assertEqual(vendored["project"]["inline"], {"a": 1, "b c": "d"})
        self.assertEqual(vendored["project"]["multi"], "line1 line2")
        self.assertEqual([i["k"] for i in vendored["tool"]["items"]], [1, 2])
        self.assertEqual(vendored["a"]["b"]["c"]["d"]["e"], "f")
        try:
            import tomllib  # noqa: F401
        except ImportError:  # pragma: no cover
            return
        stdlib = loads(self.DOC)
        self.assertEqual(stdlib["project"]["dependencies"], vendored["project"]["dependencies"])
        self.assertEqual(stdlib["a"], vendored["a"])

    def test_errors_have_positions(self):
        for impl in (True, False):
            with self.assertRaises(TOMLDecodeError) as ctx:
                loads("a = 1\nb = \n", force_vendored=impl)
            self.assertEqual(ctx.exception.lineno, 2)


class ManifestTests(TempDirTestCase):
    def test_requirements_includes_and_cycles(self):
        write(self.path("requirements.txt"), "-r base.txt\nrequests>=2 ; python_version >= '3'\n-e .\n--weird\n")
        write(self.path("base.txt"), "numpy==1.26.*  # pinned\n-r requirements.txt\nfoo @ https://x/y.zip\n")
        m = read_requirements(self.path("requirements.txt"))
        names = sorted(r.name for r in m.requirements)
        self.assertEqual(names, ["foo", "numpy", "requests"])
        ids = {i.finding_id for i in m.issues}
        self.assertIn("EL392", ids)
        self.assertIn("EL393", ids)  # unknown option

    def test_pyproject_pep621_poetry_groups(self):
        write(
            self.path("pyproject.toml"),
            """
[project]
name = "demo"
requires-python = ">=3.10"
dependencies = ["requests>=2"]
[project.optional-dependencies]
plot = ["matplotlib"]
[dependency-groups]
dev = ["pytest", {include-group = "x"}]
[tool.poetry.dependencies]
python = "^3.10"
pandas = "^2.2"
rich = {version = "^13", optional = true}
[tool.poetry.group.test.dependencies]
hypothesis = "*"
""",
        )
        project = load_project(self.tmp)
        reqs = {r.name: r for r in project.all_requirements()}
        self.assertEqual(project.requires_python(), ">=3.10")
        self.assertEqual(reqs["requests"].group, "main")
        self.assertEqual(reqs["matplotlib"].group, "extra:plot")
        self.assertEqual(reqs["pytest"].group, "group:dev")
        self.assertEqual(str(reqs["pandas"].specifier), ">=2.2,<3")
        self.assertEqual(reqs["rich"].group, "extra:poetry")
        self.assertEqual(reqs["hypothesis"].group, "group:test")

    def test_malformed_toml_is_an_issue_not_a_crash(self):
        write(self.path("pyproject.toml"), "[project\nname = 1\n")
        project = load_project(self.tmp)
        self.assertEqual([i.finding_id for i in project.issues], ["EL393"])
        self.assertEqual(project.issues[0].location.line, 1)

    def test_environment_yml_pipfile_setup_cfg(self):
        write(
            self.path("environment.yml"),
            "name: sci\nchannels: [conda-forge]\ndependencies:\n  - python=3.11\n"
            "  - numpy>=1.26\n  - scipy 1.11.*\n  - pip\n  - pip:\n    - requests==2.31\n",
        )
        write(
            self.path("Pipfile"),
            '[packages]\nflask = "*"\n[dev-packages]\npytest = ">=7"\n[requires]\npython_version = "3.11"\n',
        )
        write(self.path("setup.cfg"), "[metadata]\nname = demo\n[options]\ninstall_requires =\n    click>=8\n")
        names = {r.name for r in load_project(self.tmp).all_requirements()}
        self.assertTrue({"numpy", "scipy", "requests", "flask", "pytest", "click"} <= names)

    def test_pep723(self):
        src = '# /// script\n# requires-python = ">=3.11"\n# dependencies = ["rich>=13"]\n# ///\nimport rich\n'
        m = read_pep723(self.path("s.py"), src)
        self.assertEqual(m.requires_python, ">=3.11")
        self.assertEqual([r.name for r in m.requirements], ["rich"])

    def test_locks(self):
        write(
            self.path("uv.lock"),
            'version = 1\n[[package]]\nname = "demo"\nversion = "0.1"\nsource = { editable = "." }\n'
            '[[package]]\nname = "Requests"\nversion = "2.32.3"\n',
        )
        project = load_project(self.tmp)
        self.assertEqual(project.locks[0].packages, {"requests": "2.32.3"})


if __name__ == "__main__":
    unittest.main()
