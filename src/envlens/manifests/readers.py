"""Readers for every supported manifest and lock format (FR-MAN-001..007, FR-PY-006).

Every reader is defensive: malformed input becomes a :class:`ManifestIssue`
(EL392/EL393) and never an exception that escapes (§5.1 #4).
"""

from __future__ import annotations

import configparser
import os
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from ..models import Location
from ..versioning import InvalidRequirement, canonicalize_name, parse_requirement, poetry_to_pep440
from . import toml
from .model import LockFile, Manifest, ManifestIssue

MAX_MANIFEST_BYTES = 5 * 1024 * 1024
MAX_INCLUDE_DEPTH = 10


def _read_text(path: str) -> str:
    if os.path.getsize(path) > MAX_MANIFEST_BYTES:
        raise ValueError("file larger than 5 MB")
    with open(path, "rb") as fh:
        return fh.read().decode("utf-8-sig", errors="replace")


def _issue(fid: str, path: str, message: str, line: int = 1, col: int = 0) -> ManifestIssue:
    return ManifestIssue(fid, message, Location(file=path, line=max(1, line), column=max(0, col)))


# --- requirements*.txt ----------------------------------------------------------------

_OPTION_ARG = re.compile(r"^(-r|--requirement|-c|--constraint)\s*=?\s*(.+)$")
_KNOWN_OPTIONS = (
    "-i",
    "--index-url",
    "--extra-index-url",
    "-f",
    "--find-links",
    "--no-index",
    "--pre",
    "--prefer-binary",
    "--only-binary",
    "--no-binary",
    "--trusted-host",
    "--hash",
    "--require-hashes",
    "--use-feature",
    "--config-settings",
)


def read_requirements(path: str, group: str = "main") -> Manifest:
    manifest = Manifest(path=path, kind="requirements")
    _read_requirements_into(manifest, path, group, depth=0, stack=[])
    return manifest


def _logical_lines(text: str) -> List[Tuple[int, str]]:
    """Join backslash continuations; strip comments; keep first physical line number."""
    out: List[Tuple[int, str]] = []
    buf = ""
    start = 0
    for number, raw in enumerate(text.splitlines(), start=1):
        if not buf:
            start = number
        line = raw
        if line.endswith("\\"):
            buf += line[:-1] + " "
            continue
        buf += line
        stripped = re.sub(r"(^|\s)#.*$", "", buf).strip()
        if stripped:
            out.append((start, stripped))
        buf = ""
    if buf.strip():
        out.append((start, buf.strip()))
    return out


def _read_requirements_into(manifest: Manifest, path: str, group: str, depth: int, stack: List[str]) -> None:
    real = os.path.realpath(path)
    if real in stack or depth > MAX_INCLUDE_DEPTH:
        manifest.issues.append(_issue("EL392", path, "include cycle or depth > 10 at %s" % path))
        return
    try:
        text = _read_text(path)
    except (OSError, ValueError) as exc:
        manifest.issues.append(_issue("EL393", path, "cannot read %s: %s" % (path, exc)))
        return
    base = os.path.dirname(path)
    for line_no, line in _logical_lines(text):
        include = _OPTION_ARG.match(line)
        if include:
            target = os.path.join(base, include.group(2).strip())
            is_constraint = include.group(1) in ("-c", "--constraint")
            if is_constraint:
                continue  # constraints restrict versions, they do not declare deps
            _read_requirements_into(manifest, target, group, depth + 1, stack + [real])
            continue
        editable = False
        if line.startswith(("-e ", "--editable")):
            editable = True
            line = re.sub(r"^(-e|--editable)\s*=?\s*", "", line)
        elif line.startswith("-"):
            if line.split()[0].split("=")[0] not in _KNOWN_OPTIONS:
                manifest.issues.append(_issue("EL393", path, "unknown option ignored: %s" % line.split()[0], line_no))
            continue
        line = re.sub(r"\s--hash[= ]\S+", "", line).strip()
        req = _requirement_from_line(line, path, line_no, group)
        if req is None:
            if not editable:
                manifest.issues.append(_issue("EL393", path, "cannot parse requirement %r" % line, line_no))
            continue
        req.editable = editable
        manifest.requirements.append(req)


def _requirement_from_line(line: str, path: str, line_no: int, group: str) -> Optional[Any]:
    try:
        return parse_requirement(line, source=path, line=line_no, group=group)
    except InvalidRequirement:
        pass
    # Bare URL / path with #egg=name
    egg = re.search(r"#egg=([A-Za-z0-9][A-Za-z0-9._-]*)", line)
    if egg:
        try:
            return parse_requirement(egg.group(1), source=path, line=line_no, group=group)
        except InvalidRequirement:
            return None
    return None


