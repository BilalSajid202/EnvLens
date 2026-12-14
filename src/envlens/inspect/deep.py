"""Deep mode (FR-INSP-005): opt-in test imports of compiled packages.

Each package is imported in its own subprocess with ``-I``, a neutral cwd and
a 20 s timeout. This is the *only* place EnvLens executes third-party code,
and only when the user enabled it (C-04, NFR-SEC-001).
"""

from __future__ import annotations

import shutil
import tempfile
from dataclasses import dataclass
from typing import List

from .probe import run_process, scrubbed_env

DEFAULT_PACKAGES = ["numpy", "pandas", "scipy", "torch", "tensorflow", "cv2", "matplotlib"]
DEEP_TIMEOUT = 20.0

_IMPORT_SNIPPET = (
    "import sys, traceback\n"
    "try:\n"
    "    __import__(sys.argv[1])\n"
    "except BaseException as exc:\n"
    "    lines = [l for l in str(exc).splitlines() if l.strip()]\n"
    "    sys.stdout.write(type(exc).__name__ + ': ' + (lines[0] if lines else ''))\n"
    "    sys.exit(3)\n"
)


@dataclass
class DeepResult:
    module: str
    ok: bool
    error_type: str = ""
    message: str = ""


def test_imports(python: str, modules: List[str], timeout: float = DEEP_TIMEOUT) -> List[DeepResult]:
    results: List[DeepResult] = []
    workdir = tempfile.mkdtemp(prefix="envlens-deep-")
    try:
        for module in modules:
            argv = [python, "-I", "-c", _IMPORT_SNIPPET, module]
            try:
                code, out, err, timed_out = run_process(argv, b"", timeout, workdir, scrubbed_env())
            except OSError as exc:
                results.append(DeepResult(module, False, "OSError", str(exc)))
                continue
            if timed_out:
                results.append(DeepResult(module, False, "Timeout", "import took longer than %gs" % timeout))
            elif code == 0:
                results.append(DeepResult(module, True))
            else:
                text = out.decode("utf-8", "replace").strip() or err.decode("utf-8", "replace").strip()
                etype, _, msg = text.partition(": ")
                results.append(DeepResult(module, False, etype or "Error", msg or text[-300:]))
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    return results
