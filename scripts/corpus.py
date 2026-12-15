"""Validation corpus and false-positive tracking (SRS §10.1, NFR-REL-003).

Two corpora:

* ``synthetic`` — 50 student-style projects generated on the fly with *known* ground truth:
  clean projects (which must produce no error/warning findings) and projects with planted
  problems (which must produce exactly the planted finding IDs). False positives are measured
  exactly.
* ``public`` — real public projects listed in ``corpus/public_projects.txt``. Each is downloaded
  (tarball, no git needed), optionally installed into a fresh venv (``--install``), and scanned.
  There is no automatic ground truth, so every error/warning finding is fingerprinted and compared
  with ``corpus/triage.json`` (human verdicts: "tp" or "fp"). The FP rate is computed over triaged
  findings; untriaged ones are listed for review and fail the run with ``--strict``.

Usage:
    python scripts/corpus.py synthetic [--json out.json]
    python scripts/corpus.py public [--limit N] [--install] [--jobs 4] [--json out.json] [--strict]

Targets: error FP rate ≤ 2 %, warning FP rate ≤ 10 % (NFR-REL-003).
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from envlens.engine import EngineOptions, scan  # noqa: E402
from envlens.models import Report  # noqa: E402

CORPUS_DIR = os.path.join(ROOT, "corpus")
ERROR_TARGET, WARNING_TARGET = 0.02, 0.10
#: Findings that depend only on the project's own files (valid without installing anything).
ENV_INDEPENDENT = {"EL304", "EL390", "EL391", "EL392", "EL393", "EL395"}


# --------------------------------------------------------------------------------------------
# Synthetic, student-style corpus
# --------------------------------------------------------------------------------------------


def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def _venv(root: str, dists: Dict[str, Tuple[str, str]]) -> str:
    """Fake venv: name -> (version, top-level module). Inspected in static mode."""
    prefix = os.path.join(root, ".venv")
    _write(
        os.path.join(prefix, "pyvenv.cfg"),
        "home = %s\nversion = %d.%d.%d\n" % ((os.path.dirname(sys.executable),) + tuple(sys.version_info[:3])),
    )
    exe = os.path.join(prefix, "Scripts", "python.exe") if os.name == "nt" else os.path.join(prefix, "bin", "python")
    _write(exe, "")
    site = (
        os.path.join(prefix, "Lib", "site-packages")
        if os.name == "nt"
        else os.path.join(prefix, "lib", "python%d.%d" % sys.version_info[:2], "site-packages")
    )
    for name, (version, top) in dists.items():
        info = os.path.join(site, "%s-%s.dist-info" % (name.replace("-", "_"), version))
        _write(os.path.join(info, "METADATA"), "Name: %s\nVersion: %s\n\n" % (name, version))
        _write(os.path.join(info, "top_level.txt"), top + "\n")
        _write(os.path.join(site, top, "__init__.py"), "")
    _write(os.path.join(site, "pip-24.2.dist-info", "METADATA"), "Name: pip\nVersion: 24.2\n\n")
    for rel in ("pip/__init__.py", "pip/_internal/__init__.py", "pip/_internal/cli/main.py"):
        _write(os.path.join(site, rel), "")
    return exe


BASE_DISTS = {
    "numpy": ("1.26.4", "numpy"),
    "pandas": ("2.2.3", "pandas"),
    "requests": ("2.32.3", "requests"),
    "matplotlib": ("3.9.2", "matplotlib"),
    "scikit-learn": ("1.5.2", "sklearn"),
    "Pillow": ("10.4.0", "PIL"),
    "PyYAML": ("6.0.2", "yaml"),
    "ipykernel": ("6.29.5", "ipykernel"),
    "pytest": ("8.3.3", "pytest"),
    "beautifulsoup4": ("4.12.3", "bs4"),
    "python-dotenv": ("1.0.1", "dotenv"),
    "flask": ("3.0.3", "flask"),
    "typing-extensions": ("4.12.2", "typing_extensions"),
}

#: Groups of files that belong together (a group never imports a file from another group).
CLEAN_GROUPS = [
    {
        "main.py": "import os\nimport sys\nimport json\nfrom pathlib import Path\n"
        "print(Path(os.getcwd()), sys.argv, json)\n"
    },
    {
        "analysis.py": "import numpy as np\nimport pandas as pd\nimport matplotlib.pyplot as plt\n"
        "from sklearn.linear_model import LinearRegression\n"
    },
    {"scraper.py": "import requests\nfrom bs4 import BeautifulSoup\nfrom dotenv import load_dotenv\n"},
    {"img.py": "from PIL import Image\nimport yaml\n"},
    {
        "opt.py": "try:\n    import ujson as json\nexcept ImportError:\n    import json\n"
        "try:\n    import orjson\nexcept ModuleNotFoundError:\n    orjson = None\n"
    },
    {
        "types_only.py": "from __future__ import annotations\nfrom typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n    import mypy_extensions\n"
    },
    {"plat.py": "import sys\nif sys.platform == 'win32':\n    import winreg\nelse:\n    import fcntl\n"},
    {"plugins.py": "import importlib\nname = 'plugins_' + 'x'\nmod = importlib.import_module(name)\n"},
    {
        "pkg/__init__.py": "from .core import run\nfrom . import helpers\n",
        "pkg/core.py": "from .helpers import util\nfrom pkg.helpers import util as u2\n"
        "def run():\n    return util, u2\n",
        "pkg/helpers.py": "def util():\n    return 1\n",
        "tests/test_core.py": "import pytest\nfrom pkg.core import run\ndef test_run():\n    assert run()\n",
    },
    {
        "utils.py": "def helper():\n    return 42\n",
        "app.py": "from utils import helper\nimport config\nprint(helper(), config)\n",
        "config.py": "DEBUG = True\n",
    },
    {"lazy.py": "def plot():\n    import matplotlib\n    return matplotlib\n"},
    {"web.py": "from flask import Flask\nfrom typing_extensions import Literal\napp = Flask(__name__)\n"},
    {"src/mylib/__init__.py": "VALUE = 1\n", "use_lib.py": "import mylib\nprint(mylib.VALUE)\n"},
    {"dunder_main.py": "if __name__ == '__main__':\n    import argparse\n    argparse.ArgumentParser()\n"},
    {"future.py": "from __future__ import annotations\nimport dataclasses\nimport typing\n"},
    {"scripts/run.py": "import sys\nsys.path.insert(0, '.')\nimport json\n"},
]


@dataclass
class Case:
    name: str
    files: Dict[str, str]
    dists: Dict[str, Tuple[str, str]]
    expected: Set[str] = field(default_factory=set)  # planted finding IDs (error/warning)
    notebook: Optional[List[str]] = None


def synthetic_cases() -> List[Case]:
    cases: List[Case] = []
    clean_dists = dict(BASE_DISTS)
    # 30 clean projects: each takes a rotating subset of clean snippets.
    for i in range(30):
        files: Dict[str, str] = {}
        for j in range(i, i + 5):
            files.update(CLEAN_GROUPS[j % len(CLEAN_GROUPS)])
        if i % 3 == 0:
            files["requirements.txt"] = (
                "numpy>=1.24\npandas>=2\nrequests\nmatplotlib\nscikit-learn\nPillow\nPyYAML\n"
                "beautifulsoup4\npython-dotenv\nflask\ntyping-extensions\npytest\n"
            )
        if i % 5 == 0:
            files["pyproject.toml"] = (
                '[project]\nname = "clean%02d"\nrequires-python = ">=3.8"\n'
                'dependencies = ["numpy", "pandas", "requests"]\n' % i
            )
            files.pop("requirements.txt", None)
            files = {
                k: v
                for k, v in files.items()
                if not any(
                    m in v
                    for m in (
                        "bs4",
                        "dotenv",
                        "PIL",
                        "yaml",
                        "flask",
                        "sklearn",
                        "matplotlib",
                        "pytest",
                        "typing_extensions",
                    )
                )
            }
            files.update(CLEAN_GROUPS[0])
        nb = ["import numpy as np\n", "%matplotlib inline\n", "!ls\n", "import pandas as pd"] if i % 4 == 1 else None
        cases.append(Case("clean-%02d" % i, files, clean_dists, set(), nb))
    # 20 projects with planted problems and exact expectations.
    planted = [
        ("missing-pkg", {"main.py": "import seaborn\n"}, {"EL301"}),
        ("missing-cv2", {"vision.py": "import cv2\n"}, {"EL301"}),
        ("shadow-random", {"random.py": "x = 1\n", "game.py": "import random\nrandom.randint(1, 2)\n"}, {"EL304"}),
        ("shadow-email", {"email/__init__.py": "", "send.py": "import email\n"}, {"EL304"}),
        ("shadow-numpy", {"numpy.py": "", "calc.py": "import numpy\n"}, {"EL304"}),
        ("syntax-error", {"broken.py": "def f(:\n    pass\n", "ok.py": "import os\n"}, set()),  # EL390 is info
        (
            "removed-stdlib",
            {"old.py": "import imp\n"} if sys.version_info >= (3, 12) else {"old.py": "import tomllib\n"},
            {"EL303"},
        ),
        ("undeclared", {"requirements.txt": "numpy\n", "a.py": "import numpy\nimport requests\n"}, {"EL302"}),
        ("declared-missing", {"requirements.txt": "numpy\nseaborn>=0.13\n", "a.py": "import numpy\n"}, {"EL305"}),
        (
            "version-mismatch",
            {"requirements.txt": "pandas>=2.3\nnumpy\n", "a.py": "import pandas\nimport numpy\n"},
            {"EL320"},
        ),
        (
            "requires-python",
            {
                "pyproject.toml": '[project]\nname = "x"\nrequires-python = ">=3.99"\ndependencies = []\n',
                "a.py": "import os\n",
            },
            {"EL321"},
        ),
        ("lazy-missing", {"a.py": "def f():\n    import seaborn\n    return seaborn\n"}, {"EL301"}),
        (
            "pyproject-undeclared",
            {
                "pyproject.toml": '[project]\nname = "x"\ndependencies = ["requests"]\n',
                "a.py": "import requests\nimport yaml\n",
            },
            {"EL302"},
        ),
        ("multi", {"random.py": "", "a.py": "import random\nimport seaborn\n"}, {"EL301", "EL304"}),
        ("bad-toml", {"pyproject.toml": "[project\nname=1\n", "a.py": "import os\n"}, {"EL393"}),
        (
            "req-cycle",
            {"requirements.txt": "-r more.txt\nnumpy\n", "more.txt": "-r requirements.txt\n", "a.py": "import numpy\n"},
            {"EL392"},
        ),
        ("notebook-missing", {}, {"EL301"}),
        ("pep723-missing", {"tool.py": '# /// script\n# dependencies = ["rich"]\n# ///\nimport rich\n'}, {"EL301"}),
        ("from-import-missing", {"a.py": "from scipy.stats import norm\n"}, {"EL301"}),
        ("shadow-installed", {"requests.py": "", "a.py": "import requests\n"}, {"EL304"}),
    ]
    for name, files, expected in planted:
        nb = ["import plotly.express as px\n"] if name == "notebook-missing" else None
        cases.append(Case("planted-" + name, files, clean_dists, set(expected), nb))
    return cases


def run_synthetic() -> Dict[str, object]:
    tmp = tempfile.mkdtemp(prefix="envlens-corpus-")
    totals = {"error": [0, 0], "warning": [0, 0]}  # [false positives, total reported]
    missed: List[str] = []
    fps: List[str] = []
    try:
        for case in synthetic_cases():
            root = os.path.join(tmp, case.name)
            for rel, text in case.files.items():
                _write(os.path.join(root, rel), text)
            if case.notebook is not None:
                _write(
                    os.path.join(root, "analysis.ipynb"),
                    json.dumps(
                        {
                            "cells": [{"cell_type": "code", "metadata": {}, "source": case.notebook, "outputs": []}],
                            "metadata": {"kernelspec": {"name": "python3", "language": "python"}},
                            "nbformat": 4,
                            "nbformat_minor": 5,
                        }
                    ),
                )
            exe = _venv(root, case.dists)
            report = scan(root, EngineOptions(pythons=[exe], static=True, use_cache=False, environ={"PATH": ""}))
            reported: Set[str] = set()
            for f in report.visible_findings():
                if f.severity not in totals or f.id in ("EL051", "EL020"):
                    continue  # environment-level notes about the fake venv itself
                totals[f.severity][1] += 1
                reported.add(f.id)
                if f.id not in case.expected:
                    totals[f.severity][0] += 1
                    fps.append(
                        "%s: %s %s %s"
                        % (case.name, f.id, f.title, os.path.relpath(f.location.file, root) if f.location else "")
                    )
            for fid in sorted(case.expected - reported):
                missed.append("%s: expected %s" % (case.name, fid))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    rate = {k: (v[0] / v[1] if v[1] else 0.0) for k, v in totals.items()}
    return {
        "projects": len(synthetic_cases()),
        "false_positives": fps,
        "missed": missed,
        "error_fp_rate": rate["error"],
        "warning_fp_rate": rate["warning"],
        "counts": {k: {"false_positive": v[0], "reported": v[1]} for k, v in totals.items()},
        "ok": rate["error"] <= ERROR_TARGET and rate["warning"] <= WARNING_TARGET and not missed,
    }


# --------------------------------------------------------------------------------------------
# Public corpus
# --------------------------------------------------------------------------------------------


def load_projects(limit: Optional[int]) -> List[str]:
    with open(os.path.join(CORPUS_DIR, "public_projects.txt"), encoding="utf-8") as fh:
        items = [line.split("#")[0].strip() for line in fh]
    items = [i for i in items if i]
    return items[:limit] if limit else items


def fingerprint(project: str, root: str, f: object) -> str:
    loc = getattr(f, "location")
    where = os.path.relpath(loc.file, root).replace("\\", "/") if loc else ""
    key = "%s|%s|%s|%s" % (project, getattr(f, "id"), where, getattr(f, "data").get("module", ""))
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def fetch(project: str, dest: str, timeout: float = 120) -> str:
    repo, _, ref = project.partition("@")
    url = "https://codeload.github.com/%s/tar.gz/%s" % (repo, ref or "HEAD")
    cache_dir = os.environ.get("ENVLENS_CORPUS_CACHE") or os.path.join(tempfile.gettempdir(), "envlens-corpus-cache")
    os.makedirs(cache_dir, exist_ok=True)
    cached = os.path.join(cache_dir, project.replace("/", "__").replace("@", "_") + ".tar.gz")
    if os.path.exists(cached):
        with open(cached, "rb") as fh:
            data = fh.read()
    else:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 - fixed https host
            data = resp.read(200 * 1024 * 1024)
        with open(cached + ".part", "wb") as fh:
            fh.write(data)
        os.replace(cached + ".part", cached)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        members = [m for m in tar.getmembers() if m.isfile() and ".." not in m.name and not m.name.startswith("/")]
        tar.extractall(dest, members=members)  # noqa: S202 - members filtered above
    top = [d for d in os.listdir(dest) if os.path.isdir(os.path.join(dest, d))]
    return os.path.join(dest, top[0])


def make_env(root: str, install: bool) -> Tuple[str, str]:
    venv = os.path.join(root, ".envlens-corpus-venv")
    subprocess.run([sys.executable, "-m", "venv", venv], check=True, capture_output=True)  # noqa: S603
    python = os.path.join(venv, "Scripts", "python.exe") if os.name == "nt" else os.path.join(venv, "bin", "python")
    status = "empty-env"
    if install:
        proc = subprocess.run(  # noqa: S603 - argv array, our own venv python
            [python, "-m", "pip", "install", "-q", root],
            capture_output=True,
            timeout=900,
            check=False,
        )
        status = "installed" if proc.returncode == 0 else "install-failed"
    return python, status


def run_one(project: str, install: bool) -> Dict[str, object]:
    tmp = tempfile.mkdtemp(prefix="envlens-public-")
    try:
        try:
            root = fetch(project, tmp)
        except Exception as exc:  # noqa: BLE001 - network/archive problems are data
            return {"project": project, "status": "unavailable", "error": str(exc)[:200], "findings": []}
        python, status = make_env(root, install)
        report: Report = scan(root, EngineOptions(pythons=[python], use_cache=False))
        counted = []
        for f in report.visible_findings():
            if f.severity not in ("error", "warning"):
                continue
            if status != "installed" and f.id not in ENV_INDEPENDENT:
                continue  # import findings are only meaningful against an installed project
            counted.append(
                {
                    "fingerprint": fingerprint(project, root, f),
                    "id": f.id,
                    "severity": f.severity,
                    "title": f.title,
                    "where": os.path.relpath(f.location.file, root).replace("\\", "/") if f.location else "",
                }
            )
        return {
            "project": project,
            "status": status,
            "files": report.analysis.get("files_analysed"),
            "findings": counted,
        }
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_public(limit: Optional[int], install: bool, jobs: int) -> Dict[str, object]:
    projects = load_projects(limit)
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        results = list(pool.map(lambda p: run_one(p, install), projects))
    triage_path = os.path.join(CORPUS_DIR, "triage.json")
    triage: Dict[str, str] = {}
    if os.path.exists(triage_path):
        with open(triage_path, encoding="utf-8") as fh:
            triage = json.load(fh).get("verdicts", {})
    stats = {"error": [0, 0], "warning": [0, 0]}  # [fp, triaged]
    untriaged = []
    for result in results:
        for f in result["findings"]:  # type: ignore[union-attr]
            verdict = triage.get(f["fingerprint"])
            if verdict is None:
                untriaged.append(dict(f, project=result["project"]))
                continue
            stats[f["severity"]][1] += 1
            stats[f["severity"]][0] += verdict == "fp"
    rate = {k: (v[0] / v[1] if v[1] else 0.0) for k, v in stats.items()}
    analysed = [r for r in results if r["status"] != "unavailable"]
    return {
        "projects": len(projects),
        "analysed": len(analysed),
        "unavailable": [r["project"] for r in results if r["status"] == "unavailable"],
        "install_failed": [r["project"] for r in results if r["status"] == "install-failed"],
        "error_fp_rate": rate["error"],
        "warning_fp_rate": rate["warning"],
        "triaged": {k: v[1] for k, v in stats.items()},
        "untriaged": untriaged,
        "results": results,
        "ok": rate["error"] <= ERROR_TARGET and rate["warning"] <= WARNING_TARGET,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("synthetic")
    s.add_argument("--json")
    p = sub.add_parser("public")
    p.add_argument("--limit", type=int)
    p.add_argument("--install", action="store_true", help="pip install each project (slow, needs network)")
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--json")
    p.add_argument("--strict", action="store_true", help="fail if any finding is untriaged")
    args = ap.parse_args()
    if args.cmd == "synthetic":
        out = run_synthetic()
        print("synthetic corpus: %d projects" % out["projects"])
        print("  error FP rate   %.1f%% (target <= 2%%)" % (100 * float(out["error_fp_rate"])))  # type: ignore[arg-type]
        print("  warning FP rate %.1f%% (target <= 10%%)" % (100 * float(out["warning_fp_rate"])))  # type: ignore[arg-type]
        print("  counts", out["counts"])
        for line in out["false_positives"] + out["missed"]:  # type: ignore[operator]
            print("  -", line)
    else:
        out = run_public(args.limit, args.install, args.jobs)
        print(
            "public corpus: %d listed, %d analysed, %d unavailable, %d install failures"
            % (out["projects"], out["analysed"], len(out["unavailable"]), len(out["install_failed"]))
        )  # type: ignore[arg-type]
        print("  triaged findings", out["triaged"], "untriaged", len(out["untriaged"]))  # type: ignore[arg-type]
        print(
            "  error FP rate %.1f%%, warning FP rate %.1f%%"
            % (100 * float(out["error_fp_rate"]), 100 * float(out["warning_fp_rate"]))
        )  # type: ignore[arg-type]
        for f in out["untriaged"][:50]:  # type: ignore[index]
            print("  untriaged %s %s %s %s %s" % (f["fingerprint"], f["project"], f["id"], f["where"], f["title"]))
        if args.strict and out["untriaged"]:
            out["ok"] = False
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(out, fh, indent=2)
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
