import unittest

from tests.helpers import TempDirTestCase, write
from envlens.analysis import (
    CONDITIONAL,
    LAZY,
    OPTIONAL,
    TYPE_ONLY,
    UNCONDITIONAL,
    extract_imports,
    first_party,
    load_notebook,
    walk_project,
)

SOURCE = """
import os, numpy.linalg as la
from pandas import DataFrame
from . import sibling
from .pkg import thing
try:
    import ujson
except ImportError:
    ujson = None
if TYPE_CHECKING:
    import mypy_extensions
if sys.platform == "win32":
    import winreg
def f():
    import scipy
x = importlib.import_module("plugin_mod")
y = importlib.import_module(name)
import requests  # envlens: ignore[EL301]
"""


class ImportTests(unittest.TestCase):
    def test_extraction_and_guards(self):
        result = extract_imports(SOURCE)
        by = {i.top: i for i in result.imports}
        self.assertNotIn("sibling", by)  # relative imports ignored
        self.assertEqual(by["os"].guard, UNCONDITIONAL)
        self.assertEqual(by["numpy"].module, "numpy.linalg")
        self.assertEqual(by["pandas"].line, 3)
        self.assertEqual(by["ujson"].guard, OPTIONAL)
        self.assertEqual(by["mypy_extensions"].guard, TYPE_ONLY)
        self.assertEqual(by["winreg"].guard, CONDITIONAL)
        self.assertEqual(by["scipy"].guard, LAZY)
        self.assertEqual([d.module for d in result.dynamic], ["plugin_mod"])

    def test_suppressions(self):
        result = extract_imports(SOURCE)
        line = next(i.line for i in result.imports if i.top == "requests")
        self.assertTrue(result.suppressed("EL301", line))
        self.assertFalse(result.suppressed("EL302", line))
        whole = extract_imports("# envlens: ignore-file[EL302]\nimport x\n")
        self.assertTrue(whole.suppressed("EL302", 2))
        self.assertFalse(whole.suppressed("EL301", 2))

    def test_syntax_error_is_reported(self):
        result = extract_imports("def broken(:\n")
        self.assertIsNotNone(result.syntax_error)
        self.assertEqual(result.syntax_error_line, 1)


class NotebookTests(TempDirTestCase):
    def test_cells_magics_and_pip(self):
        path = self.notebook(
            "a.ipynb",
            [
                ["%matplotlib inline\n", "import sklearn\n", "!pip install scikit-learn"],
                ["%%bash\n", "import notpython\n"],
                ["%pip install x\n", "from PIL import Image"],
            ],
        )
        nb = load_notebook(path)
        self.assertIsNone(nb.error)
        self.assertEqual([c.cell_index for c in nb.cells], [0, 2])
        first = nb.cells[0].imports.imports[0]
        self.assertEqual((first.top, first.line), ("sklearn", 2))
        self.assertEqual([(p.cell_index, p.kind) for p in nb.pip_lines], [(0, "!"), (2, "%")])

    def test_non_python_and_damaged(self):
        r = load_notebook(self.notebook("r.ipynb", [["library(x)"]], kernel="ir", language="R"))
        self.assertEqual(r.language, "r")
        self.assertEqual(r.cells, [])
        bad = write(self.path("bad.ipynb"), "{not json")
        self.assertIn("invalid", load_notebook(bad).error)


class ProjectTests(TempDirTestCase):
    def test_walk_respects_gitignore_excludes_and_limit(self):
        write(self.path(".gitignore"), "build_out/\n*.gen.py\n")
        for name in ["a.py", "b.py", "c.gen.py", "build_out/x.py", "node_modules/y.py", "pkg/z.py", "skip/s.py"]:
            write(self.path(name), "")
        write(self.path(".venv", "pyvenv.cfg"), "")
        write(self.path(".venv", "Lib", "v.py"), "")
        files = walk_project(self.tmp, ["skip/*"], max_files=2)
        self.assertTrue(files.truncated)
        self.assertEqual(files.total_found, 3)
        self.assertEqual([p.replace("\\", "/").rsplit("/", 1)[-1] for p in files.py_files], ["a.py", "b.py"])

    def test_first_party_src_layout(self):
        write(self.path("src", "mypkg", "__init__.py"), "")
        write(self.path("tool.py"), "")
        names = first_party(self.tmp, []).all_names()
        self.assertIn("mypkg", names)
        self.assertIn("tool", names)


if __name__ == "__main__":
    unittest.main()
