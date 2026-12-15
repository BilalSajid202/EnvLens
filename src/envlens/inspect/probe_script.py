# -*- coding: utf-8 -*-
"""EnvLens probe — runs INSIDE the target interpreter.

Constraints (C-02, FR-INSP-001..003):
* Syntax must parse on Python 2.7 and 3.4+ (no f-strings, annotations, walrus).
* Imports only the standard library; never imports a third-party module.
* Each fact group is computed in its own try/except: one failure never hides others.
* Output is a single JSON document, written as UTF-8 bytes.

The host also imports this module to reuse ``scan_distributions`` and
``scan_importable`` for static mode, so these helpers must stay side-effect free.
"""
from __future__ import print_function

import json
import os
import re
import sys

PROBE_SCHEMA = "envlens.probe/1"
_STDLIB_MARKERS = ("site-packages", "dist-packages")
_RECORD_SKIP = re.compile(r"(\.dist-info|\.egg-info|__pycache__|\.data)[/\\]|^\.\.[/\\]|^[/\\]")
_EDITABLE_FINDER = re.compile(r"^__editable___(.+)_finder\.py$")
_MAPPING_KEY = re.compile(r"['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]\s*:")


def _text(value):
    try:
        if isinstance(value, bytes):
            return value.decode("utf-8", "replace")
    except NameError:  # pragma: no cover
        pass
    return value


def _read(path, limit=4 * 1024 * 1024, headers_only=False):
    """Read a text file, capped at ``limit``. ``read(n)`` allocates ``n`` bytes up front, so we
    ask for the real size (huge per-file cost on Windows otherwise). With ``headers_only``,
    stop at the first blank line (RFC 822 metadata headers)."""
    handle = open(path, "rb")
    try:
        size = min(os.fstat(handle.fileno()).st_size, limit)
        if headers_only and size > 16384:
            chunks = []
            read = 0
            while read < size:
                chunk = handle.read(16384)
                if not chunk:
                    break
                chunks.append(chunk)
                read += len(chunk)
                if b"\n\n" in chunk or b"\r\n\r\n" in chunk:
                    break
            data = b"".join(chunks)
        else:
            data = handle.read(size)
    finally:
        handle.close()
    return data.decode("utf-8", "replace")


