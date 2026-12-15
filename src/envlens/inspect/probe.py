"""Probe runner: start the target interpreter safely and collect facts (§3.2, §5.2).

The target runs as ``"<python>" -I -X utf8 -c <probe>`` with:

* an argument array (never a shell),
* a scrubbed environment (``PYTHON*`` and activation variables removed and
  passed to the probe as *data* on stdin instead),
* a neutral, private temporary working directory,
* a hard timeout that kills the whole process tree,
* an output cap of 20 MB.

Any failure is converted into an EL901–EL906 error and the caller falls back
to static mode (X-01, X-04, X-05, X-20, X-43).
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .._version import PROBE_SCHEMA

MAX_OUTPUT = 20 * 1024 * 1024
DEFAULT_TIMEOUT = 10.0

_KEEP_ENV = {
    "PATH",
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "COMSPEC",
    "TEMP",
    "TMP",
    "TMPDIR",
    "HOME",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "PROCESSOR_ARCHITECTURE",
    "PROCESSOR_ARCHITEW6432",
    "NUMBER_OF_PROCESSORS",
    "OS",
    "USERNAME",
    "USER",
    "LOGNAME",
    "HOMEDRIVE",
    "HOMEPATH",
    "XDG_DATA_HOME",
    "XDG_CONFIG_HOME",
}
#: Variables that change interpreter behaviour; captured as data for EL061/EL062/EL112/EL331.
_DATA_ENV_PREFIXES = ("PYTHON", "VIRTUAL_ENV", "CONDA_", "PIP_", "UV_", "PIPENV_", "POETRY_", "JUPYTER_")

_NTSTATUS = {
    0xC0000135: "STATUS_DLL_NOT_FOUND (a required DLL is missing)",
    0xC0000139: "STATUS_ENTRYPOINT_NOT_FOUND (DLL version mismatch)",
    0xC0000005: "STATUS_ACCESS_VIOLATION (crash)",
    0xC000007B: "STATUS_INVALID_IMAGE_FORMAT (32/64-bit mismatch)",
    0xC0000409: "STATUS_STACK_BUFFER_OVERRUN (crash)",
    0xC00000FD: "STATUS_STACK_OVERFLOW",
}


@dataclass
class ProbeResult:
    ok: bool
    facts: Dict[str, Any] = field(default_factory=dict)
    error_id: Optional[str] = None
    error: str = ""
    detail: str = ""
    warnings: List[str] = field(default_factory=list)
    duration_ms: float = 0.0


def probe_source() -> str:
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe_script.py")
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def data_env(environ: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    environ = dict(os.environ if environ is None else environ)
    return {k: v for k, v in environ.items() if k.upper().startswith(_DATA_ENV_PREFIXES)}


#: Without these, Windows interpreters can fail or hang at start-up (e.g. no SYSTEMROOT).
_OS_ESSENTIAL = {"SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE"}


def scrubbed_env(environ: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    # OS-essential variables always come from the real process environment; everything else
    # (notably PATH) from the caller's view of the environment.
    env = {k: v for k, v in os.environ.items() if k.upper() in _OS_ESSENTIAL}
    source = dict(os.environ if environ is None else environ)
    env.update({k: v for k, v in source.items() if k.upper() in _KEEP_ENV})
    env["PYTHONIOENCODING"] = "utf-8"  # ignored under -I; harmless for 2.7 (-E not used there)
    env["PYTHONUTF8"] = "1"
    return env


def decode_exit_code(code: int) -> str:
    unsigned = code & 0xFFFFFFFF
    if unsigned in _NTSTATUS:
        return "0x%08X %s" % (unsigned, _NTSTATUS[unsigned])
    if code < 0:
        try:
            return "killed by signal %s" % signal.Signals(-code).name
        except (ValueError, AttributeError):
            return "killed by signal %d" % -code
    if code == 9009:
        return "exit code 9009 (command not found / Microsoft Store alias)"
    return "exit code %d" % code


def _kill_tree(proc: "subprocess.Popen[bytes]") -> None:
    try:
        if sys.platform == "win32":
            taskkill = shutil.which("taskkill")
            if taskkill:
                subprocess.run(  # noqa: S603 - argument array, fixed executable
                    [taskkill, "/F", "/T", "/PID", str(proc.pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=5,
                    check=False,
                )
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


def build_argv(python: str, source: str, isolated: bool = True) -> List[str]:
    if isolated:
        return [python, "-I", "-X", "utf8", "-c", source]
    # Python 2.7 / 3.3 do not know -I or -X utf8.
    return [python, "-E", "-s", "-c", source]


def run_process(
    argv: List[str], stdin: bytes, timeout: float, cwd: str, env: Dict[str, str]
) -> "tuple[int, bytes, bytes, bool]":
    """Run ``argv`` with limits. Returns (returncode, stdout, stderr, timed_out)."""
    kwargs: Dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(  # noqa: S603 - argument array, no shell (NFR-SEC-002)
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        env=env,
        **kwargs,
    )
    try:
        out, err = proc.communicate(stdin, timeout=timeout)
        return proc.returncode, out, err, False
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            out, err = proc.communicate(timeout=5)
        except (subprocess.TimeoutExpired, ValueError):
            out, err = b"", b""
        return proc.returncode if proc.returncode is not None else -9, out, err, True


def run_probe(
    python: str,
    timeout: float = DEFAULT_TIMEOUT,
    environ: Optional[Dict[str, str]] = None,
    argv_override: Optional[List[str]] = None,
) -> ProbeResult:
    """Run the probe inside ``python``. ``argv_override`` exists for fault-injection tests."""
    import time

    start = time.perf_counter()
    source = probe_source()
    request = json.dumps({"env": data_env(environ)}).encode("utf-8")
    workdir = tempfile.mkdtemp(prefix="envlens-probe-")
    try:
        os.chmod(workdir, 0o700)
    except OSError:
        pass
    result: ProbeResult
    try:
        argv = argv_override or build_argv(python, source)
        result = _attempt(argv, request, timeout, workdir, scrubbed_env(environ))
        if not result.ok and argv_override is None and result.error_id == "EL903" and "Unknown option" in result.detail:
            # X-06: very old interpreters (2.7) do not understand -I / -X.
            result = _attempt(
                build_argv(python, source, isolated=False), request, timeout, workdir, scrubbed_env(environ)
            )
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    result.duration_ms = (time.perf_counter() - start) * 1000
    return result


def _attempt(argv: List[str], request: bytes, timeout: float, cwd: str, env: Dict[str, str]) -> ProbeResult:
    try:
        code, out, err, timed_out = run_process(argv, request, timeout, cwd, env)
    except FileNotFoundError as exc:
        return ProbeResult(False, error_id="EL901", error="interpreter not found", detail=str(exc))
    except PermissionError as exc:
        return ProbeResult(False, error_id="EL901", error="permission denied", detail=str(exc))
    except OSError as exc:
        return ProbeResult(False, error_id="EL901", error="could not start interpreter", detail=str(exc))
    stderr_text = err.decode("utf-8", errors="replace")[-4000:]
    if timed_out:
        return ProbeResult(False, error_id="EL902", error="timed out after %gs" % timeout, detail=stderr_text)
    if code != 0:
        return ProbeResult(False, error_id="EL903", error=decode_exit_code(code), detail=stderr_text)
    if len(out) > MAX_OUTPUT:
        return ProbeResult(False, error_id="EL906", error="probe output larger than 20 MB")
    text = out.decode("utf-8", errors="replace")
    warnings = []
    if "�" in text:
        warnings.append("EL905")
    try:
        facts = json.loads(text)
    except ValueError as exc:
        return ProbeResult(
            False,
            error_id="EL906",
            error="probe output is not valid JSON",
            detail="%s; first bytes: %r" % (exc, text[:200]),
        )
    if not isinstance(facts, dict) or facts.get("schema") != PROBE_SCHEMA:
        return ProbeResult(
            False,
            error_id="EL906",
            error="unexpected probe schema",
            detail=str(facts.get("schema") if isinstance(facts, dict) else type(facts)),
        )
    return ProbeResult(True, facts=facts, warnings=warnings)