# --- pyproject.toml ---------------------------------------------------------------------


def _line_of(text: str, needle: str) -> int:
    idx = text.find(needle)
    return text.count("\n", 0, idx) + 1 if idx >= 0 else 1


def read_pyproject(path: str) -> Manifest:
    manifest = Manifest(path=path, kind="pyproject")
    try:
        data, text = toml.load_file(path, MAX_MANIFEST_BYTES)
    except toml.TOMLDecodeError as exc:
        manifest.issues.append(_issue("EL393", path, "invalid TOML: %s" % exc.msg, exc.lineno, exc.colno))
        return manifest
    except OSError as exc:
        manifest.issues.append(_issue("EL393", path, "cannot read: %s" % exc))
        return manifest

    project: Dict[str, Any] = data["project"] if isinstance(data.get("project"), dict) else {}
    tool: Dict[str, Any] = data["tool"] if isinstance(data.get("tool"), dict) else {}
    manifest.project_name = str(project.get("name", "")) if project else ""
    manifest.requires_python = str(project.get("requires-python", "")) if project else ""
    manifest.tool_config = tool
    for name in ("poetry", "pdm", "hatch", "uv", "pixi", "flit", "setuptools"):
        if name in tool:
            manifest.managers.append(name)

    for spec, group in _pep621_specs(project, data):
        try:
            manifest.requirements.append(parse_requirement(spec, source=path, line=_line_of(text, spec), group=group))
        except InvalidRequirement as exc:
            manifest.issues.append(_issue("EL393", path, str(exc), _line_of(text, spec)))
    poetry = tool.get("poetry") if isinstance(tool.get("poetry"), dict) else None
    if poetry is not None:
        _read_poetry(manifest, poetry, text)
    return manifest


def _pep621_specs(project: Dict[str, Any], data: Dict[str, Any]) -> List[Tuple[str, str]]:
    """(spec, group) pairs from [project] dependencies, optional-dependencies and PEP 735 groups."""
    out: List[Tuple[str, str]] = [(s, "main") for s in project.get("dependencies", []) or []]
    optional = project.get("optional-dependencies", {}) or {}
    if isinstance(optional, dict):
        out += [(s, "extra:" + str(extra)) for extra, specs in optional.items() for s in specs or []]
    groups = data.get("dependency-groups", {}) or {}
    if isinstance(groups, dict):  # include-group tables are skipped
        out += [(s, "group:" + str(name)) for name, specs in groups.items() for s in specs or []]
    return [(s, g) for s, g in out if isinstance(s, str)]


def _read_poetry(manifest: Manifest, poetry: Dict[str, Any], text: str) -> None:
    if not manifest.project_name:
        manifest.project_name = str(poetry.get("name", ""))
    sections: List[Tuple[str, Any]] = [("main", poetry.get("dependencies", {}))]
    sections.append(("group:dev", poetry.get("dev-dependencies", {})))
    for group_name, group in (poetry.get("group", {}) or {}).items():
        if isinstance(group, dict):
            sections.append(("group:" + group_name, group.get("dependencies", {})))
    for group, deps in sections:
        if not isinstance(deps, dict):
            continue
        for name, constraint in deps.items():
            if name.lower() == "python":
                if group == "main" and not manifest.requires_python and isinstance(constraint, str):
                    manifest.requires_python = poetry_to_pep440(constraint)
                continue
            spec, marker, optional = _poetry_constraint(constraint)
            text_req = name + spec + ("; " + marker if marker else "")
            line = _line_of(text, name + " ") if (name + " ") in text else _line_of(text, name)
            try:
                req = parse_requirement(
                    text_req, source=manifest.path, line=line, group="extra:poetry" if optional else group
                )
            except InvalidRequirement as exc:
                manifest.issues.append(_issue("EL393", manifest.path, str(exc), line))
                continue
            manifest.requirements.append(req)