def _canon(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def _parse_headers(text):
    """Parse RFC 822 style metadata headers (stop at the first blank line)."""
    headers = {}
    last = None
    for line in text.splitlines():
        if not line.strip():
            break
        if line[:1] in (" ", "\t") and last:
            headers[last][-1] += " " + line.strip()
            continue
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        last = key.strip().lower()
        headers.setdefault(last, []).append(value.strip())
    return headers


def _top_level_from_record(record_text):
    names = set()
    for row in record_text.splitlines():
        path = row.split(",", 1)[0].strip().strip('"')
        if not path or _RECORD_SKIP.search(path):
            continue
        first = re.split(r"[/\\]", path, 1)[0]
        if first.endswith(".py"):
            first = first[:-3]
        elif "/" not in path and "\\" not in path:
            # A top-level extension module such as foo.cpython-312-x86_64-linux-gnu.so
            if first.endswith((".so", ".pyd")):
                first = first.split(".", 1)[0]
            else:
                continue
        if first and re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", first):
            names.add(first)
    return sorted(names)


def read_distribution(meta_dir):
    """Read one *.dist-info or *.egg-info directory. Raises on unreadable metadata."""
    base = os.path.basename(meta_dir)
    is_egg = base.endswith(".egg-info")
    meta_file = os.path.join(meta_dir, "PKG-INFO" if is_egg else "METADATA")
    if is_egg and os.path.isfile(meta_dir):
        meta_file = meta_dir  # legacy single-file egg-info
    headers = _parse_headers(_read(meta_file, headers_only=True))
    name = (headers.get("name") or [""])[0]
    version = (headers.get("version") or [""])[0]
    if not name or not version:
        raise ValueError("METADATA missing Name or Version")
    requires = list(headers.get("requires-dist") or [])
    if is_egg and os.path.isdir(meta_dir):
        req_txt = os.path.join(meta_dir, "requires.txt")
        if os.path.isfile(req_txt):
            section = ""
            for line in _read(req_txt).splitlines():
                line = line.strip()
                if not line:
                    continue
                if line.startswith("["):
                    section = line.strip("[]")
                    continue
                if not section:
                    requires.append(line)
    top_level = []
    tl = os.path.join(meta_dir, "top_level.txt")
    if os.path.isdir(meta_dir) and os.path.isfile(tl):
        top_level = sorted(set(x.strip() for x in _read(tl).splitlines() if x.strip()))
    elif os.path.isdir(meta_dir) and os.path.isfile(os.path.join(meta_dir, "RECORD")):
        top_level = _top_level_from_record(_read(os.path.join(meta_dir, "RECORD")))
    installer = ""
    inst = os.path.join(meta_dir, "INSTALLER")
    if os.path.isdir(meta_dir) and os.path.isfile(inst):
        installer = _read(inst).strip()
    editable = False
    direct = os.path.join(meta_dir, "direct_url.json")
    if os.path.isdir(meta_dir) and os.path.isfile(direct):
        try:
            info = json.loads(_read(direct))
            editable = bool((info.get("dir_info") or {}).get("editable"))
        except ValueError:
            pass
    return {
        "name": name,
        "version": version,
        "normalized": _canon(name),
        "location": os.path.dirname(meta_dir),
        "installer": installer,
        "requires": requires,
        "top_level": top_level,
        "editable": editable,
        "metadata_dir": meta_dir,
    }


def scan_distributions(dirs):
    """Return (distributions, errors) for metadata dirs found directly in ``dirs``."""
    dists = []
    errors = []
    seen_dirs = set()
    for directory in dirs:
        try:
            real = os.path.realpath(directory)
            if real in seen_dirs or not os.path.isdir(directory):
                continue
            seen_dirs.add(real)
            entries = sorted(os.listdir(directory))
        except OSError as exc:
            errors.append({"path": directory, "error": str(exc)})
            continue
        for entry in entries:
            if not (entry.endswith(".dist-info") or entry.endswith(".egg-info")):
                continue
            path = os.path.join(directory, entry)
            try:
                dists.append(read_distribution(path))
            except Exception as exc:  # noqa: BLE001 - errors are data here
                errors.append({"path": path, "error": "%s: %s" % (type(exc).__name__, exc)})
    return dists, errors


def scan_importable(dirs):
    """Top-level importable module names found in ``dirs`` (files, packages, extensions)."""
    names = set()
    for directory in dirs:
        try:
            if not os.path.isdir(directory):
                continue
            entries = os.listdir(directory)
        except OSError:
            continue
        for entry in entries:
            path = os.path.join(directory, entry)
            if entry.endswith(".py"):
                finder = _EDITABLE_FINDER.match(entry)
                if finder:
                    try:
                        for key in _MAPPING_KEY.findall(_read(path, 256 * 1024)):
                            names.add(key)
                    except (IOError, OSError):
                        pass
                    continue
                names.add(entry[:-3])
            elif entry.endswith((".so", ".pyd")):
                names.add(entry.split(".", 1)[0])
            elif "." not in entry and os.path.isdir(path):
                names.add(entry)  # package or namespace package
    return sorted(n for n in names if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", n))


def _is_stdlib_dir(entry, stdlib_dirs):
    norm = os.path.normcase(os.path.realpath(entry))
    if entry.endswith(".zip"):
        return True
    for root in (sys.prefix, getattr(sys, "base_prefix", sys.prefix), getattr(sys, "exec_prefix", "")):
        if root and norm == os.path.normcase(os.path.realpath(root)):
            return True
    for marker in _STDLIB_MARKERS:
        if marker in norm:
            return False
    for std in stdlib_dirs:
        if std and norm.startswith(os.path.normcase(os.path.realpath(std))):
            return True
    return os.path.basename(norm) in ("dlls", "lib-dynload")


def _group_interpreter(facts):
    import platform
    import struct

    impl = getattr(sys, "implementation", None)
    info = sys.version_info
    facts["implementation"] = impl.name if impl else platform.python_implementation().lower()
    facts["version"] = "%d.%d.%d" % (info[0], info[1], info[2])
    facts["version_info"] = [info[0], info[1], info[2], str(info[3]), info[4]]
    facts["executable"] = sys.executable
    facts["prefix"] = sys.prefix
    facts["base_prefix"] = getattr(sys, "base_prefix", getattr(sys, "real_prefix", sys.prefix))
    facts["in_venv"] = facts["prefix"] != facts["base_prefix"] or hasattr(sys, "real_prefix")
    facts["platform"] = sys.platform
    facts["machine"] = platform.machine()
    facts["pointer_bits"] = struct.calcsize("P") * 8
    facts["filesystem_encoding"] = sys.getfilesystemencoding()
    facts["is_conda"] = os.path.isdir(os.path.join(sys.prefix, "conda-meta"))


def _group_markers(facts):
    import platform

    impl = getattr(sys, "implementation", None)
    if impl is not None:
        iv = impl.version
        impl_version = "%d.%d.%d" % (iv[0], iv[1], iv[2])
        if iv[3] != "final":
            impl_version += iv[3][0] + str(iv[4])
        impl_name = impl.name
    else:
        impl_version = "0"
        impl_name = ""
    facts["markers"] = {
        "implementation_name": impl_name,
        "implementation_version": impl_version,
        "os_name": os.name,
        "platform_machine": platform.machine(),
        "platform_release": platform.release(),
        "platform_system": platform.system(),
        "platform_version": platform.version(),
        "python_full_version": platform.python_version(),
        "platform_python_implementation": platform.python_implementation(),
        "python_version": ".".join(platform.python_version_tuple()[:2]),
        "sys_platform": sys.platform,
    }


def _group_paths(facts):
    import sysconfig

    paths = sysconfig.get_paths()
    facts["sysconfig_paths"] = dict((k, paths.get(k, "")) for k in ("stdlib", "platstdlib", "purelib", "platlib", "scripts", "data"))
    facts["platform_tag"] = sysconfig.get_platform()
    facts["sys_path"] = [p for p in sys.path if p]
    stdlib_dirs = [paths.get("stdlib", ""), paths.get("platstdlib", "")]
    facts["stdlib_dirs"] = [d for d in stdlib_dirs if d]
    facts["site_dirs"] = [p for p in sys.path if p and os.path.isdir(p) and not _is_stdlib_dir(p, stdlib_dirs)]
    marker = os.path.join(paths.get("stdlib", ""), "EXTERNALLY-MANAGED")
    facts["externally_managed"] = bool(paths.get("stdlib")) and os.path.isfile(marker) and not facts.get("in_venv")
    purelib = paths.get("purelib", "")
    facts["purelib_writable"] = bool(purelib) and os.path.isdir(purelib) and os.access(purelib, os.W_OK)


def _group_site(facts):
    import site

    getter = getattr(site, "getusersitepackages", None)
    facts["user_site"] = getter() if getter else ""
    facts["user_site_enabled_now"] = bool(getattr(site, "ENABLE_USER_SITE", False))
    cfg = os.path.join(sys.prefix, "pyvenv.cfg")
    include_system = False
    if os.path.isfile(cfg):
        for line in _read(cfg).splitlines():
            if line.split("=", 1)[0].strip().lower() == "include-system-site-packages":
                include_system = line.split("=", 1)[1].strip().lower() == "true"
    facts["include_system_site_packages"] = include_system
    in_isolated_venv = facts.get("in_venv") and not include_system
    facts["user_site_would_be_enabled"] = not in_isolated_venv


def _group_distributions(facts):
    dists, errors = scan_distributions(facts.get("site_dirs") or [])
    facts["distributions"] = dists
    facts["distribution_errors"] = errors


def _group_importable(facts):
    facts["importable"] = scan_importable(facts.get("site_dirs") or [])


def _group_pip(facts):
    pip = None
    for dist in facts.get("distributions") or []:
        if dist["normalized"] == "pip":
            pip = dist
            break
    facts["pip_version"] = pip["version"] if pip else ""
    if pip is None:
        facts["pip_status"] = "missing"
        return
    required = [("pip", "__init__.py"), ("pip", "_internal", "__init__.py"), ("pip", "_internal", "cli", "main.py")]
    missing = [os.path.join(*parts) for parts in required if not os.path.isfile(os.path.join(pip["location"], *parts))]
    facts["pip_status"] = "broken" if missing else "ok"
    facts["pip_missing_files"] = missing


def _group_stdlib(facts):
    names = getattr(sys, "stdlib_module_names", None)
    facts["stdlib_module_names"] = sorted(names) if names else []
    facts["builtin_module_names"] = sorted(sys.builtin_module_names)


GROUPS = (
    ("interpreter", _group_interpreter),
    ("markers", _group_markers),
    ("paths", _group_paths),
    ("site", _group_site),
    ("distributions", _group_distributions),
    ("importable", _group_importable),
    ("pip", _group_pip),
    ("stdlib", _group_stdlib),
)


def collect(parent_env=None):
    facts = {"schema": PROBE_SCHEMA, "errors": {}}
    for name, func in GROUPS:
        try:
            func(facts)
        except Exception as exc:  # noqa: BLE001 - FR §5.2: errors are data
            facts["errors"][name] = {"type": type(exc).__name__, "message": str(exc)}
    facts["parent_env"] = parent_env or {}
    return facts


def _read_stdin_json():
    try:
        raw = sys.stdin.read()
        return json.loads(raw) if raw and raw.strip() else {}
    except Exception:  # noqa: BLE001
        return {}


def main():
    request = _read_stdin_json()
    facts = collect(request.get("env") if isinstance(request, dict) else None)
    payload = json.dumps(facts, sort_keys=True)
    if not isinstance(payload, bytes):
        payload = payload.encode("utf-8")
    out = getattr(sys.stdout, "buffer", sys.stdout)
    out.write(payload)
    out.flush()


if __name__ == "__main__":
    main()
