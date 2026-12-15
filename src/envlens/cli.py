"""The ``envlens`` command-line interface (FR-CLI-001..006, §4.8)."""

from __future__ import annotations

import argparse
import collections
import datetime
import json
import logging
import os
import sys
import time
import traceback
import uuid
from typing import Any, Dict, List, Optional, Sequence

from . import catalog
from ._version import PROTOCOL_VERSION, REPORT_SCHEMA, RULEPACK_SCHEMA, __version__
from .catalog import load_data
from .config import Config, ConfigError, load_config
from .discovery import detect_managers, discover_all, find_project_root, list_kernelspecs
from .engine import Engine, EngineOptions
from .fix import Executor, detect_shell, processes_using, render_all
from .fix.planner import Planner
from .models import Finding, FixPlan, Report
from .paths import atomic_write
from .report import FORMATS, Redactor, render

EXIT_OK, EXIT_FINDINGS, EXIT_USAGE, EXIT_UNINSPECTABLE = 0, 1, 2, 3
EXIT_FIX_ABORTED, EXIT_FIX_FAILED, EXIT_INTERNAL, EXIT_INTERRUPTED = 4, 5, 6, 130
_SEV_RANK = {"error": 0, "warning": 1, "info": 2}

log = logging.getLogger("envlens")
_LOG_BUFFER: "collections.deque[str]" = collections.deque(maxlen=500)


class _BufferHandler(logging.Handler):
    def emit(self, record: logging.LogRecord) -> None:
        _LOG_BUFFER.append(self.format(record))


class UsageError(Exception):
    pass


# --- argument parsing -----------------------------------------------------------------------


_GLOBAL_DEFAULTS: Dict[str, Any] = {
    "python": [],
    "format": None,
    "output": None,
    "select": None,
    "ignore": None,
    "fail_on": None,
    "deep": None,
    "static": False,
    "offline": False,
    "timeout": None,
    "config": None,
    "no_color": False,
    "quiet": False,
    "verbose": False,
    "debug": False,
    "no_cache": False,
    "yes": False,
    "non_interactive": False,
}


def _global_flags() -> argparse.ArgumentParser:
    # SUPPRESS defaults so flags work both before and after the command name;
    # real defaults are filled in after parsing.
    p = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    g = p.add_argument_group("global options")
    g.add_argument("--python", action="append", metavar="PATH", help="target interpreter (repeatable)")
    g.add_argument("--format", choices=FORMATS, help="output format (default: text)")
    g.add_argument("--output", metavar="FILE", help="write the report to FILE (atomic)")
    g.add_argument("--select", metavar="IDS", help="only these finding IDs or prefixes (comma-separated)")
    g.add_argument("--ignore", metavar="IDS", help="exclude these finding IDs or prefixes")
    g.add_argument("--fail-on", choices=("error", "warning", "info", "never"))
    g.add_argument("--deep", action="store_true", help="test-import compiled packages (opt-in)")
    g.add_argument("--static", action="store_true", help="never start the target interpreter")
    g.add_argument("--offline", action="store_true", help="refuse any network access (only 'rules update' uses it)")
    g.add_argument("--timeout", type=float, metavar="SECONDS", help="per-probe timeout (default 10)")
    g.add_argument("--config", metavar="FILE", help="explicit config file")
    g.add_argument("--no-color", action="store_true")
    g.add_argument("--quiet", "-q", action="store_true")
    g.add_argument("--verbose", "-v", action="store_true")
    g.add_argument("--debug", action="store_true")
    g.add_argument("--no-cache", action="store_true", help="ignore the probe cache")
    g.add_argument("--yes", "-y", action="store_true", help="apply fixes without prompting (with --non-interactive)")
    g.add_argument("--non-interactive", action="store_true")
    return p


