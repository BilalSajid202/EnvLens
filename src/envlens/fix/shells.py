"""Shell-correct command rendering (FR-FIX-003, §9 injection).

EnvLens itself always runs argument arrays. These renderers exist only to show
copy-ready commands and to send a command to an editor terminal. Every
argument is quoted for the target shell so that paths and specifiers with
spaces, ``&``, ``$``, quotes, ``%``, ``(``, ``;`` or non-ASCII characters
reach the program unchanged.
"""

from __future__ import annotations

import os
import re
from typing import Dict, List

SHELLS = ("pwsh", "cmd", "posix", "fish")

_POSIX_SAFE = re.compile(r"^[A-Za-z0-9_@+:,./-]+$")
_PWSH_SAFE = re.compile(r"^[A-Za-z0-9_+:,./\\-]+$")
_CMD_SAFE = re.compile(r"^[A-Za-z0-9_+:,./\\-]+$")
# PowerShell treats these as single quotes too (U+2018..U+201B).
_PWSH_QUOTES = ("'", "‘", "’", "‚", "‛")


def quote_posix(arg: str) -> str:
    if arg and _POSIX_SAFE.match(arg):
        return arg
    return "'" + arg.replace("'", "'\\''") + "'"


def quote_fish(arg: str) -> str:
    if arg and _POSIX_SAFE.match(arg):
        return arg
    return "'" + arg.replace("\\", "\\\\").replace("'", "\\'") + "'"


def quote_pwsh(arg: str) -> str:
    if arg and _PWSH_SAFE.match(arg) and not arg.startswith("--%"):
        return arg
    out = arg
    for q in _PWSH_QUOTES:
        out = out.replace(q, q + q)
    return "'" + out + "'"


def quote_cmd(arg: str) -> str:
    """cmd.exe quoting. ``"`` cannot appear in Windows paths or package specs (rejected).

    ``%`` is expanded even inside quotes at the interactive prompt, so it is
    emitted outside the quotes as ``^%``. ``!`` is safe unless delayed
    expansion is on (off by default); it is escaped the same way.
    """
    if '"' in arg:
        raise ValueError("double quotes cannot be passed safely to cmd.exe: %r" % arg)
    if arg and _CMD_SAFE.match(arg):
        return arg
    pieces = re.split(r"([%!])", arg)
    out = []
    for piece in pieces:
        if piece in ("%", "!"):
            out.append("^" + piece)
        elif piece:
            out.append('"' + piece + '"')
    return "".join(out) or '""'


def render(argv: List[str], shell: str) -> str:
    if not argv:
        return ""
    if shell == "posix":
        return " ".join(quote_posix(a) for a in argv)
    if shell == "fish":
        return " ".join(quote_fish(a) for a in argv)
    if shell == "pwsh":
        # The call operator lets a quoted executable path run.
        return "& " + " ".join(quote_pwsh(a) if i else _pwsh_exe(a) for i, a in enumerate(argv))
    if shell == "cmd":
        exe = '"%s"' % argv[0] if "%" not in argv[0] and "!" not in argv[0] else quote_cmd(argv[0])
        return " ".join([exe] + [quote_cmd(a) for a in argv[1:]])
    raise ValueError("unknown shell %r" % shell)


def _pwsh_exe(exe: str) -> str:
    out = exe
    for q in _PWSH_QUOTES:
        out = out.replace(q, q + q)
    return "'" + out + "'"


def render_all(argv: List[str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for shell in SHELLS:
        try:
            out[shell] = render(argv, shell)
        except ValueError:
            out[shell] = ""
    return out


def detect_shell() -> str:
    """Best guess of the user's interactive shell for text output."""
    if os.name == "nt":
        if os.environ.get("PSModulePath") and not os.environ.get("PROMPT", "").startswith("$P$G"):
            return "pwsh"
        return "cmd" if os.environ.get("PROMPT") else "pwsh"
    shell = os.path.basename(os.environ.get("SHELL", ""))
    if shell == "fish":
        return "fish"
    return "posix"


# --- Parsers used by tests to prove round-tripping ----------------------------------------


def parse_posix(command: str) -> List[str]:
    import shlex

    return shlex.split(command, posix=True)


def parse_pwsh(command: str) -> List[str]:
    """Minimal PowerShell tokenizer for ``& 'exe' 'arg' bare`` produced by :func:`render`."""
    text = command[2:] if command.startswith("& ") else command
    args: List[str] = []
    i = 0
    while i < len(text):
        if text[i] == " ":
            i += 1
            continue
        if text[i] in _PWSH_QUOTES:
            i += 1
            buf = []
            while i < len(text):
                if text[i] in _PWSH_QUOTES:
                    if i + 1 < len(text) and text[i + 1] in _PWSH_QUOTES:
                        buf.append(text[i])
                        i += 2
                        continue
                    i += 1
                    break
                buf.append(text[i])
                i += 1
            args.append("".join(buf))
        else:
            j = text.find(" ", i)
            j = len(text) if j == -1 else j
            args.append(text[i:j])
            i = j
    return args


def parse_cmd(command: str) -> List[str]:
    """Minimal cmd.exe + MSVCRT argument parser for strings produced by :func:`render`."""
    args: List[str] = []
    buf: List[str] = []
    in_quotes = False
    i = 0
    started = False
    while i < len(command):
        ch = command[i]
        if ch == "^" and not in_quotes and i + 1 < len(command):
            buf.append(command[i + 1])
            started = True
            i += 2
            continue
        if ch == '"':
            in_quotes = not in_quotes
            started = True
        elif ch == " " and not in_quotes:
            if started:
                args.append("".join(buf))
                buf, started = [], False
        else:
            buf.append(ch)
            started = True
        i += 1
    if started:
        args.append("".join(buf))
    return args


def parse_fish(command: str) -> List[str]:
    args: List[str] = []
    i = 0
    while i < len(command):
        if command[i] == " ":
            i += 1
            continue
        buf: List[str] = []
        while i < len(command) and command[i] != " ":
            if command[i] == "'":
                i += 1
                while command[i] != "'":
                    if command[i] == "\\" and command[i + 1] in ("\\", "'"):
                        buf.append(command[i + 1])
                        i += 2
                        continue
                    buf.append(command[i])
                    i += 1
                i += 1
            else:
                buf.append(command[i])
                i += 1
        args.append("".join(buf))
    return args
