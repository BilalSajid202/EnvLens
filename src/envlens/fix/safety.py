"""Fix safety primitives: snapshots (FR-FIX-006), locks (FR-FIX-007), running-process
detection (FR-FIX-008) and failure classification (FR-FIX-010)."""

from __future__ import annotations

import datetime
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional

from ..models import Interpreter
from ..paths import atomic_write, ensure_private_dir, real, user_state_dir

SNAPSHOT_MAX_AGE_DAYS = 30
SNAPSHOT_MAX_COUNT = 20
LOCK_STALE_SECONDS = 600
LOCK_WAIT_SECONDS = 30


def env_key(prefix: str) -> str:
    return hashlib.sha256(real(prefix).encode("utf-8")).hexdigest()[:16]


def state_writable(state_dir: Optional[str] = None) -> bool:
    return ensure_private_dir(state_dir or user_state_dir())


# --- Snapshots -------------------------------------------------------------------------------


def write_snapshot(interp: Interpreter, state_dir: Optional[str] = None) -> str:
    base = os.path.join(state_dir or user_state_dir(), "snapshots", env_key(interp.prefix))
    if not ensure_private_dir(base):
        raise OSError("snapshot directory not writable: %s" % base)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = os.path.join(base, "envlens-snapshot-%s.json" % stamp)
    dists = sorted(interp.distributions, key=lambda d: d.normalized)
    freeze = ["%s==%s" % (d.name, d.version) for d in dists if not d.editable]
    data = {
        "schema": "envlens.snapshot/1",
        "created": stamp,
        "interpreter": interp.path,
        "prefix": interp.prefix,
        "version": interp.version,
        "distributions": [d.to_dict() for d in dists],
        "freeze": freeze,
    }
    atomic_write(path, json.dumps(data, indent=1))
    prune_snapshots(base)
    return path


def prune_snapshots(directory: str) -> None:
    files = sorted(glob.glob(os.path.join(directory, "envlens-snapshot-*.json")))
    cutoff = time.time() - SNAPSHOT_MAX_AGE_DAYS * 86400
    keep = files[-SNAPSHOT_MAX_COUNT:]
    for path in files:
        try:
            if path not in keep or os.path.getmtime(path) < cutoff:
                os.unlink(path)
        except OSError:
            pass


def undo_from_snapshot(snapshot_path: str) -> List[str]:
    with open(snapshot_path, encoding="utf-8") as fh:
        data = json.load(fh)
    return [data["interpreter"], "-m", "pip", "install"] + list(data["freeze"])


# --- Locks ----------------------------------------------------------------------------------


class LockBusy(RuntimeError):
    pass


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            import ctypes

            windll: Any = getattr(ctypes, "windll")

            handle = windll.kernel32.OpenProcess(0x1000, False, pid)
            if handle:
                windll.kernel32.CloseHandle(handle)
                return True
            return False
        except (OSError, AttributeError):
            return True
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


class EnvLock:
    """Advisory per-environment lock file (exclusive create)."""

    def __init__(self, prefix: str, state_dir: Optional[str] = None, wait: float = LOCK_WAIT_SECONDS) -> None:
        self.dir = os.path.join(state_dir or user_state_dir(), "locks")
        self.path = os.path.join(self.dir, env_key(prefix) + ".lock")
        self.wait = wait
        self.held = False

    def _stale(self) -> bool:
        try:
            with open(self.path, encoding="utf-8") as fh:
                info = json.load(fh)
        except (OSError, ValueError):
            return True
        too_old = time.time() - float(info.get("time", 0)) > LOCK_STALE_SECONDS
        return too_old or not _pid_alive(int(info.get("pid", 0)))

    def acquire(self) -> None:
        ensure_private_dir(self.dir)
        deadline = time.monotonic() + self.wait
        while True:
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump({"pid": os.getpid(), "time": time.time()}, fh)
                self.held = True
                return
            except FileExistsError:
                if self._stale():
                    try:
                        os.unlink(self.path)
                    except OSError:
                        pass
                    continue
                if time.monotonic() >= deadline:
                    raise LockBusy("another EnvLens fix holds %s" % self.path) from None
                time.sleep(0.5)

    def release(self) -> None:
        if self.held:
            try:
                os.unlink(self.path)
            except OSError:
                pass
            self.held = False

    def __enter__(self) -> "EnvLock":
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


