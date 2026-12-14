"""Simulated demo reports (FR-EDU-001). Pure in-memory: no filesystem writes, no subprocesses."""

from __future__ import annotations

import sys
from typing import Callable, Dict, List

from . import catalog
from ._version import __version__
from .catalog import load_data
from .fix.planner import Planner
from .models import Context, Distribution, Interpreter, Location, Report

SCENARIOS = ("phantom-venv", "numpy-abi", "missing-ipykernel", "shadowing", "pep668", "wrong-terminal")

_WIN = sys.platform == "win32"
_ROOT = r"C:\work\my-analysis" if _WIN else "/home/student/my-analysis"


def _venv_python(root: str = _ROOT) -> str:
    return root + (r"\.venv\Scripts\python.exe" if _WIN else "/.venv/bin/python")


_GLOBAL = r"C:\Users\<user>\AppData\Local\Programs\Python\Python312\python.exe" if _WIN else "/usr/bin/python3"


def _interp(ref: str, path: str, kind: str, dists: Dict[str, str], name: str = "", **facts: object) -> Interpreter:
    prefix = path.rsplit("\\" if _WIN else "/", 2)[0]
    interp = Interpreter(
        ref=ref,
        path=path,
        real_path=path,
        version="3.12.7",
        implementation="cpython",
        arch="x86_64 (64-bit)",
        kind=kind,
        manager="pip",
        health="ok",
        prefix=prefix,
        name=name,
    )
    interp.distributions = [Distribution(name=n, version=v) for n, v in sorted(dists.items())]
    interp.facts = dict(facts)
    interp.facts.setdefault("pip_status", "ok")
    return interp


def _report(name: str) -> Report:
    return Report(
        engine_version=__version__,
        rulepack_version=str(load_data("rulepack.json")["version"]),
        run_id="demo-%s" % name,
        mode="full",
        root=_ROOT,
        project_name="my-analysis",
        simulated=True,
    )


def _phantom() -> Report:
    r = _report("phantom-venv")
    venv = _interp("py1", _venv_python(), "venv", {"pandas": "2.2.3", "ipykernel": "6.29.5", "numpy": "2.1.3"}, ".venv")
    glob = _interp("py2", _GLOBAL, "system", {"pip": "24.2"})
    r.interpreters = [venv, glob]
    r.contexts = [Context("RC-PROJECT", "py1", ".venv folder"), Context("RC-NB", "py2", "kernelspec 'python3'")]
    r.findings = [
        catalog.make(
            "EL101",
            contexts=["RC-NB", "RC-PROJECT"],
            interpreter_ref="py2",
            evidence=["Notebook kernel : %s" % _GLOBAL, "Project env     : .venv (Python 3.12.7)"],
            data={
                "fix": [
                    {"action": "select_kernel", "target": "py1"},
                    {"action": "install", "target": "py1", "packages": ["ipykernel"]},
                ]
            },
        ),
        catalog.make(
            "EL301",
            title="'pandas' can't be found in the Python that will run this.",
            location=Location(
                file=_ROOT + ("\\analysis.ipynb" if _WIN else "/analysis.ipynb"),
                cell_index=0,
                line=1,
                column=0,
                end_column=19,
            ),
            interpreter_ref="py2",
            contexts=["RC-NB"],
            sign="ModuleNotFoundError: No module named 'pandas'",
            evidence=["'pandas' is installed in .venv, not in the kernel's Python"],
        ),
    ]
    return r


def _numpy_abi() -> Report:
    r = _report("numpy-abi")
    venv = _interp("py1", _venv_python(), "venv", {"pandas": "2.1.4", "numpy": "2.1.3"}, ".venv")
    r.interpreters = [venv]
    r.contexts = [Context("RC-PROJECT", "py1", ".venv folder"), Context("RC-RUN", "py1", "editor")]
    rule = next(x for x in load_data("rulepack.json")["rules"] if x["id"] == "EL201")
    r.findings = [
        catalog.make(
            "EL201",
            title=rule["title"],
            severity="error",
            explain=rule["explain"],
            sign=rule["sign"],
            interpreter_ref="py1",
            contexts=["RC-RUN"],
            evidence=["numpy 2.1.3 installed (rule: >=2)", "pandas 2.1.4 installed (rule: <2.2.2)"],
            data={"fix": [dict(f, target="py1") for f in rule["fix"]]},
        )
    ]
    return r