def _poetry_constraint(constraint: Any) -> Tuple[str, str, bool]:
    if isinstance(constraint, list):  # multiple-constraint form: use the first
        constraint = constraint[0] if constraint else "*"
    if isinstance(constraint, str):
        return poetry_to_pep440(constraint), "", False
    if isinstance(constraint, dict):
        version = constraint.get("version", "*")
        marker = str(constraint.get("markers", "")) if constraint.get("markers") else ""
        python = constraint.get("python")
        if python and not marker:
            py = poetry_to_pep440(str(python))
            marker = " and ".join(
                'python_version %s"%s"' % (m.group(1), m.group(2))
                for m in re.finditer(r"(>=|<=|==|<|>|!=)([\d.]+)", py)
            )
        spec = poetry_to_pep440(str(version)) if not any(k in constraint for k in ("git", "path", "url")) else ""
        return spec, marker, bool(constraint.get("optional"))
    return "", "", False


# --- setup.cfg, Pipfile, environment.yml -------------------------------------------------


def read_setup_cfg(path: str) -> Manifest:
    manifest = Manifest(path=path, kind="setup.cfg")
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string(_read_text(path), source=path)
    except (configparser.Error, OSError, ValueError) as exc:
        manifest.issues.append(_issue("EL393", path, "invalid setup.cfg: %s" % exc))
        return manifest
    if parser.has_option("metadata", "name"):
        manifest.project_name = parser.get("metadata", "name")
    if parser.has_option("options", "python_requires"):
        manifest.requires_python = parser.get("options", "python_requires").strip()
    if parser.has_option("options", "install_requires"):
        for n, line in enumerate(parser.get("options", "install_requires").splitlines()):
            line = line.split("#", 1)[0].strip()
            if line:
                try:
                    manifest.requirements.append(parse_requirement(line, source=path, line=n + 1))
                except InvalidRequirement as exc:
                    manifest.issues.append(_issue("EL393", path, str(exc)))
    return manifest


def read_pipfile(path: str) -> Manifest:
    manifest = Manifest(path=path, kind="pipfile", managers=["pipenv"])
    try:
        data, _ = toml.load_file(path, MAX_MANIFEST_BYTES)
    except (toml.TOMLDecodeError, OSError) as exc:
        line = getattr(exc, "lineno", 1)
        manifest.issues.append(_issue("EL393", path, "invalid Pipfile: %s" % exc, line))
        return manifest
    requires = data.get("requires", {}) or {}
    if isinstance(requires, dict) and requires.get("python_version"):
        manifest.requires_python = "==%s.*" % requires["python_version"]
    for section, group in (("packages", "main"), ("dev-packages", "group:dev")):
        for name, constraint in (data.get(section, {}) or {}).items():
            spec = (
                constraint
                if isinstance(constraint, str)
                else (constraint.get("version", "*") if isinstance(constraint, dict) else "*")
            )
            spec = "" if spec in ("*", "") else spec
            try:
                manifest.requirements.append(parse_requirement(name + spec, source=path, group=group))
            except InvalidRequirement as exc:
                manifest.issues.append(_issue("EL393", path, str(exc)))
    return manifest


def read_environment_yml(path: str) -> Manifest:
    """Minimal YAML reader for the conda environment.yml shape (no YAML dependency)."""
    manifest = Manifest(path=path, kind="environment.yml", managers=["conda"])
    try:
        text = _read_text(path)
    except (OSError, ValueError) as exc:
        manifest.issues.append(_issue("EL393", path, "cannot read: %s" % exc))
        return manifest
    section = ""
    in_pip = False
    pip_indent = -1
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.split(" #", 1)[0].rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip())
        stripped = line.strip()
        if indent == 0:
            in_pip = False
            if stripped.startswith("name:"):
                manifest.conda_env_name = stripped[5:].strip().strip("'\"")
            section = stripped.rstrip(":") if stripped.endswith(":") else ""
            continue
        if section != "dependencies" or not stripped.startswith("-"):
            continue
        item = stripped[1:].strip().strip("'\"")
        if in_pip and indent <= pip_indent:
            in_pip = False
        if item.rstrip(":") == "pip" and item.endswith(":"):
            in_pip, pip_indent = True, indent
            continue
        if in_pip:
            req = _requirement_from_line(item, path, number, "main")
            if req is not None:
                manifest.requirements.append(req)
            continue
        conda_spec = item.split("::")[-1]
        name, spec = _conda_to_pep508(conda_spec)
        if name.lower() == "python":
            if spec:
                manifest.requires_python = spec
            continue
        if name:
            manifest.conda_packages.append(canonicalize_name(name))
            try:
                manifest.requirements.append(parse_requirement(name + spec, source=path, line=number))
            except InvalidRequirement:
                manifest.issues.append(_issue("EL393", path, "cannot parse %r" % item, number))
    return manifest