# --- Running processes (best effort) ----------------------------------------------------------


def processes_using(python: str) -> List[int]:
    """PIDs of other processes running ``python`` (FR-FIX-008). Best effort; [] if unknown."""
    target = real(python)
    me = os.getpid()
    pids: List[int] = []
    try:
        if sys.platform.startswith("linux"):
            for entry in os.listdir("/proc"):
                if entry.isdigit() and int(entry) != me:
                    try:
                        if real(os.readlink("/proc/%s/exe" % entry)) == target:
                            pids.append(int(entry))
                    except OSError:
                        continue
        elif sys.platform == "win32":
            ps = [
                os.path.join(
                    os.environ.get("SYSTEMROOT", r"C:\Windows"),
                    "System32",
                    "WindowsPowerShell",
                    "v1.0",
                    "powershell.exe",
                ),
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                'Get-Process | Where-Object { $_.Path } | ForEach-Object { "$($_.Id)`t$($_.Path)" }',
            ]
            out = subprocess.run(ps, capture_output=True, timeout=8, check=False).stdout  # noqa: S603
            for line in out.decode("utf-8", "replace").splitlines():
                pid, _, path = line.partition("\t")
                if pid.strip().isdigit() and int(pid) != me and real(path.strip()) == target:
                    pids.append(int(pid))
        else:
            out = subprocess.run(
                ["ps", "-axo", "pid=,comm="],
                capture_output=True,
                timeout=5,  # noqa: S603,S607
                check=False,
            ).stdout
            for line in out.decode("utf-8", "replace").splitlines():
                parts = line.strip().split(None, 1)
                if len(parts) == 2 and parts[0].isdigit() and int(parts[0]) != me and real(parts[1]) == target:
                    pids.append(int(parts[0]))
    except (OSError, subprocess.SubprocessError):
        return []
    return pids


# --- Failure classification --------------------------------------------------------------------

_CLASSES = [
    (
        "EL935",
        "disk full",
        re.compile(r"No space left on device|ERROR_DISK_FULL|There is not enough space|ENOSPC", re.I),
    ),
    (
        "EL934",
        "file lock",
        re.compile(r"WinError 32|WinError 5\b|being used by another process|Access is denied.*\.(pyd|dll)", re.I),
    ),
    ("EL933", "permission", re.compile(r"Permission denied|Errno 13|EACCES|Access is denied", re.I)),
    (
        "EL936",
        "network",
        re.compile(
            r"Could not fetch URL|ConnectionError|Max retries exceeded|Temporary failure in name resolution|"
            r"ProxyError|SSLError|Network is unreachable|getaddrinfo failed|No route to host",
            re.I,
        ),
    ),
    (
        "EL937",
        "resolver conflict",
        re.compile(
            r"ResolutionImpossible|conflicting dependencies|No solution found|"
            r"Cannot install .* because these package versions have conflicting",
            re.I,
        ),
    ),
    (
        "EL938",
        "build failure",
        re.compile(
            r"Failed building wheel|error: subprocess-exited-with-error|"
            r"Building wheel for .* did not run successfully|Microsoft Visual C\+\+ .* is required",
            re.I,
        ),
    ),
]


def classify_failure(output: str) -> "tuple[str, str]":
    for fid, label, pattern in _CLASSES:
        if pattern.search(output):
            return fid, label
    return "EL930", "command failed"


def tail(text: str, lines: int = 40) -> str:
    return "\n".join(text.splitlines()[-lines:])


def summarize_env(interp: Interpreter) -> Dict[str, str]:
    return {d.normalized: d.version for d in interp.distributions}
