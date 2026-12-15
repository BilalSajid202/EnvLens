"""Performance benchmarks against the SRS §6.1 budgets.

Reference workload (§6.1): an environment with 300 distributions and a project of 200 .py files.
The environment is a *real* venv (so the probe really runs) padded with 300 metadata-only
distributions.

Usage:
    python scripts/bench.py [--runs 10] [--slack 1.0] [--json out.json]

``--slack`` multiplies every time budget (CI runners are not the reference machine). Exit code 1 if any
budget is exceeded.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Callable, Dict, List

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from envlens.engine import EngineOptions, check, scan  # noqa: E402
from envlens.inspect.cache import ProbeCache  # noqa: E402
from envlens.server import encode_message  # noqa: E402

BUDGETS_MS = {
    "NFR-PERF-001 cold check (probe + rules)": 1500,
    "NFR-PERF-002 warm check (cache hit)": 150,
    "NFR-PERF-003 static-mode check": 500,
    "NFR-PERF-004 full scan, 200 files": 4000,
    "FR-DISC-009 discovery": 1000,
}
RSS_BUDGET_MB = 80  # NFR-PERF-006
WHEEL_BUDGET_KB = 300  # NFR-PERF-008


def p95(samples: List[float]) -> float:
    ordered = sorted(samples)
    return ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))]


def build_workload(base: str) -> Dict[str, str]:
    project = os.path.join(base, "project")
    os.makedirs(project)
    venv = os.path.join(project, ".venv")
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", venv], check=True)  # noqa: S603
    site = next(os.path.join(dp, d) for dp, dirs, _ in os.walk(venv) for d in dirs if d == "site-packages")
    for i in range(300):
        info = os.path.join(site, "benchpkg%03d-1.%d.0.dist-info" % (i, i % 7))
        os.makedirs(info)
        with open(os.path.join(info, "METADATA"), "w", encoding="utf-8") as fh:
            fh.write("Metadata-Version: 2.1\nName: benchpkg%03d\nVersion: 1.%d.0\n" % (i, i % 7))
            if i:
                fh.write("Requires-Dist: benchpkg%03d>=1\n" % (i - 1))
        with open(os.path.join(info, "top_level.txt"), "w", encoding="utf-8") as fh:
            fh.write("benchpkg%03d\n" % i)
        os.makedirs(os.path.join(site, "benchpkg%03d" % i))
        open(os.path.join(site, "benchpkg%03d" % i, "__init__.py"), "w").close()
    with open(os.path.join(project, "requirements.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join("benchpkg%03d>=1" % i for i in range(0, 300, 10)) + "\n")
    for i in range(200):
        pkg = os.path.join(project, "app", "mod%02d" % (i // 20))
        os.makedirs(pkg, exist_ok=True)
        with open(os.path.join(pkg, "m%03d.py" % i), "w", encoding="utf-8") as fh:
            fh.write("import os\nimport json\nimport benchpkg%03d\nfrom collections import OrderedDict\n" % (i % 300))
            fh.write("try:\n    import ujson\nexcept ImportError:\n    ujson = None\n")
            fh.write("\n".join("def f%d(x):\n    return x + %d" % (k, k) for k in range(40)) + "\n")
    python = os.path.join(venv, "Scripts", "python.exe") if os.name == "nt" else os.path.join(venv, "bin", "python")
    return {"project": project, "python": python, "file": os.path.join(project, "app", "mod00", "m000.py")}


def timed(fn: Callable[[], object], runs: int) -> List[float]:
    out = []
    for _ in range(runs):
        start = time.perf_counter()
        fn()
        out.append((time.perf_counter() - start) * 1000)
    return out


def rss_mb(pid: int) -> float:
    if sys.platform.startswith("linux"):
        with open("/proc/%d/status" % pid) as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024
    if sys.platform == "win32":
        out = subprocess.run(  # noqa: S603,S607
            ["tasklist", "/FI", "PID eq %d" % pid, "/FO", "CSV", "/NH"], capture_output=True, text=True, check=False
        ).stdout
        return int(out.strip().split('","')[-1].strip('"').replace(" K", "").replace(",", "").replace(".", "")) / 1024
    out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, check=False).stdout  # noqa: S603,S607
    return int(out.strip()) / 1024


def server_rss(work: Dict[str, str]) -> float:
    env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))
    proc = subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "envlens", "serve", "--stdio"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        env=env,
        cwd=tempfile.gettempdir(),
    )
    assert proc.stdin and proc.stdout
    for i, method in enumerate(["initialize", "check", "check", "scan"], start=1):
        params = (
            {"protocolVersion": "1.0"}
            if method == "initialize"
            else {"path": work["project"], "contexts": {"RC-RUN": work["python"]}}
        )
        proc.stdin.write(encode_message({"jsonrpc": "2.0", "id": i, "method": method, "params": params}))
        proc.stdin.flush()
        header = b""
        while not header.endswith(b"\r\n\r\n"):
            header += proc.stdout.read(1)
        proc.stdout.read(int(header.split(b":")[1]))
    rss = rss_mb(proc.pid)
    proc.stdin.write(encode_message({"jsonrpc": "2.0", "method": "exit"}))
    proc.stdin.close()
    proc.wait(timeout=30)
    return rss


def wheel_kb(tmp: str) -> float:
    out = os.path.join(tmp, "wheel")
    subprocess.run(  # noqa: S603
        [sys.executable, "-m", "pip", "wheel", ROOT, "--no-deps", "-q", "-w", out], check=True
    )
    whl = [f for f in os.listdir(out) if f.endswith(".whl")][0]
    return os.path.getsize(os.path.join(out, whl)) / 1024


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=10)
    ap.add_argument("--slack", type=float, default=float(os.environ.get("BENCH_SLACK", "1.0")))
    ap.add_argument("--json")
    ap.add_argument("--skip-wheel", action="store_true")
    args = ap.parse_args()
    tmp = tempfile.mkdtemp(prefix="envlens-bench-")
    os.environ["ENVLENS_CACHE_DIR"] = os.path.join(tmp, "cache")
    try:
        work = build_workload(tmp)
        env = {"PATH": os.environ.get("PATH", "")}
        results: Dict[str, List[float]] = {}

        def cold() -> object:
            return check(work["file"], EngineOptions(pythons=[work["python"]], use_cache=False, environ=env))

        def warm() -> object:
            return check(work["file"], EngineOptions(pythons=[work["python"]], use_cache=True, environ=env))

        def static() -> object:
            return check(
                work["file"], EngineOptions(pythons=[work["python"]], static=True, use_cache=False, environ=env)
            )

        def full_scan() -> object:
            return scan(work["project"], EngineOptions(pythons=[work["python"]], use_cache=True, environ=env))

        report = cold()
        assert report.interpreters[0].health == "ok", report.interpreters[0].notes
        assert len(report.interpreters[0].distributions) >= 300
        results["NFR-PERF-001 cold check (probe + rules)"] = timed(cold, args.runs)
        ProbeCache().put  # noqa: B018 - cache dir created on first use
        warm()
        results["NFR-PERF-002 warm check (cache hit)"] = timed(warm, args.runs)
        results["NFR-PERF-003 static-mode check"] = timed(static, args.runs)
        results["NFR-PERF-004 full scan, 200 files"] = timed(full_scan, max(3, args.runs // 2))
        files = scan(work["project"], EngineOptions(pythons=[work["python"]], use_cache=True, environ=env))
        assert files.analysis["files_analysed"] == 200, files.analysis["files_analysed"]
        results["FR-DISC-009 discovery"] = [r.timings.get("discover", 0.0) for r in [warm() for _ in range(args.runs)]]  # type: ignore[attr-defined]

        rows, failed = [], False
        for name, samples in results.items():
            budget = BUDGETS_MS[name] * args.slack
            value = p95(samples)
            ok = value <= budget
            failed |= not ok
            rows.append({"metric": name, "p95_ms": round(value, 1), "budget_ms": round(budget), "ok": ok})
        rss = server_rss(work)
        rows.append(
            {
                "metric": "NFR-PERF-006 engine server RSS",
                "value_mb": round(rss, 1),
                "budget_mb": RSS_BUDGET_MB,
                "ok": rss <= RSS_BUDGET_MB,
            }
        )
        failed |= rss > RSS_BUDGET_MB
        if not args.skip_wheel:
            size = wheel_kb(tmp)
            rows.append(
                {
                    "metric": "NFR-PERF-008 wheel size",
                    "value_kb": round(size, 1),
                    "budget_kb": WHEEL_BUDGET_KB,
                    "ok": size <= WHEEL_BUDGET_KB,
                }
            )
            failed |= size > WHEEL_BUDGET_KB
        for row in rows:
            print(
                "%-4s %-45s %s"
                % (
                    "ok" if row["ok"] else "FAIL",
                    row["metric"],
                    {k: v for k, v in row.items() if k not in ("metric", "ok")},
                )
            )
        if args.json:
            with open(args.json, "w", encoding="utf-8") as fh:
                json.dump(
                    {"python": sys.version.split()[0], "platform": sys.platform, "slack": args.slack, "results": rows},
                    fh,
                    indent=2,
                )
        return 1 if failed else 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