def _conda_to_pep508(spec: str) -> Tuple[str, str]:
    match = re.match(r"^([A-Za-z0-9_.\-]+)\s*(.*)$", spec)
    if not match:
        return "", ""
    name, rest = match.group(1), match.group(2).strip()
    rest = rest.split()[0] if rest else ""  # drop build string
    if not rest:
        return name, ""
    if rest[0].isdigit():
        if "*" in rest:
            return name, "==" + rest
        return name, ("==%s.*" % rest) if rest.count(".") < 2 else "==" + rest
    if rest.startswith("="):
        if rest.startswith("=="):
            return name, rest
        return name, "==%s.*" % rest[1:].rstrip(".*")
    return name, rest


# --- PEP 723 inline script metadata ------------------------------------------------------

_PEP723_RE = re.compile(r"(?m)^# /// (?P<type>[a-zA-Z0-9-]+)$\s(?P<content>(^#(| .*)$\s)+)^# ///$")


def read_pep723(script_path: str, source: str) -> Optional[Manifest]:
    found = [m for m in _PEP723_RE.finditer(source) if m.group("type") == "script"]
    if not found:
        return None
    manifest = Manifest(path=script_path, kind="pep723", script=os.path.abspath(script_path))
    if len(found) > 1:
        manifest.issues.append(_issue("EL393", script_path, "multiple '# /// script' blocks"))
        return manifest
    match = found[0]
    start_line = source.count("\n", 0, match.start()) + 1
    content = "".join(
        line[2:] if line.startswith("# ") else line[1:] for line in match.group("content").splitlines(keepends=True)
    )
    try:
        data = toml.loads(content)
    except toml.TOMLDecodeError as exc:
        manifest.issues.append(
            _issue("EL393", script_path, "invalid script metadata: %s" % exc.msg, start_line + exc.lineno)
        )
        return manifest
    manifest.requires_python = str(data.get("requires-python", ""))
    for spec in data.get("dependencies", []) or []:
        try:
            manifest.requirements.append(parse_requirement(str(spec), source=script_path, line=start_line))
        except InvalidRequirement as exc:
            manifest.issues.append(_issue("EL393", script_path, str(exc), start_line))
    return manifest


# --- Lock files ----------------------------------------------------------------------------


def read_lock(path: str, kind: str) -> LockFile:
    lock = LockFile(path=path, kind=kind)
    try:
        data, _ = toml.load_file(path, 50 * 1024 * 1024)
    except (toml.TOMLDecodeError, OSError) as exc:
        lock.issues.append(_issue("EL393", path, "invalid lock file: %s" % exc, getattr(exc, "lineno", 1)))
        return lock
    for pkg in data.get("package", []) or []:
        if not isinstance(pkg, dict) or "name" not in pkg or "version" not in pkg:
            continue
        source = pkg.get("source", {})
        if kind == "uv" and isinstance(source, dict) and ("editable" in source or "virtual" in source):
            continue  # the project itself
        lock.packages[canonicalize_name(str(pkg["name"]))] = str(pkg["version"])
    return lock


# --- Discovery of manifests in a project ---------------------------------------------------

REQUIREMENTS_GLOB = re.compile(r"^requirements[\w.\-]*\.(txt|in)$", re.IGNORECASE)


def find_manifest_files(root: str) -> List[Tuple[str, str]]:
    """Return (kind, path) for manifests at the project root (and requirements/ folder)."""
    out: List[Tuple[str, str]] = []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return out
    seen: Set[str] = set()
    for name in names:
        path = os.path.join(root, name)
        if not os.path.isfile(path):
            continue
        lower = name.lower()
        if lower == "pyproject.toml":
            out.append(("pyproject", path))
        elif REQUIREMENTS_GLOB.match(name) and not lower.endswith(".in"):
            out.append(("requirements", path))
        elif lower == "setup.cfg":
            out.append(("setup.cfg", path))
        elif name == "Pipfile":
            out.append(("pipfile", path))
        elif lower in ("environment.yml", "environment.yaml"):
            out.append(("environment.yml", path))
        elif lower == "uv.lock":
            out.append(("uv.lock", path))
        elif lower == "poetry.lock":
            out.append(("poetry.lock", path))
        seen.add(lower)
    req_dir = os.path.join(root, "requirements")
    if os.path.isdir(req_dir):
        for name in sorted(os.listdir(req_dir)):
            if name.endswith(".txt"):
                out.append(("requirements", os.path.join(req_dir, name)))
    return out