def _missing_ipykernel() -> Report:
    r = _report("missing-ipykernel")
    venv = _interp("py1", _venv_python(), "venv", {"pandas": "2.2.3"}, ".venv")
    r.interpreters = [venv]
    r.contexts = [Context("RC-PROJECT", "py1", ".venv folder")]
    r.findings = [
        catalog.make(
            "EL102",
            interpreter_ref="py1",
            contexts=["RC-NB", "RC-PROJECT"],
            evidence=["%s has no ipykernel" % venv.path],
            data={"fix": [{"action": "install", "target": "py1", "packages": ["ipykernel"]}]},
        )
    ]
    return r


def _shadowing() -> Report:
    r = _report("shadowing")
    venv = _interp("py1", _venv_python(), "venv", {"numpy": "2.1.3"}, ".venv")
    r.interpreters = [venv]
    r.contexts = [Context("RC-RUN", "py1", "editor")]
    sep = "\\" if _WIN else "/"
    r.findings = [
        catalog.make(
            "EL304",
            title="Your random.py hides Python's built-in 'random' module.",
            location=Location(file=_ROOT + sep + "random.py"),
            evidence=["Local: random.py", "Shadows the standard-library module 'random'"],
        ),
        catalog.make(
            "EL304",
            title="Your numpy.py hides the installed package 'numpy'.",
            location=Location(file=_ROOT + sep + "numpy.py"),
            evidence=["Local: numpy.py", "Shadows 'numpy' from numpy"],
        ),
    ]
    return r


def _pep668() -> Report:
    r = _report("pep668")
    system = _interp("py1", "/usr/bin/python3", "system", {}, externally_managed=True)
    r.interpreters = [system]
    r.contexts = [Context("RC-CLI", "py1", "PATH (python3)")]
    r.findings = [
        catalog.make(
            "EL050",
            interpreter_ref="py1",
            evidence=["EXTERNALLY-MANAGED marker present"],
            data={"fix": [{"action": "create_venv", "target": "py1"}]},
        ),
        catalog.make(
            "EL301",
            title="'requests' can't be found in the Python that will run this.",
            interpreter_ref="py1",
            location=Location(file=_ROOT + "/fetch.py", line=1, end_column=15),
            data={"fix": [{"action": "install", "target": "py1", "packages": ["requests"]}]},
        ),
    ]
    return r


def _wrong_terminal() -> Report:
    r = _report("wrong-terminal")
    venv = _interp("py1", _venv_python(), "venv", {"requests": "2.32.3"}, ".venv")
    other = _interp(
        "py2",
        _venv_python(r"C:\work\old-project" if _WIN else "/home/student/old-project"),
        "venv",
        {"requests": "2.31.0"},
        "old-project/.venv",
    )
    r.interpreters = [venv, other]
    r.contexts = [Context("RC-RUN", "py1", "editor"), Context("RC-TERM", "py2", "VIRTUAL_ENV")]
    r.findings = [
        catalog.make(
            "EL112",
            interpreter_ref="py2",
            contexts=["RC-TERM", "RC-RUN"],
            confidence="likely",
            evidence=["Terminal: %s (VIRTUAL_ENV)" % other.path, "Run     : %s" % venv.path],
            data={"fix": [{"action": "activate", "target": "py1"}]},
        )
    ]
    return r


_BUILDERS: Dict[str, Callable[[], Report]] = {
    "phantom-venv": _phantom,
    "numpy-abi": _numpy_abi,
    "missing-ipykernel": _missing_ipykernel,
    "shadowing": _shadowing,
    "pep668": _pep668,
    "wrong-terminal": _wrong_terminal,
}


def demo_report(scenario: str) -> Report:
    if scenario not in _BUILDERS:
        raise KeyError(scenario)
    report = _BUILDERS[scenario]()
    planner = Planner(report, _ROOT, environ={"PATH": ""})  # no PATH: deterministic plans, no uv/conda lookups
    for finding in report.findings:
        plans = planner.plans_for(finding)
        report.fix_plans.extend(plans)
        if plans:
            finding.fix_plan_ref = plans[0].ref
            finding.alternative_plan_refs = [p.ref for p in plans[1:]]
    report.sort()
    return report


def list_scenarios() -> List[str]:
    return list(SCENARIOS)
