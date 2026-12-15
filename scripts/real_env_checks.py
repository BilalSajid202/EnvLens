"""Real-environment fault scenarios (SRS §10.1 "Real-environment").

Builds *real* virtual environments, injects faults, and checks that EnvLens reports what it should.
Runs anywhere Python runs: CI on Windows/macOS/Linux, a dev container, WSL, or over SSH.

Usage:
    python scripts/real_env_checks.py [--only NAME ...] [--no-network] [--json out.json]

Scenarios that need the network (installing packages) are skipped with --no-network.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Callable, Dict, List, Optional, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from envlens import cli  # noqa: E402

WIN = os.name == "nt"


class Skip(Exception):
    pass


def venv_python(prefix: str) -> str:
    return os.path.join(prefix, "Scripts", "python.exe") if WIN else os.path.join(prefix, "bin", "python")


def make_venv(path: str, with_pip: bool = True) -> str:
    args = [sys.executable, "-m", "venv", path] + ([] if with_pip else ["--without-pip"])
    subprocess.run(args, check=True, capture_output=True)  # noqa: S603
    return venv_python(path)


def pip(python: str, *args: str) -> None:
    proc = subprocess.run(  # noqa: S603
        [python, "-m", "pip", "install", "-q", "--disable-pip-version-check", *args],
        capture_output=True,
        text=True,
        timeout=1200,
        check=False,
    )
    if proc.returncode != 0:
        raise Skip("pip install failed (network?): %s" % proc.stderr.strip()[-300:])


def envlens(*argv: str, cwd: Optional[str] = None) -> Tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old = os.getcwd()
    stdin = sys.stdin
    sys.stdin = io.StringIO("")  # never a TTY: confirmation must come from flags
    try:
        if cwd:
            os.chdir(cwd)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
    finally:
        os.chdir(old)
        sys.stdin = stdin
    return code, out.getvalue(), err.getvalue()


def findings(*argv: str) -> Dict[str, dict]:
    code, out, err = envlens(*argv, "--format", "json", "--no-cache", "--fail-on", "never")
    if code not in (0, 1, 3):
        raise AssertionError("envlens exited %d: %s" % (code, err[-500:]))
    return {f["id"]: f for f in json.loads(out)["findings"]}


def expect(found: Dict[str, dict], *ids: str) -> str:
    missing = [i for i in ids if i not in found]
    if missing:
        raise AssertionError("expected %s, got %s" % (missing, sorted(found)))
    return "found " + ", ".join(ids)


# -- scenarios --------------------------------------------------------------------------------


def numpy_abi(tmp: str, network: bool) -> str:
    if not network:
        raise Skip("needs network")
    if sys.version_info[:2] not in ((3, 10), (3, 11), (3, 12)):
        raise Skip("pandas 2.1.4 wheels exist for Python 3.9–3.12 only")
    python = make_venv(os.path.join(tmp, "abi"))
    pip(python, "pandas==2.1.4", "--only-binary=:all:")
    pip(python, "numpy>=2", "--no-deps", "--only-binary=:all:")  # the real-world way this breaks
    found = findings("check", tmp, "--python", python, "--deep")
    msg = expect(found, "EL201")
    if found["EL201"]["confidence"] != "certain":
        raise AssertionError("deep mode should confirm EL201, got %s" % found["EL201"]["confidence"])
    return msg + " (certain via deep import)"


def missing_ipykernel(tmp: str, network: bool) -> str:
    project = os.path.join(tmp, "nbproj")
    os.makedirs(project)
    make_venv(os.path.join(project, ".venv"))
    with open(os.path.join(project, "a.ipynb"), "w", encoding="utf-8") as fh:
        json.dump(
            {
                "cells": [],
                "metadata": {"kernelspec": {"name": "python3", "language": "python"}},
                "nbformat": 4,
                "nbformat_minor": 5,
            },
            fh,
        )
    return expect(findings("check", project), "EL102")


def moved_venv(tmp: str, network: bool) -> str:
    original = os.path.join(tmp, "orig", ".venv")
    make_venv(original, with_pip=False)
    moved = os.path.join(tmp, "moved", ".venv")
    os.makedirs(os.path.dirname(moved))
    shutil.move(original, moved)
    return expect(findings("check", os.path.dirname(moved), "--python", venv_python(moved)), "EL014")


def base_python_missing(tmp: str, network: bool) -> str:
    prefix = os.path.join(tmp, "orphan", ".venv")
    make_venv(prefix, with_pip=False)
    cfg = os.path.join(prefix, "pyvenv.cfg")
    with open(cfg, encoding="utf-8") as fh:
        text = fh.read()
    lines = [
        "home = %s" % os.path.join(tmp, "uninstalled-python") if line.startswith("home") else line
        for line in text.splitlines()
    ]
    with open(cfg, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return expect(findings("check", os.path.dirname(prefix), "--python", venv_python(prefix)), "EL010")


def pip_missing_and_broken(tmp: str, network: bool) -> str:
    no_pip = make_venv(os.path.join(tmp, "nopip"), with_pip=False)
    expect(findings("check", tmp, "--python", no_pip), "EL051")
    broken = make_venv(os.path.join(tmp, "brokenpip"))
    site = subprocess.run(  # noqa: S603 - argv array, our own venv python
        [broken, "-c", "import pip, os; print(os.path.dirname(pip.__file__))"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    shutil.rmtree(os.path.join(site, "_internal"))
    return expect(findings("check", tmp, "--python", broken), "EL052") + ", EL051"


def shadowing(tmp: str, network: bool) -> str:
    project = os.path.join(tmp, "shadow")
    os.makedirs(project)
    python = make_venv(os.path.join(project, ".venv"), with_pip=False)
    for name, text in (("random.py", "x = 1\n"), ("game.py", "import random\nrandom.randint(1, 6)\n")):
        with open(os.path.join(project, name), "w", encoding="utf-8") as fh:
            fh.write(text)
    found = findings("scan", project, "--python", python)
    # And prove the finding is real: running the script with that Python really breaks.
    proc = subprocess.run([python, "game.py"], cwd=project, capture_output=True, text=True, check=False)  # noqa: S603
    if proc.returncode == 0:
        raise AssertionError("expected game.py to fail because of random.py")
    return expect(found, "EL304") + " (and the script really fails: %s)" % proc.stderr.strip().splitlines()[-1]


def pep668(tmp: str, network: bool) -> str:
    if WIN:
        raise Skip("PEP 668 markers are a Linux/macOS distribution feature")
    for python in ("/usr/bin/python3", "/opt/homebrew/bin/python3", "/usr/local/bin/python3"):
        if not os.path.exists(python):
            continue
        marker = subprocess.run(  # noqa: S603
            [
                python,
                "-c",
                "import sysconfig, os; print(os.path.exists(os.path.join("
                "sysconfig.get_path('stdlib'), 'EXTERNALLY-MANAGED')))",
            ],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
        if marker == "True":
            found = findings("check", tmp, "--python", python)
            return expect(found, "EL050")
    raise Skip("no externally managed system Python on this machine")


def fix_end_to_end(tmp: str, network: bool) -> str:
    """A real fix: install a missing package, with snapshot, verification and re-check."""
    if not network:
        raise Skip("needs network")
    project = os.path.join(tmp, "fixproj")
    os.makedirs(project)
    python = make_venv(os.path.join(project, ".venv"))
    with open(os.path.join(project, "app.py"), "w", encoding="utf-8") as fh:
        fh.write("import yaml\n")  # mapped to PyYAML by the rule pack (FR-PY-014)
    expect(findings("check", os.path.join(project, "app.py"), "--python", python), "EL301")
    code, out, err = envlens(
        "fix",
        os.path.join(project, "app.py"),
        "--python",
        python,
        "--id",
        "EL301",
        "--yes",
        "--non-interactive",
        "--no-color",
        "--no-cache",
    )
    if code != 0:
        raise AssertionError("fix exited %d:\n%s\n%s" % (code, out[-1500:], err[-500:]))
    if "Snapshot:" not in out:
        raise AssertionError("no snapshot reported")
    after = findings("check", os.path.join(project, "app.py"), "--python", python)
    if "EL301" in after:
        raise AssertionError("EL301 still present after fix")
    again = envlens(
        "fix",
        os.path.join(project, "app.py"),
        "--python",
        python,
        "--id",
        "EL301",
        "--yes",
        "--non-interactive",
        "--no-cache",
    )
    if again[0] != 0:
        raise AssertionError("second fix run should be a no-op, exited %d" % again[0])
    return "EL301 fixed with snapshot; re-check clean; second run is a no-op"


def uv_venv(tmp: str, network: bool) -> str:
    uv = shutil.which("uv")
    if uv is None:
        if not network:
            raise Skip("uv not installed")
        tools = make_venv(os.path.join(tmp, "uvtool"))
        pip(tools, "uv")
        uv = os.path.join(os.path.dirname(tools), "uv.exe" if WIN else "uv")
    project = os.path.join(tmp, "uvproj")
    os.makedirs(project)
    subprocess.run([uv, "venv", os.path.join(project, ".venv")], check=True, capture_output=True)  # noqa: S603
    with open(os.path.join(project, "app.py"), "w", encoding="utf-8") as fh:
        fh.write("import yaml\n")  # mapped to PyYAML by the rule pack (FR-PY-014)
    env = dict(os.environ, PATH=os.path.dirname(uv) + os.pathsep + os.environ.get("PATH", ""))
    old = os.environ.copy()
    os.environ.update(env)
    try:
        code, out, _ = envlens("check", os.path.join(project, "app.py"), "--format", "json", "--no-cache")
    finally:
        os.environ.clear()
        os.environ.update(old)
    report = json.loads(out)
    plan = next(p for p in report["fix_plans"] if "EL301" in p["finding_ids"])
    argv = plan["steps"][0]["argv"]
    if plan["manager"] != "uv" or argv[1:3] != ["pip", "install"] or "--python" not in argv:
        raise AssertionError("expected a uv-targeted plan, got %s" % argv)
    return "uv venv detected; fix plan uses 'uv pip install --python <venv>'"


SCENARIOS: Dict[str, Callable[[str, bool], str]] = {
    "numpy-abi": numpy_abi,
    "missing-ipykernel": missing_ipykernel,
    "moved-venv": moved_venv,
    "base-python-missing": base_python_missing,
    "pip-missing-broken": pip_missing_and_broken,
    "shadowing": shadowing,
    "pep668": pep668,
    "fix-end-to-end": fix_end_to_end,
    "uv-venv": uv_venv,
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--no-network", action="store_true")
    ap.add_argument("--json")
    args = ap.parse_args()
    state = tempfile.mkdtemp(prefix="envlens-real-state-")
    os.environ["ENVLENS_STATE_DIR"] = state
    os.environ["ENVLENS_CACHE_DIR"] = os.path.join(state, "cache")
    results: List[dict] = []
    for name, fn in SCENARIOS.items():
        if args.only and name not in args.only:
            continue
        tmp = tempfile.mkdtemp(prefix="envlens-real-%s-" % name)
        start = time.perf_counter()
        try:
            detail, status = fn(tmp, not args.no_network), "pass"
        except Skip as exc:
            detail, status = str(exc), "skip"
        except Exception as exc:  # noqa: BLE001
            detail, status = "%s: %s" % (type(exc).__name__, exc), "FAIL"
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        results.append(
            {"scenario": name, "status": status, "detail": detail, "seconds": round(time.perf_counter() - start, 1)}
        )
        print("%-5s %-22s %6.1fs  %s" % (status, name, results[-1]["seconds"], detail), flush=True)
    shutil.rmtree(state, ignore_errors=True)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump({"python": sys.version.split()[0], "platform": sys.platform, "results": results}, fh, indent=2)
    return 1 if any(r["status"] == "FAIL" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