def build_parser() -> argparse.ArgumentParser:
    common = _global_flags()
    parser = argparse.ArgumentParser(
        prog="envlens",
        parents=[common],
        description="EnvLens — find, explain and safely fix Python environment problems.",
        epilog="Exit codes: 0 ok, 1 findings, 2 usage, 3 not inspectable, 4 fix aborted, "
        "5 fix failed, 6 internal error, 130 interrupted.",
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    def cmd(name: str, help_text: str) -> argparse.ArgumentParser:
        return sub.add_parser(name, parents=[common], help=help_text, description=help_text)

    p = cmd("check", "Check run contexts for a folder, file or notebook.")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--fix", action="store_true", help="alias for 'envlens fix'")
    p.add_argument("--dry-run", action="store_true", help="with --fix: show the plan only")
    p.add_argument("--id", action="append", default=[], help="with --fix: only these finding IDs")
    p = cmd("scan", "Full project scan (all .py/.ipynb files, manifests, locks). Intended for CI.")
    p.add_argument("path", nargs="?", default=".")
    p = cmd("kernels", "List Jupyter kernelspecs and their health.")
    p.add_argument("--prune", action="store_true", help="remove stale kernelspecs after confirmation")
    p = cmd("envs", "List discovered interpreters and environments.")
    p.add_argument("path", nargs="?", default=".")
    p = cmd("explain", "Print the long explanation for a finding ID.")
    p.add_argument("id")
    p = cmd("fix", "Plan and (after confirmation) apply fixes.")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--id", action="append", default=[], help="only fix these finding IDs")
    p.add_argument("--dry-run", action="store_true", help="show the plan; change nothing")
    p.add_argument("--all", action="store_true", help="include medium/high-risk fixes")
    p = cmd("init", "Create a project environment.")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--dry-run", action="store_true")
    p = cmd("demo", "Show a simulated report; changes nothing.")
    p.add_argument("scenario", nargs="?", default=None)
    p = cmd("rules", "Inspect and validate rule packs.")
    rsub = p.add_subparsers(dest="rules_command", metavar="ACTION")
    rsub.add_parser("list", parents=[common])
    rs = rsub.add_parser("show", parents=[common])
    rs.add_argument("id")
    rsub.add_parser("update", parents=[common], help="download and verify a newer signed rule pack (opt-in)")
    rv = rsub.add_parser("validate", parents=[common])
    rv.add_argument("file")
    p = cmd("serve", "JSON-RPC server for editor integration (not for humans).")
    p.add_argument("--stdio", action="store_true", required=True)
    p = cmd("report", "Produce a shareable support bundle.")
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("--redact", action="store_true", default=True)
    cmd("version", "Print versions of engine, rule pack and schemas.")
    return parser


# --- helpers ---------------------------------------------------------------------------------


def _use_color(args: argparse.Namespace) -> bool:
    if args.no_color or os.environ.get("NO_COLOR") is not None or args.output:
        return False
    return hasattr(sys.stdout, "isatty") and sys.stdout.isatty()


def _ids(value: Optional[str]) -> Optional[List[str]]:
    return [v.strip().upper() for v in value.split(",") if v.strip()] if value else None


def _config(args: argparse.Namespace, root: str) -> Config:
    overrides: Dict[str, Any] = {
        "select": _ids(args.select),
        "ignore": _ids(args.ignore),
        "fail_on": args.fail_on,
        "timeout": args.timeout,
    }
    if args.deep:
        overrides["deep"] = True
    return load_config(root, args.config, overrides, strict=True)


def _exit_for(report: Report, fail_on: str) -> int:
    if report.analysis.get("uninspectable"):
        return EXIT_UNINSPECTABLE
    if fail_on == "never":
        return EXIT_OK
    threshold = _SEV_RANK[fail_on]
    for f in report.visible_findings():
        if _SEV_RANK.get(f.severity, 9) <= threshold:
            return EXIT_FINDINGS
    return EXIT_OK


def _emit(args: argparse.Namespace, report: Report, fail_on: str, code: int) -> None:
    fmt = args.format or "text"
    text = render(
        report, fmt, color=_use_color(args), verbose=args.verbose, quiet=args.quiet, fail_on=fail_on, exit_code=code
    )
    if args.output:
        atomic_write(args.output, text)
        print("Report written to %s" % args.output, file=sys.stderr)
    else:
        sys.stdout.write(text)
        sys.stdout.flush()
    if args.debug:
        print("timings (ms): " + ", ".join("%s=%.0f" % kv for kv in sorted(report.timings.items())), file=sys.stderr)
        print("run_id: %s" % report.run_id, file=sys.stderr)


def _run_engine(args: argparse.Namespace, path: str, scan: bool, config: Config, kernelspecs: bool = False) -> Report:
    options = EngineOptions(
        pythons=args.python,
        static=args.static,
        deep=True if args.deep else None,
        timeout=args.timeout,
        scan=scan,
        use_cache=not args.no_cache,
        include_kernelspecs=kernelspecs,
    )
    return Engine(path, options, config).run()


def _confirm(args: argparse.Namespace, question: str) -> bool:
    """FR-FIX-005: default No; --yes needs --non-interactive when stdin is not a TTY."""
    tty = hasattr(sys.stdin, "isatty") and sys.stdin.isatty()
    if args.yes:
        if not tty and not args.non_interactive:
            print("Refusing --yes without --non-interactive when input is not a terminal.", file=sys.stderr)
            return False
        return True
    if not tty:
        print("Not a terminal: pass --yes --non-interactive to apply without prompting.", file=sys.stderr)
        return False
    try:
        answer = input("%s [y/N] " % question)
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")


# --- commands --------------------------------------------------------------------------------


def cmd_check(args: argparse.Namespace, scan: bool = False) -> int:
    path = os.path.abspath(args.path)
    if not os.path.exists(path):
        raise UsageError("path not found: %s" % args.path)
    config = _config(args, find_project_root(path))
    report = _run_engine(args, path, scan, config, kernelspecs=scan)
    code = _exit_for(report, config.fail_on)
    _emit(args, report, config.fail_on, code)
    return code


def _select_plans(report: Report, ids: List[str], include_risky: bool) -> List[FixPlan]:
    chosen: List[FixPlan] = []
    for f in report.visible_findings():
        if ids and not any(f.id == i or f.id.startswith(i) for i in ids):
            continue
        plan = report.plan(f.fix_plan_ref)
        if plan is None or plan in chosen:
            continue
        if not plan.runnable:
            continue
        if plan.risk != "low" and not include_risky and not ids:
            continue
        chosen.append(plan)
    return chosen


def _print_plan(plan: FixPlan, report: Report, shell: str) -> None:
    interp = report.interpreter(plan.target_interpreter_ref)
    print("\n• %s   [risk: %s, manager: %s]" % (plan.title, plan.risk, plan.manager))
    if interp:
        print("  Environment : %s" % interp.display_name)
    for n, step in enumerate(plan.steps, start=1):
        cmdline = step.shell_rendered.get(shell) or step.description
        print("  %d. %s" % (n, step.description))
        if step.kind == "command":
            print("     %s" % cmdline)
        if step.undo_argv:
            print("     undo: %s" % render_all(step.undo_argv).get(shell, ""))
    if plan.note:
        print("  Note        : %s" % plan.note)
    if plan.requires_restart:
        print("  Afterwards  : restart %s using this interpreter." % " / ".join(plan.requires_restart))


def cmd_fix(args: argparse.Namespace) -> int:
    path = os.path.abspath(args.path)
    config = _config(args, find_project_root(path))
    report = _run_engine(args, path, False, config)
    plans = _select_plans(report, [i.upper() for i in getattr(args, "id", [])], getattr(args, "all", False))
    shell = detect_shell()
    if not plans:
        print(
            "No runnable fixes. Run 'envlens check' for details."
            if report.visible_findings()
            else "Env OK — nothing to fix."
        )
        return EXIT_OK
    print("EnvLens will make these changes (nothing has changed yet):")
    for plan in plans:
        _print_plan(plan, report, shell)
    busy = []
    for plan in plans:
        interp = report.interpreter(plan.target_interpreter_ref)
        if interp and interp.health == "ok":
            pids = processes_using(interp.path)
            if pids:
                busy.append((interp, pids))
    for interp, pids in busy:
        print("\n%s %s" % (catalog.entry("EL904")["title"], "(PIDs: %s)" % ", ".join(map(str, pids))))
        print("  Stop notebook kernels, debuggers and terminals using %s first." % interp.path)
    if getattr(args, "dry_run", False):
        print("\nDry run: nothing was changed.")
        return EXIT_OK
    if not _confirm(args, "\nApply %d fix(es)?" % len(plans)):
        print("Cancelled. Nothing was changed.")
        return EXIT_FIX_ABORTED
    failure = _execute_plans(args, plans, report, shell)
    if failure is not None:
        return failure
    print("\nRe-checking…")
    after = _run_engine(args, path, False, config)
    code = _exit_for(after, config.fail_on)
    if any("kernel" in p.requires_restart for p in plans):
        print("Restart the notebook kernel so it picks up the changes.")
    _emit(args, after, config.fail_on, code)
    return code


def _execute_plans(args: argparse.Namespace, plans: List[FixPlan], report: Report, shell: str) -> Optional[int]:
    """Run confirmed plans in order; stop at the first failure. Returns an exit code on failure."""
    interps = {i.ref: i for i in report.interpreters}
    executor = Executor(progress=_cli_progress(args))
    for plan in plans:
        outcome = executor.run(plan, interps.get(plan.target_interpreter_ref or ""), interps)
        if outcome.status == "aborted":
            print("\n%s %s" % (outcome.finding_id, outcome.message))
            return EXIT_FIX_ABORTED
        if outcome.status in ("failed", "cancelled"):
            print(
                "\n[%s] %s %s"
                % (outcome.finding_id, catalog.entry(outcome.finding_id or "EL930")["title"], outcome.message)
            )
            for step in outcome.steps:
                if step.status == "failed" and step.stderr_tail:
                    print("  Last output:\n    " + step.stderr_tail.replace("\n", "\n    "))
            if outcome.undo_rendered:
                print("  Undo: %s" % outcome.undo_rendered.get(shell, ""))
            return EXIT_FIX_FAILED if outcome.status == "failed" else EXIT_INTERRUPTED
        print("  ✓ %s%s" % (plan.title, (" — " + outcome.message) if outcome.message else ""))
        if outcome.snapshot:
            print("    Snapshot: %s" % outcome.snapshot)
    return None


def _cli_progress(args: argparse.Namespace) -> Any:
    def progress(event: str, data: Dict[str, object]) -> None:
        if event == "step":
            print("  [%s/%s] %s" % (data["index"], data["total"], data["description"]))
        elif event == "output" and args.verbose:
            print("      " + str(data["line"]))

    return progress


def cmd_kernels(args: argparse.Namespace) -> int:
    prefixes = [os.path.dirname(os.path.dirname(f.python)) for f in discover_all()] + [sys.prefix]
    specs = list_kernelspecs(prefixes)
    if (args.format or "text") == "json":
        sys.stdout.write(json.dumps({"kernelspecs": [s.to_dict() for s in specs]}, indent=2) + "\n")
    else:
        if not specs:
            print("No Jupyter kernelspecs found.")
        for s in specs:
            healthy = s.to_dict()["healthy"]
            print(
                "%-8s %-24s %-28s %s"
                % (
                    "ok" if healthy else "STALE",
                    s.name,
                    s.display_name[:28],
                    s.python or (s.argv[0] if s.argv else "?"),
                )
            )
    stale = [s for s in specs if not s.to_dict()["healthy"]]
    if not args.prune:
        return EXIT_FINDINGS if stale and (args.fail_on or "error") in ("warning", "info") else EXIT_OK
    if not stale:
        print("No stale kernelspecs.")
        return EXIT_OK
    print("\nWill remove these folders:")
    for s in stale:
        print("  %s  (%s)" % (s.path, render_all(["jupyter", "kernelspec", "remove", "-y", s.name])[detect_shell()]))
    if not _confirm(args, "Remove %d stale kernelspec(s)?" % len(stale)):
        print("Cancelled. Nothing was changed.")
        return EXIT_FIX_ABORTED
    report = Report(engine_version=__version__, rulepack_version="", run_id=uuid.uuid4().hex[:12], mode="full")
    planner = Planner(report, os.getcwd())
    for s in stale:
        finding = catalog.make(
            "EL103", data={"fix": [{"action": "remove_kernelspec", "kernel": s.name, "path": s.path}]}
        )
        for plan in planner.plans_for(finding):
            outcome = Executor().run(plan, None)
            print("  %s %s" % ("✓" if outcome.status == "ok" else "✗", plan.title))
            if outcome.status != "ok":
                return EXIT_FIX_FAILED
    return EXIT_OK


def cmd_envs(args: argparse.Namespace) -> int:
    root = find_project_root(os.path.abspath(args.path))
    ws = detect_managers(root)
    project = ws.project_env()
    rows = []
    for c in sorted(ws.candidates, key=lambda c: (c.priority, c.prefix)):
        rows.append(
            {
                "python": c.python,
                "source": c.source,
                "manager": c.manager,
                "project": project is not None and c.prefix == project.prefix,
            }
        )
    for f in discover_all():
        rows.append({"python": f.python, "source": f.source, "manager": "", "project": False})
    if (args.format or "text") == "json":
        sys.stdout.write(json.dumps({"root": root, "managers": ws.managers, "environments": rows}, indent=2) + "\n")
        return EXIT_OK
    print("Project: %s   managers: %s" % (root, ", ".join(ws.managers) or "-"))
    for row in rows:
        mark = "*" if row["project"] else " "
        print(" %s %-60s %s" % (mark, row["python"], row["source"]))
    print("\n* = project environment (RC-PROJECT)")
    return EXIT_OK


def cmd_explain(args: argparse.Namespace) -> int:
    from .explain import explain

    text = explain(args.id)
    if text is None:
        raise UsageError("unknown finding ID: %s" % args.id)
    sys.stdout.write(text)
    return EXIT_OK


def cmd_demo(args: argparse.Namespace) -> int:
    from .demo import SCENARIOS, demo_report

    if args.scenario is None:
        print("Scenarios: " + ", ".join(SCENARIOS))
        print("Example:   envlens demo phantom-venv")
        args.scenario = "phantom-venv"
    if args.scenario not in SCENARIOS:
        raise UsageError("unknown scenario %r; choose from %s" % (args.scenario, ", ".join(SCENARIOS)))
    report = demo_report(args.scenario)
    _emit(args, report, "never", EXIT_OK)
    return EXIT_OK


def cmd_rules(args: argparse.Namespace) -> int:
    from .rules import load_rulepack, validate_pack

    action = getattr(args, "rules_command", None) or "list"
    if action == "validate":
        try:
            with open(args.file, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            print("%s: cannot read: %s" % (args.file, exc), file=sys.stderr)
            return EXIT_FINDINGS
        errors = validate_pack(data)
        for err in errors:
            print("%s: %s" % (args.file, err), file=sys.stderr)
        if not errors:
            print("%s: OK (%d rules)" % (args.file, len(data.get("rules", []))))
        return EXIT_FINDINGS if errors else EXIT_OK
    if action == "update":
        from .rules.updates import UpdateError, download

        if args.offline:
            print("Refusing to download rules with --offline.", file=sys.stderr)
            return EXIT_USAGE
        try:
            result = download()
        except UpdateError as exc:
            print("Rule update not applied: %s. Bundled rules stay in use." % exc, file=sys.stderr)
            return EXIT_FINDINGS
        print("Rule pack %s verified (key %s) and saved to %s." % (result.version, result.key_id, result.path))
        print("Enable it with rule_updates = true in [tool.envlens] or your user config.")
        return EXIT_OK
    pack = load_rulepack()
    if action == "show":
        rule = pack.rule(args.id.upper())
        if rule is None:
            raise UsageError("unknown rule %s" % args.id)
        sys.stdout.write(json.dumps(rule.data, indent=2) + "\n")
        return EXIT_OK
    print("Rule pack %s (%d rules)" % (pack.version, len(pack.rules)))
    for rule in pack.rules:
        print("  %s  %-8s %s" % (rule.id, rule.data["severity"], rule.data["title"]))
    return EXIT_OK


def cmd_init(args: argparse.Namespace) -> int:
    root = find_project_root(os.path.abspath(args.path)) if args.path == "." else os.path.abspath(args.path)
    ws = detect_managers(root)
    if ws.project_env() is not None:
        print("A project environment already exists: %s" % ws.project_env().prefix)  # type: ignore[union-attr]
        return EXIT_OK
    from .manifests import load_project

    project = load_project(root)
    report = Report(
        engine_version=__version__, rulepack_version="", run_id=uuid.uuid4().hex[:12], mode="full", root=root
    )
    planner = Planner(report, root)
    packages = sorted({r.pip_spec() for r in project.all_requirements() if r.group == "main" and not r.url})
    from .engine import _has_notebooks

    if _has_notebooks(root):
        packages.append("ipykernel")
    finding = Finding(id="EL110", severity="info", title="init")
    plan = planner.plan_create_venv(
        None, finding, then_install=packages or None, python_spec=project.requires_python() or ws.python_version_file
    )
    _print_plan(plan, report, detect_shell())
    if args.dry_run:
        print("\nDry run: nothing was changed.")
        return EXIT_OK
    if not _confirm(args, "\nCreate the environment?"):
        print("Cancelled. Nothing was changed.")
        return EXIT_FIX_ABORTED
    outcome = Executor(progress=_cli_progress(args)).run(plan, None)
    if outcome.status != "ok":
        print("[%s] %s" % (outcome.finding_id, outcome.message))
        return EXIT_FIX_FAILED
    print("Created .venv. Select it as your interpreter in the editor.")
    return EXIT_OK


def cmd_report(args: argparse.Namespace) -> int:
    path = os.path.abspath(args.path)
    config = _config(args, find_project_root(path))
    report = _run_engine(args, path, False, config)
    redactor = Redactor()
    bundle = {
        "schema": "envlens.bundle/1",
        "versions": {
            "engine": __version__,
            "rulepack": report.rulepack_version,
            "python": sys.version.split()[0],
            "platform": sys.platform,
        },
        "config": {k: v for k, v in config.__dict__.items() if k != "warnings"},
        "report": report.to_dict(),
        "logs": list(_LOG_BUFFER),
        "timings": report.timings,
    }
    text = redactor.json(bundle)
    print(
        text
        if args.verbose
        else text[:4000] + ("\n… (truncated preview; full bundle saved)" if len(text) > 4000 else "")
    )
    if not _confirm(args, "Save this redacted bundle?"):
        print("Not saved.")
        return EXIT_FIX_ABORTED
    target = args.output or "envlens-report-%s.json" % datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    atomic_write(target, text + "\n")
    print("Saved %s" % target, file=sys.stderr)
    return EXIT_OK


def cmd_version(args: argparse.Namespace) -> int:
    info = {
        "engine": __version__,
        "rulepack": load_data("rulepack.json")["version"],
        "report_schema": REPORT_SCHEMA,
        "rulepack_schema": RULEPACK_SCHEMA,
        "protocol": PROTOCOL_VERSION,
        "host_python": sys.version.split()[0],
    }
    if (args.format or "text") == "json":
        sys.stdout.write(json.dumps(info, indent=2) + "\n")
    else:
        for k, v in info.items():
            print("%-16s %s" % (k, v))
    return EXIT_OK


# --- entry points ------------------------------------------------------------------------------


def _setup_logging(args: argparse.Namespace) -> None:
    level = logging.DEBUG if args.debug else logging.INFO if args.verbose else logging.WARNING
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("envlens: %(levelname)s %(message)s"))
    buffer = _BufferHandler()
    buffer.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    root = logging.getLogger("envlens")
    root.handlers[:] = [handler, buffer]
    root.setLevel(level)


def _write_crash_bundle(exc: BaseException) -> str:
    from .paths import user_state_dir

    path = os.path.join(user_state_dir(), "crash-%s.json" % time.strftime("%Y%m%d-%H%M%S"))
    try:
        atomic_write(
            path,
            Redactor().json(
                {
                    "engine": __version__,
                    "error": repr(exc),
                    "traceback": traceback.format_exc(),
                    "logs": list(_LOG_BUFFER),
                }
            ),
        )
    except OSError:
        return "(could not write bundle)"
    return path


def main(argv: Optional[Sequence[str]] = None) -> int:
    if sys.platform == "win32":
        for stream in (sys.stdout, sys.stderr):
            try:
                getattr(stream, "reconfigure")(encoding="utf-8", errors="replace")
            except (AttributeError, ValueError):
                pass
    parser = build_parser()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("--version", "-V"):
        argv = ["version"]
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return EXIT_OK if exc.code in (0, None) else EXIT_USAGE
    for key, value in _GLOBAL_DEFAULTS.items():
        if not hasattr(args, key):
            setattr(args, key, list(value) if isinstance(value, list) else value)
    if not args.command:
        parser.print_help()
        return EXIT_USAGE
    _setup_logging(args)
    try:
        return _dispatch(args)
    except (UsageError, ConfigError) as exc:
        print("envlens: error: %s" % exc, file=sys.stderr)
        return EXIT_USAGE
    except KeyboardInterrupt:
        print("\nInterrupted. Any completed fix steps stay applied; see the undo command above.", file=sys.stderr)
        return EXIT_INTERRUPTED
    except Exception as exc:  # noqa: BLE001 - §5.2 top level: EL999 + exit 6 + bundle
        bundle = _write_crash_bundle(exc)
        print(
            "envlens: [EL999] internal error: %s\nA redacted bug report was saved to %s" % (exc, bundle),
            file=sys.stderr,
        )
        if getattr(args, "debug", False):
            traceback.print_exc()
        return EXIT_INTERNAL


def _dispatch(args: argparse.Namespace) -> int:
    if args.command == "check":
        return cmd_fix(args) if args.fix else cmd_check(args)
    if args.command == "scan":
        return cmd_check(args, scan=True)
    if args.command == "serve":
        from .server import serve_stdio

        return serve_stdio()
    handlers = {
        "kernels": cmd_kernels,
        "envs": cmd_envs,
        "explain": cmd_explain,
        "fix": cmd_fix,
        "init": cmd_init,
        "demo": cmd_demo,
        "rules": cmd_rules,
        "report": cmd_report,
        "version": cmd_version,
    }
    return handlers[args.command](args)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
