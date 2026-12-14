# EnvLens — Software Requirements Specification

**Python Environment Diagnostics for Notebooks, Scripts and Editors**

| Field | Value |
|---|---|
| Document ID | ENVLENS-SRS-001 |
| Version | 1.0 (Baseline for review) |
| Status | Draft for approval |
| Date | 2026-12-14 |
| Standard followed | ISO/IEC/IEEE 29148:2018 (structure adapted), IEEE 830 heritage |
| Classification | Public — open-source project |

## 0. Document Control

### 0.1 Revision History

| Version | Date | Author | Change |
|---|---|---|---|
| 0.1 | 2026-12-13 | Product owner | Initial requirements analysis (notebook scope) |
| 0.9 | 2026-12-14 | Product owner | Scope extended to `.py` projects and full VS Code extension |
| 1.0 | 2026-12-14 | Product owner | Exception catalogue; NFRs; traceability |

### 0.2 Approvals

| Role | Responsibility | Sign-off |
|---|---|---|
| Product Owner | Scope, priorities, acceptance | Pending |
| Technical Lead (Python core) | Engine, probe, rules | Pending |
| Technical Lead (Extension) | VS Code / Open VSX extension | Pending |
| QA Lead | Verification plan, test matrix | Pending |
| Security Reviewer | Threat model, fix execution safety | Pending |

### 0.3 How to Read This Document

- Requirements are tagged with a stable ID (for example `FR-PY-012`). IDs are never reused; a removed requirement is marked *Withdrawn*.
- Priority uses MoSCoW: **M** = Must, **S** = Should, **C** = Could, **W** = Won't (this release).
- The keywords SHALL, SHOULD and MAY are used as in RFC 2119. SHALL is binding; SHOULD is expected unless a documented reason exists; MAY is optional.
- Each functional requirement carries an acceptance criterion (AC). A requirement without a testable AC is a defect in this document.
- Release targets: **R1** = EnvLens 1.0 (notebook + `.py` support + extension v1), **R2** = 1.x follow-ups, **R3** = later.

## 1. Introduction

### 1.1 Purpose

This document specifies the requirements for **EnvLens**. EnvLens detects, explains in plain language and safely repairs Python environment problems before user code runs. It covers Jupyter notebooks and plain Python scripts and projects (`.py`), and ships as a first-class VS Code extension (also for Cursor, Windsurf, VSCodium and other VS Code–compatible editors via Open VSX), as a command-line tool and as a CI gate.

The intended readers are the engineers who build EnvLens, the testers who verify it, the reviewers who approve releases, and contributors who add rules.

### 1.2 Product Name

The product is named **EnvLens**.

| Consideration | Rationale |
|---|---|
| Scope | The scope covers interpreters, virtual environments, scripts, test runners and CI, not only Jupyter kernels; the name must not tie the product to Jupyter. |
| Clarity | "Env" says what is inspected; "Lens" says the product *looks and explains* before it touches anything, which is the core safety promise. |
| Identifiers | CLI: `envlens`. PyPI: `envlens`. Extension ID: `<publisher>.envlens`. Display name: "EnvLens — Python & Jupyter Environment Doctor". Finding IDs: `EL###`. Config table: `[tool.envlens]`. |

**Pre-release gate (M):** before R1, the team SHALL confirm the name is free on PyPI, the Visual Studio Marketplace, Open VSX, GitHub organisation names and a trademark search in the main target jurisdictions. Fallback names, in order: *PyEnvLens*, *VenvLens*, *InterpLens*.

### 1.3 Scope

**In scope**

1. Discovery of every Python interpreter and environment relevant to a workspace: venv/virtualenv, conda/mamba/micromamba, uv, Poetry, Pipenv, PDM, Hatch, pixi, pyenv (and pyenv-win), system and Microsoft Store Python.
2. Diagnosis of *which interpreter will actually run* a given artefact: a notebook kernel, a `.py` file run from the editor, the debugger, the integrated terminal, the test runner, or a shebang.
3. Static analysis of `.py` sources (and notebook code cells) to find imports that will fail in the selected interpreter, without executing user code.
4. A curated, versioned rule pack of known-bad package and Python combinations (for example NumPy 2 ABI breaks).
5. Plain-language explanations with exact, interpreter-targeted fix commands, and opt-in, confirmed, reversible fix execution.
6. Delivery channels: Python CLI (zero runtime dependencies), VS Code extension, machine-readable output for CI (JSON, SARIF).

**Out of scope (R1)**

- Resolving dependencies or acting as a package manager. EnvLens delegates every change to pip, uv, conda, Poetry, and so on.
- Diagnosing runtime logic errors in user code.
- Non-Python Jupyter kernels (R, Julia). These are recognised and reported as "not analysed".
- Remote Jupyter servers that EnvLens cannot inspect (JupyterHub, Colab). These are reported as "remote kernel — limited checks" (see §5).
- Editors outside the VS Code family (PyCharm, JupyterLab extension) — R3 candidates.

### 1.4 Definitions, Acronyms and Abbreviations

| Term | Definition |
|---|---|
| Target interpreter | The Python executable that will run the user's code, and which EnvLens inspects. |
| Host interpreter | The Python executable that runs the EnvLens engine. It may differ from the target. |
| Probe | A small, stdlib-only script that EnvLens runs *inside* the target interpreter to collect facts. It never imports third-party packages unless deep mode is explicitly enabled. |
| Static mode | Diagnosis done purely by reading files (`pyvenv.cfg`, `*.dist-info`, `conda-meta`) when the target interpreter cannot be started. |
| Deep mode | Opt-in mode that test-imports selected compiled packages in an isolated subprocess with a timeout. |
| Kernelspec | A Jupyter `kernel.json` describing how to launch a kernel. |
| Phantom venv | The condition where a project `.venv` exists but the code actually runs in another interpreter. |
| Finding | One diagnosed problem, with ID, severity, evidence, explanation and fix plan. |
| Rule pack | Versioned JSON data describing known-bad combinations and import-to-distribution mappings. |
| Fix plan | An ordered list of commands, each with preconditions, an undo step and a verification step. |
| ABI | Application Binary Interface. A mismatch makes compiled extensions fail to load. |
| PEP 668 | "Externally managed" environments where pip refuses to install into the system Python. |
| SARIF | Static Analysis Results Interchange Format 2.1.0, used by GitHub code scanning. |
| LSP | Language Server Protocol. |
| Workspace Trust | VS Code mechanism that restricts code execution in untrusted folders. |
| p95 | 95th-percentile latency. |

### 1.5 References

1. ISO/IEC/IEEE 29148:2018 — Requirements engineering.
2. PEP 405 (venv), PEP 440 (versions), PEP 508 (dependency specifiers), PEP 517/518/621 (pyproject), PEP 668 (externally managed), PEP 723 (inline script metadata), PEP 735 (dependency groups).
3. Jupyter Client documentation — kernelspecs.
4. VS Code Extension API, Workspace Trust guide, Webview security guide; `@vscode/python-extension` Environments API.
5. SARIF 2.1.0 (OASIS).
6. WCAG 2.1 Level AA.

### 1.6 Document Overview

Section 2 describes the product context and the problem statement. Section 3 defines the architecture that the requirements assume. Section 4 lists functional requirements. Section 5 is the exception and critical-scenario catalogue. Section 6 lists non-functional requirements. Sections 7–9 cover data, interfaces and security. Sections 10–13 cover verification, release and versioning, risks and roadmap. Appendices hold the check catalogue, the message style guide and the traceability matrix.

## 2. Overall Description

### 2.1 Problem Statement

Python code often fails before any of its logic runs: the notebook kernel or the selected interpreter is not the environment the user installed packages into, an import cannot be resolved, a compiled package was built against an incompatible NumPy, or a local file shadows a real module. Users see cryptic errors (`ModuleNotFoundError`, `numpy.dtype size changed`) with no hint of the cause.

**Needs that drive this SRS:** notebook and `.py` project support; a stable JSON report contract shared by CLI and extension; safe execution against broken interpreters; editor-native UX (diagnostics, quick fixes); fix safety (locking, rollback, shell quoting); CI integration; remote development.

### 2.2 Product Perspective

EnvLens is a standalone product with three faces sharing one engine:

- **EnvLens Core** (Python, stdlib only): discovery, probe, static analysis, rule evaluation, fix planning, reporting.
- **EnvLens CLI**: `envlens` command for terminals and CI.
- **EnvLens for VS Code**: TypeScript extension that bundles the Core and talks to it over a versioned JSON protocol. It integrates with the Microsoft Python and Jupyter extensions when present, and works without them in a reduced mode.

### 2.3 Product Functions (Summary)

1. Find the interpreter that will really run the code, for each way the user can run it.
2. Compare it with the interpreter the user *thinks* they are using (project `.venv`, selected interpreter, kernel).
3. Inspect it safely (probe or static mode).
4. Statically read the user's imports and declared dependencies.
5. Evaluate rules and produce findings with severity, evidence and plain-language text.
6. Build an exact, shell-correct, reversible fix plan.
7. Show results in the editor (status bar, Problems panel, squiggles, quick fixes, report view) or in the terminal / CI.
8. Run fixes only after explicit confirmation, then re-check.

### 2.4 User Classes and Characteristics

| User class | Description | Key needs | Priority |
|---|---|---|---|
| Student / junior developer | Little packaging knowledge; follows tutorials | Plain English, one obvious fix, no jargon, nothing destructive | Primary |
| Data scientist | Heavy notebook use; conda or uv; compiled stacks (NumPy, PyTorch) | Kernel correctness, ABI conflicts, speed | Primary |
| Application developer | `.py` projects, tests, debugger, Poetry/uv | Script/debug/test interpreter alignment, undeclared deps, CI gate | Primary |
| Educator / TA | Supports many student machines | Shareable redacted report, demo mode, consistent messages | Secondary |
| Platform / DevEx engineer | Owns CI and dev containers | JSON/SARIF, exit codes, config-as-code, offline | Secondary |
| Rule contributor | Adds known-bad combinations | Documented schema, validation tool, tests without code changes | Secondary |

### 2.5 Operating Environment

| Dimension | Supported (R1) |
|---|---|
| OS | Windows 10 22H2+ / Windows 11 (x64, ARM64); macOS 12+ (Intel, Apple Silicon); Linux glibc 2.28+ and musl (Alpine) on x86_64/aarch64 |
| Host Python (engine) | CPython 3.8–3.14 (3.8 and 3.9 are best-effort; see C-03) |
| Target Python (inspected) | CPython 2.7 and 3.x (any start-able interpreter; versions below 3.8 get a "too old" finding); PyPy 3.9+ (best effort) |
| Editors | VS Code ≥ 1.90; Cursor, Windsurf, VSCodium and other forks via Open VSX (engine-compatible versions) |
| Remote | VS Code Remote — WSL, SSH, Dev Containers, GitHub Codespaces |
| Shells for fix commands | PowerShell 5.1 and 7+, cmd.exe, bash, zsh, fish, sh |

### 2.6 Design and Implementation Constraints

| ID | Constraint |
|---|---|
| C-01 | The Core SHALL have zero third-party runtime dependencies. Anything EnvLens needs must come from the stdlib, so EnvLens can never be broken by the environment it is diagnosing. |
| C-02 | The probe SHALL be written in syntax that parses on Python 2.7 and 3.4+ so it can at least *identify* old interpreters. All other Core code MAY use 3.8+ syntax. |
| C-03 | The Core SHALL run on host Python 3.8+. Because 3.8 (EOL Oct 2024) and 3.9 (EOL Oct 2025) are end of life, they are tested in CI but bugs specific to them are fixed on a best-effort basis. Dropping a host version requires a minor release and a deprecation notice one minor release ahead. |
| C-04 | The engine SHALL NOT import, execute or `exec` user code or third-party packages, except in deep mode (opt-in, sandboxed subprocess). |
| C-05 | `tomllib` is only in 3.11+. On older hosts the Core SHALL use a bundled, vendored, minimal TOML reader (pure Python, licence-compatible, pinned), not a runtime dependency. |
| C-06 | The extension SHALL be written in TypeScript, bundled (esbuild), and SHALL have no native Node modules, so one VSIX works on every platform. |
| C-07 | Network access is off by default. All rules ship in the package. |
| C-08 | Licence remains MIT. Vendored code must be MIT/BSD/Apache-2.0/PSF compatible and listed in the SBOM. |

### 2.7 Assumptions and Dependencies

| ID | Assumption / dependency | Impact if false |
|---|---|---|
| A-01 | The Microsoft Python extension's Environments API is available in VS Code | Extension falls back to its own discovery and to `python.defaultInterpreterPath` (FR-VSC-004). |
| A-02 | The Jupyter extension exposes the selected kernel or writes kernel info into notebook metadata | Fallback to `metadata.kernelspec`/`metadata.language_info` and kernelspec matching; findings marked "kernel inferred". |
| A-03 | At least one Python interpreter exists on the machine for static-mode analysis | If none exists, the extension reports EL001 "No Python found" with install guidance; static checks that need only file reads still run in TypeScript (FR-VSC-020). |
| A-04 | Package managers expose stable CLIs (`pip`, `uv pip`, `conda`, `poetry`) | Fix generator is per-manager and versioned; unknown versions get generic pip fixes with a warning. |
| A-05 | Users accept a confirmation step before any change | Non-negotiable for safety (no silent changes). |

## 3. System Architecture (Normative Context)

### 3.1 Component View

| Component | Language | Responsibility |
|---|---|---|
| Discovery | Python (+ TS mirror for editor hints) | Enumerate environments and map run contexts to interpreters. |
| Probe | Python (2.7/3.x-compatible syntax) | Run inside target interpreter; emit facts as JSON; no third-party imports. |
| Static Inspector | Python | Read `pyvenv.cfg`, `dist-info`, `egg-info`, `conda-meta`, kernelspecs without starting the target. |
| Source Analyzer | Python (`ast`) | Parse `.py` files and notebook code cells; extract imports with location, guard context and kind. |
| Manifest Reader | Python | Read `requirements*.txt`, `pyproject.toml` (PEP 621, Poetry, PEP 735 groups), `setup.cfg`, `environment.yml`, `Pipfile`, lock files, PEP 723 script headers. |
| Rule Engine | Python | Evaluate rule pack + built-in checks into findings. |
| Fix Planner | Python | Build manager-aware, shell-aware, reversible fix plans. |
| Fix Executor | Python (CLI) / TS (extension) | Execute confirmed plans step by step, with locking, snapshot, verification and rollback guidance. |
| Reporters | Python | text, JSON, SARIF, Markdown, JUnit XML. |
| Protocol Server | Python | `envlens serve --stdio`: long-lived JSON-RPC 2.0 process used by the extension. |
| Extension Host | TypeScript | Triggers, caching, diagnostics, code actions, status bar, report webview, terminal integration, settings. |

### 3.2 Process and Trust Model

1. The engine runs in a **host interpreter** chosen by the extension: first a healthy interpreter with Python ≥ 3.8 (preferably the target itself), otherwise any discovered healthy interpreter.
2. Facts about the **target** come from the probe, run as `"<target>" -I -X utf8 -c <probe>` or from a temp file, with a hard timeout (default 10 s), no shell, an argument array, a scrubbed environment and the working directory set to a neutral temp directory.
   - `-I` isolates from `PYTHONPATH`, user site and the current directory, which prevents a project's `numpy.py` from hijacking the probe. Because `-I` hides the user site and environment variables, the probe SHALL separately report `site.getusersitepackages()`, `site.ENABLE_USER_SITE` and the parent's `PYTHON*` variables (passed as data, not as environment) so those can be diagnosed.
   - `-X utf8` forces UTF-8 output on Windows code pages, since `-I` makes `PYTHONIOENCODING` ineffective. The probe on 2.7 SHALL encode its own output explicitly.
3. If the probe fails (cannot start, crashes, times out, emits invalid JSON), the engine SHALL fall back to **static mode** and record why (§5).
4. The webview is untrusted-content-safe: strict CSP, no remote resources, all text escaped, commands posted as message IDs, never as shell strings.

### 3.3 Run-Context Model

A *run context* is a way code gets executed. Each context resolves to one interpreter. Mismatches between contexts are the main class of bug EnvLens exists to catch.

| Context ID | Context | Resolution source (in precedence order) |
|---|---|---|
| RC-NB | Notebook kernel | Jupyter extension active kernel → notebook metadata → kernelspec lookup |
| RC-RUN | "Run Python File" in editor | Python extension selected interpreter for the file's workspace folder → `python.defaultInterpreterPath` |
| RC-DBG | Debugger | `launch.json` `python` field → selected interpreter |
| RC-TEST | Test runner | Python extension selected interpreter; `pytest` invocation in `settings.json`/`tox.ini`/`noxfile.py` (reported, not executed) |
| RC-TERM | Integrated terminal | Activated environment (`VIRTUAL_ENV`, `CONDA_PREFIX`), then `PATH` lookup for `python`/`python3`/`py` |
| RC-SHEBANG | Direct execution | First line `#!` of the script (POSIX), `py` launcher rules (Windows) |
| RC-PROJECT | Project expectation | `.venv`/`venv`/`env` in the folder, `uv`/Poetry/PDM/Pipenv/Hatch/pixi project env, `.python-version`, `environment.yml` name |
| RC-CLI | EnvLens CLI | `--python` flag → active venv → project expectation → `PATH` |

### 3.4 Data Flow (Check Request)

1. Trigger (file open, kernel change, interpreter change, manifest save, command, CLI call).
2. Debounce and coalesce (extension, 750 ms default).
3. Resolve run contexts → set of target interpreters (deduplicated by real path).
4. For each target: cache lookup keyed by interpreter real path + mtimes of `site-packages` and `conda-meta` + rule-pack version. On a miss, run probe; on probe failure, run static mode.
5. Analyse sources in scope (open file, notebook, or whole project in CLI `scan`).
6. Evaluate rules → findings → fix plans.
7. Publish report (JSON contract, §7.1) to the reporter or the extension.

## 4. Functional Requirements

### 4.1 Environment Discovery (FR-DISC)

| ID | Requirement | Pri | Rel | Acceptance criterion |
|---|---|---|---|---|
| FR-DISC-001 | The system SHALL discover virtual environments at the workspace root and up to 2 levels deep named `.venv`, `venv`, `env`, `.env` (only if it contains `pyvenv.cfg`), and any folder containing `pyvenv.cfg`. | M | R1 | Fixture workspaces with each layout are discovered; a `.env` *file* is never treated as an environment. |
| FR-DISC-002 | The system SHALL detect project managers and their environments: uv (`uv.lock`, `UV_PROJECT_ENVIRONMENT`), Poetry (`poetry.lock`, `poetry env info -p` when allowed), PDM (`.pdm-python`), Pipenv (`Pipfile`, `PIPENV_VENV_IN_PROJECT`), Hatch, pixi (`.pixi/envs`), conda (`environment.yml`, `conda-meta`). | M | R1 | Each manager fixture resolves to the expected environment path. Calls to manager CLIs are optional, time-boxed (5 s) and never required. |
| FR-DISC-003 | The system SHALL discover conda/mamba/micromamba environments from `~/.conda/environments.txt`, `CONDA_PREFIX`, `CONDA_EXE` and standard install roots, without running `conda`. | M | R1 | Envs listed in `environments.txt` are found with conda absent from `PATH`. |
| FR-DISC-004 | The system SHALL discover pyenv/pyenv-win versions and honour `.python-version`. | S | R1 | `.python-version` = `3.12.4` maps to the pyenv interpreter of that version. |
| FR-DISC-005 | On Windows the system SHALL detect the `py` launcher, registry-registered Pythons (PEP 514) and Microsoft Store App Execution Alias stubs (`WindowsApps\python.exe`). | M | R1 | A Store stub with no Store Python installed is reported as EL012, never used as a target. |
| FR-DISC-006 | The system SHALL resolve each interpreter to its real path (following symlinks) and deduplicate. | M | R1 | `/usr/bin/python3` and `/usr/bin/python3.12` resolving to one file appear once. |
| FR-DISC-007 | For a venv, the system SHALL read `pyvenv.cfg` (`home`, `version`/`version_info`, `include-system-site-packages`, `uv`, `virtualenv`) and verify that the base interpreter exists. | M | R1 | A venv whose base Python was uninstalled is reported as EL010 in static mode. |
| FR-DISC-008 | The system SHALL support multi-root workspaces, evaluating each folder independently. | M | R1 | Two folders with two venvs produce two separate result sets. |
| FR-DISC-009 | Discovery SHALL complete within 1 s p95 for a workspace with ≤ 20 environments, and SHALL skip `node_modules`, `.git`, `site-packages` and configured exclude globs. | M | R1 | Benchmark on reference machine (§6.1). |

### 4.2 Interpreter Inspection (FR-INSP)

| ID | Requirement | Pri | Rel | Acceptance criterion |
|---|---|---|---|---|
| FR-INSP-001 | The probe SHALL report: implementation, full version, `sys.executable`, `sys.prefix`, `sys.base_prefix`, `sys.platform`, machine architecture and pointer size, `sysconfig` platform tag, `sys.path`, site-packages dirs, user site dir and enabled flag, `pip` availability and version, PEP 668 `EXTERNALLY-MANAGED` marker, filesystem encoding. | M | R1 | Probe JSON validates against schema `probe.v1`. |
| FR-INSP-002 | The probe SHALL enumerate installed distributions using `importlib.metadata` (3.8+) or by scanning `*.dist-info`/`*.egg-info` directories (older Pythons), returning name, normalised name, version, location, installer, `Requires-Dist`, top-level import names (`top_level.txt` or `RECORD`) and whether editable (PEP 660 `direct_url.json`). | M | R1 | 500-package environment inventoried in < 800 ms p95. |
| FR-INSP-003 | The probe SHALL NOT import any third-party module. | M | R1 | Test: a site-packages module that raises on import does not affect the probe. |
| FR-INSP-004 | The system SHALL provide static mode giving version, prefix and installed distributions from the filesystem alone. | M | R1 | With the target binary deleted, static mode still lists packages and reports EL010/EL011. |
| FR-INSP-005 | Deep mode (opt-in via `--deep` or setting) SHALL test-import a configured list of compiled packages (default: numpy, pandas, scipy, torch, tensorflow, cv2, matplotlib) each in its own subprocess with a 20 s timeout, capturing the exception type and first relevant message line. | S | R1 | A NumPy-ABI fixture produces EL201 with the real `ValueError` text as evidence. |
| FR-INSP-006 | Inspection results SHALL be cached and invalidated on change of interpreter mtime, site-packages directory mtime, `conda-meta/history` mtime, or rule-pack version. | M | R1 | Second check on an unchanged env completes in < 150 ms. |

### 4.3 Notebook Context (FR-NB)

| ID | Requirement | Pri | Rel | Acceptance criterion |
|---|---|---|---|---|
| FR-NB-001 | The system SHALL determine the interpreter of the notebook's kernel (RC-NB) and compare it to the project expectation (RC-PROJECT). A mismatch SHALL raise EL101 "Phantom venv". | M | R1 | Notebook on global Python with project `.venv` present → EL101 with both paths shown. |
| FR-NB-002 | The system SHALL report EL102 when the project environment lacks `ipykernel` and the editor therefore cannot use it as a kernel. | M | R1 | `.venv` without `ipykernel` → EL102 with `"<.venv python>" -m pip install ipykernel`. |
| FR-NB-003 | The system SHALL list kernelspecs from all Jupyter data paths (`jupyter --paths` equivalent computed without Jupyter installed) and flag those whose `argv[0]` no longer exists (EL103) or that point at a different Python than their display name suggests (EL104). | M | R1 | Stale spec fixture flagged; remediation is `jupyter kernelspec remove <name>` *or* manual folder path. |
| FR-NB-004 | The system SHALL analyse imports in notebook code cells (skipping magics `%`/`!` lines and non-Python cells) and apply the same import checks as `.py` files (FR-PY-010..016), mapping diagnostics to the cell and line. | M | R1 | `import sklearn` in cell 3 with no scikit-learn → diagnostic on cell 3 line 1. |
| FR-NB-005 | The system SHALL detect `!pip install` / `%pip install` cells and SHOULD warn (EL105) when `!pip` would target a different interpreter than the kernel, recommending `%pip`. | S | R1 | `!pip` where `PATH` pip ≠ kernel → EL105. |
| FR-NB-006 | After a fix that changes packages in the kernel's environment, the system SHALL tell the user to restart the kernel and SHALL offer a "Restart kernel" action where the Jupyter API allows. | M | R1 | Post-fix message present in all fix flows touching RC-NB. |
| FR-NB-007 | Non-Python kernels and remote kernels SHALL be recognised and reported as informational EL190 "not analysed / limited". | M | R1 | R kernel notebook → EL190, no false errors. |

### 4.4 Python Script and Project Context (FR-PY) — New Scope

| ID | Requirement | Pri | Rel | Acceptance criterion |
|---|---|---|---|---|
| FR-PY-001 | When a `.py` file is opened, saved, or the selected interpreter changes, the extension SHALL check the interpreters for RC-RUN, RC-DBG and RC-TEST for that file's workspace folder. | M | R1 | Each trigger produces a fresh result within the latency budget (§6.1). |
| FR-PY-002 | The system SHALL report EL110 when the selected interpreter (RC-RUN) differs from the project expectation (RC-PROJECT). | M | R1 | Project has `.venv`; selected interpreter is global → EL110. |
| FR-PY-003 | The system SHALL report EL111 when `launch.json` debug configurations specify a `python` that differs from RC-RUN or does not exist. | S | R1 | Bad path in `launch.json` → EL111 pointing at the file and line. |
| FR-PY-004 | The system SHALL report EL112 when the integrated terminal's active environment (RC-TERM) differs from RC-RUN — the "I pip-installed it in the terminal but Run can't find it" case. | M | R1 | Terminal with another venv activated → EL112 explaining both paths. |
| FR-PY-005 | The system SHALL read a POSIX shebang and report EL113 when it resolves to an interpreter different from the project environment, or does not exist. | S | R1 | `#!/usr/bin/python3` in a project with `.venv` → EL113 (warning). |
| FR-PY-006 | The system SHALL read PEP 723 inline script metadata (`# /// script`) and treat its `requires-python` and `dependencies` as the manifest for that script. | S | R1 | Script with PEP 723 block and missing dep → EL302 for that script only. |
| FR-PY-010 | The Source Analyzer SHALL extract every `import x`, `import x.y`, `from x import y` and `from x.y import z` with file, line, column, and the top-level module name, using `ast` only — never by importing. | M | R1 | Golden test over 40 fixture files. |
| FR-PY-011 | The analyzer SHALL classify each import's guard context: unconditional; inside `try/except ImportError/ModuleNotFoundError` (optional); inside `if TYPE_CHECKING:` (type-only); inside a function (lazy); inside `if sys.platform/sys.version_info` (conditional). | M | R1 | Optional and type-only imports never produce error severity. |
| FR-PY-012 | The analyzer SHALL ignore relative imports and SHALL resolve first-party modules: files and packages in the workspace, `src/` layout, configured `extraPaths`, editable installs and namespace packages. | M | R1 | `from mypkg import util` with `src/mypkg` is not reported as missing. |
| FR-PY-013 | The analyzer SHALL identify standard-library modules using `sys.stdlib_module_names` from the *target* interpreter (3.10+) or a bundled per-version list otherwise. | M | R1 | `import tomllib` on a 3.10 target → EL303 "not in this Python version". |
| FR-PY-014 | The system SHALL map import names to distribution names using, in order: the target's `packages_distributions()`/`top_level.txt`/`RECORD` data, then the curated mapping in the rule pack (e.g. `cv2`→`opencv-python`, `sklearn`→`scikit-learn`, `PIL`→`Pillow`, `yaml`→`PyYAML`, `bs4`→`beautifulsoup4`, `dotenv`→`python-dotenv`, `jwt`→`PyJWT`, `Crypto`→`pycryptodome`, `skimage`→`scikit-image`, `docx`→`python-docx`). Unknown mappings SHALL say "distribution name unknown" rather than guess. | M | R1 | Missing `cv2` suggests `opencv-python`; unknown `foo_bar` does not suggest `pip install foo_bar` as certain. |
| FR-PY-015 | The system SHALL report EL301 when an unconditional third-party import cannot be resolved in the target interpreter, with a fix that installs the mapped distribution *into that interpreter*. | M | R1 | Squiggle on the import line; quick fix "Install scikit-learn into .venv". |
| FR-PY-016 | The system SHALL report EL304 "shadowing" when a first-party file or folder has the same name as a stdlib or installed third-party module (for example `random.py`, `numpy.py`, `test.py` beside code importing `test`, `email/`). | M | R1 | `numpy.py` in project root → EL304 error naming the file and the shadowed module. |
| FR-PY-017 | The system SHALL compare imports with declared dependencies (§4.5) and report EL302 "used but not declared" (warning) and EL305 "declared but not installed" (error). EL306 "declared but never imported" MAY be reported as info and is off by default. | S | R1 | Project with `requests` imported but not in `pyproject.toml` → EL302. |
| FR-PY-018 | The analyzer SHALL handle syntax errors by reporting EL390 (info) with the parser message and continuing with other files. | M | R1 | One broken file does not stop a project scan. |
| FR-PY-019 | The analyzer SHALL NOT follow dynamic imports (`importlib.import_module(var)`, `__import__`) and SHALL list literal-string dynamic imports as informational only. | M | R1 | No false errors from plugin loaders. |
| FR-PY-020 | Project scan SHALL respect `.gitignore`, configured excludes and a hard file limit (default 5,000 `.py` files), and SHALL report partial results if the limit is reached (EL391). | M | R1 | 10k-file repo → EL391 and results for the first 5,000 in deterministic order. |

### 4.5 Manifest and Lock Awareness (FR-MAN)

| ID | Requirement | Pri | Rel | Acceptance criterion |
|---|---|---|---|---|
| FR-MAN-001 | The system SHALL read `pyproject.toml` (`[project] dependencies`, `optional-dependencies`, `[dependency-groups]`, `[tool.poetry.dependencies]` and groups, `requires-python`). | M | R1 | Fixtures for PEP 621, Poetry 1.x and 2.x pass. |
| FR-MAN-002 | The system SHALL read `requirements*.txt` including `-r`/`-c` includes (cycle-safe, depth ≤ 10), environment markers, extras, URLs and `-e` lines; unknown options are ignored with an info note. | M | R1 | Include cycle fixture terminates with EL392. |
| FR-MAN-003 | The system SHALL read `environment.yml`, `Pipfile` and `setup.cfg` `install_requires`. | S | R1 | Fixtures pass. |
| FR-MAN-004 | The system SHALL report EL320 when an installed version violates a declared specifier (PEP 440/508 evaluation with markers evaluated against the target). | M | R1 | `pandas>=2.2` declared, 1.5.3 installed → EL320. |
| FR-MAN-005 | The system SHALL report EL321 when the target's Python version violates `requires-python`. | M | R1 | `requires-python >=3.11` with 3.10 target → EL321 (error). |
| FR-MAN-006 | The system SHOULD detect lock drift (EL322) for `uv.lock` and `poetry.lock` by comparing locked versions with installed ones, and recommend `uv sync` / `poetry install` instead of ad-hoc pip commands. | S | R1 | Drift fixture → EL322 with manager-native fix. |
| FR-MAN-007 | Malformed manifests SHALL produce EL393 naming the file and position; analysis continues without that manifest. | M | R1 | Broken TOML does not crash the run. |

### 4.6 Rule Engine and Check Catalogue (FR-RULE)

| ID | Requirement | Pri | Rel | Acceptance criterion |
|---|---|---|---|---|
| FR-RULE-001 | Rules SHALL be data (JSON) validated against a published JSON Schema (`rulepack.v2`). Each rule has: `id`, `title`, `severity`, `applies_when` (Python version range, platform, packages with PEP 440 specifiers), `explain` (plain text, ≤ 3 sentences), `sign` (what the user sees, e.g. the error text), `fix` (ordered alternatives), `references`, `added_in`, `last_reviewed`. | M | R1 | `envlens rules validate` passes on bundled pack; malformed rule rejected with path to field. |
| FR-RULE-002 | The bundled rule pack SHALL include at least: NumPy 2 vs older pandas, matplotlib, scikit-learn, scipy, numba, torch, tensorflow, opencv-python; Python 3.12+/3.13+ floors for NumPy and pandas; jupyter_client/ipykernel/pyzmq incompatibilities. | M | R1 | One fixture test per bundled rule. |
| FR-RULE-003 | Rule evaluation SHALL be deterministic: same inputs produce byte-identical JSON (sorted findings by severity, ID, location). | M | R1 | Repeat-run diff test. |
| FR-RULE-004 | Users SHALL be able to add local rule files (`rules = ["./envlens-rules.json"]`) that override or extend bundled rules by ID; conflicts are reported. | S | R1 | Local rule with same ID wins and is labelled "local". |
| FR-RULE-005 | Optional online rule updates (R2) SHALL be off by default, fetched over HTTPS from a fixed URL, verified with a detached signature (Ed25519 via a vendored pure-Python verifier or Sigstore bundle) and rejected on any failure, falling back to bundled rules. | C | R2 | Tampered pack rejected; offline run unaffected. |
| FR-RULE-006 | Each finding SHALL have one of: `error` (code will fail), `warning` (likely to fail or wrong interpreter), `info` (advice), and a confidence: `certain`, `likely`, `possible`. | M | R1 | Schema enforces both fields. |

The full check catalogue is in Appendix A.

### 4.7 Fix Planning and Execution (FR-FIX)

| ID | Requirement | Pri | Rel | Acceptance criterion |
|---|---|---|---|---|
| FR-FIX-001 | Every fix SHALL target the exact interpreter by absolute path (`"<python>" -m pip ...`) or the manager bound to it (`uv pip install --python "<python>"`, `conda install -p "<prefix>"`, `poetry add`, `pdm add`, `pixi add`). Bare `pip install` SHALL never be emitted. | M | R1 | Grep test over all generated fixes. |
| FR-FIX-002 | The planner SHALL choose the manager that owns the environment: uv-created venv (`pyvenv.cfg` has `uv =`) → `uv pip`; conda env → `conda`/`mamba` first, pip only for packages unavailable in the configured channels, with EL330 warning on pip-into-conda; Poetry/PDM/pixi projects → manager command that also updates the manifest, with a pip alternative labelled "quick, not saved to project". | M | R1 | Manager matrix tests. |
| FR-FIX-003 | Fix commands SHALL be rendered for the user's shell with correct quoting (PowerShell: `& "path" ...` and single-quoted args; cmd: `"path"` with `^` escaping where needed; POSIX: single quotes with `'\''` escaping; fish). Specifiers containing `<`, `>`, `=` SHALL always be quoted. | M | R1 | Property test: paths with spaces, `&`, `$`, `'`, `"`, `%`, `(`, `;` and non-ASCII round-trip safely in every shell. |
| FR-FIX-004 | The executor SHALL run commands as argument arrays (no shell) when EnvLens runs them itself. When sending to the VS Code terminal, it SHALL send the shell-rendered string from FR-FIX-003 and never interpolate unescaped data. | M | R1 | Injection test suite (§9). |
| FR-FIX-005 | Before any change, the executor SHALL show the full plan (commands, environment, expected effect, undo) and require explicit confirmation. Default answer is No. `--yes` is allowed only in CLI and SHALL be refused when stdin is not a TTY unless `--yes` is combined with `--non-interactive`. | M | R1 | Without confirmation nothing runs. |
| FR-FIX-006 | Before any change, the executor SHALL snapshot the environment (`envlens-snapshot-<timestamp>.json` with full distribution list and `pip freeze`-equivalent) in a per-user state directory and print the exact undo command. | M | R1 | Snapshot exists before first command; undo restores versions in fixture. |
| FR-FIX-007 | The executor SHALL take an advisory lock per environment (lock file in the state directory keyed by prefix hash) to prevent two EnvLens fixes in one environment at the same time. | M | R1 | Concurrent fix attempt → second waits or aborts with EL903. |
| FR-FIX-008 | Before changing packages that have loaded compiled modules, the system SHALL warn that running kernels, debug sessions or terminals using that interpreter must be stopped — on Windows, locked `.pyd` files make upgrades fail or leave half-installed packages. In VS Code it SHALL offer "Shut down kernel and continue". | M | R1 | Windows fixture with a process holding `numpy` DLL → EL904 before running pip. |
| FR-FIX-009 | The executor SHALL refuse to install into an externally managed (PEP 668) or system interpreter, and SHALL instead offer "create a project venv" (`python -m venv .venv` or `uv venv`) followed by installing there. It SHALL never emit `--break-system-packages` and never use `sudo`. | M | R1 | Debian system Python fixture → plan creates `.venv`. |
| FR-FIX-010 | Each step SHALL be followed by verification (re-probe affected packages). On failure the executor SHALL stop, show the command's last 40 lines of stderr, classify the failure (network, permission, build failure, resolver conflict, file lock, disk full) and show the undo command. | M | R1 | Each class reproduced in fault-injection tests. |
| FR-FIX-011 | Fixes SHALL be idempotent: re-running a completed plan changes nothing and reports "already satisfied". | M | R1 | Second run is a no-op. |
| FR-FIX-012 | After a successful fix the system SHALL re-run the check automatically and update the UI. | M | R1 | Status bar returns to "Env OK" without manual refresh. |
| FR-FIX-013 | The system SHALL offer "Create project environment" when no project environment exists: choose manager (uv if available, else venv), Python version (from `requires-python`/`.python-version`), install declared deps, install `ipykernel` if notebooks exist, and select the new interpreter in VS Code. | S | R1 | Empty project with `requirements.txt` ends with selected `.venv` and Env OK. |

### 4.8 Command-Line Interface (FR-CLI)

| ID | Requirement | Pri | Rel | Acceptance criterion |
|---|---|---|---|---|
| FR-CLI-001 | The CLI SHALL provide the commands below. | M | R1 | `envlens --help` lists them. |
| FR-CLI-002 | Global flags SHALL be supported on all commands. | M | R1 | Flag tests. |
| FR-CLI-003 | Exit codes SHALL follow the table in §4.8.3 and be stable across minor versions. | M | R1 | Contract tests. |
| FR-CLI-004 | `--format json` output SHALL validate against `report.v1` (§7.1) and SHALL be the only thing on stdout; logs go to stderr. | M | R1 | `envlens check --format json \| python -m json.tool` succeeds. |
| FR-CLI-005 | Colour SHALL be disabled when stdout is not a TTY, when `NO_COLOR` is set, or with `--no-color`. | M | R1 | Snapshot tests. |
| FR-CLI-006 | *Withdrawn.* | — | — | — |

#### 4.8.1 Commands

| Command | Purpose |
|---|---|
| `envlens check [PATH]` | Check run contexts for a folder, file or notebook (default: current directory). |
| `envlens scan [PATH]` | Full project scan: all `.py`/`.ipynb` files, manifests, locks. Intended for CI. |
| `envlens kernels [--prune]` | List kernelspecs and their health; `--prune` removes stale ones after confirmation. |
| `envlens envs` | List discovered interpreters/environments and which contexts use them. |
| `envlens explain EL101` | Print the long explanation for a finding ID. |
| `envlens fix [--id EL301] [--dry-run]` | Plan and (after confirmation) apply fixes. `check --fix` stays as an alias. |
| `envlens init` | Create a project environment (FR-FIX-013). |
| `envlens demo [SCENARIO]` | Show a simulated report; changes nothing. |
| `envlens rules list \| show ID \| validate FILE` | Inspect and validate rule packs. |
| `envlens serve --stdio` | JSON-RPC server for editor integration (not for humans). |
| `envlens report --redact` | Produce a shareable, redacted support bundle. |
| `envlens version` | Print versions of engine, rule pack, schema. |

#### 4.8.2 Global Flags

| Flag | Meaning | Default |
|---|---|---|
| `--python PATH` | Target interpreter; repeatable | Auto (RC-CLI) |
| `--format text\|json\|sarif\|markdown\|junit` | Output format | `text` |
| `--output FILE` | Write report to file (atomic write) | stdout |
| `--select IDS` / `--ignore IDS` | Include/exclude finding IDs or prefixes | none |
| `--fail-on error\|warning\|info\|never` | Severity that produces exit 1 | `error` |
| `--deep` | Enable deep import tests | off |
| `--static` | Never start the target interpreter | off |
| `--offline` | Forbid any network (already default; asserts it) | on |
| `--timeout SECONDS` | Per-probe timeout | 10 |
| `--config FILE` | Explicit config file | auto |
| `--no-color`, `--quiet`, `--verbose`, `--debug` | Output control | — |
| `--yes --non-interactive` | Apply fixes without prompting (CI/automation only) | off |

#### 4.8.3 Exit Codes

| Code | Meaning |
|---|---|
| 0 | Check completed; no findings at or above `--fail-on` |
| 1 | Check completed; findings at or above `--fail-on` |
| 2 | Usage error (bad flag, bad config) |
| 3 | Target interpreter could not be inspected even in static mode |
| 4 | Fix aborted by user or precondition failed (nothing changed) |
| 5 | Fix failed part-way (changes may exist; undo command printed) |
| 6 | Internal error (bug); report bundle path printed |
| 130 | Interrupted (Ctrl+C); any running fix step is allowed to finish or is terminated safely, then undo guidance is printed |

### 4.9 Configuration (FR-CFG)

| ID | Requirement | Pri | Rel | Acceptance criterion |
|---|---|---|---|---|
| FR-CFG-001 | Configuration SHALL be read from, in increasing precedence: built-in defaults → user config (`~/.config/envlens/config.toml` or `%APPDATA%\envlens\config.toml`) → `pyproject.toml [tool.envlens]` → `envlens.toml` → VS Code settings (extension only) → CLI flags. | M | R1 | Precedence tests. |
| FR-CFG-002 | Supported keys: `select`, `ignore`, `severity_overrides`, `fail_on`, `exclude`, `extra_paths`, `import_map` (import → distribution), `rules`, `deep`, `deep_packages`, `timeout`, `project_env` (explicit path), `manager` (force), `max_files`. | M | R1 | Schema validation; unknown key → EL394 warning, not failure. |
| FR-CFG-003 | Inline suppression SHALL be supported: `# envlens: ignore[EL301]` at end of an import line, `# envlens: ignore-file[EL302]` in the first 10 lines, and notebook cell tags `envlens-ignore`. | M | R1 | Suppressed findings appear only in `--verbose` with "suppressed" flag. |
| FR-CFG-004 | *Withdrawn.* | — | — | — |

### 4.10 VS Code Extension (FR-VSC)

| ID | Requirement | Pri | Rel | Acceptance criterion |
|---|---|---|---|---|
| FR-VSC-001 | Activation events SHALL be: `onNotebook:jupyter-notebook`, `onLanguage:python`, `workspaceContains:**/pyproject.toml`, `workspaceContains:**/requirements*.txt`, `workspaceContains:**/*.ipynb`, and EnvLens commands. Activation SHALL add < 150 ms to editor start (measured, §6.1). | M | R1 | Extension bisect/profiler measurement. |
| FR-VSC-002 | Triggers: notebook open; kernel change; Python interpreter change (Environments API event); `.py` open/save (debounced); save of any manifest or lock file; terminal shell-integration event for a completed `pip`/`uv`/`conda`/`poetry` install command; window focus after 10 min idle (cheap revalidation). | M | R1 | Each trigger covered by integration test. |
| FR-VSC-003 | Status bar item SHALL show `$(check) Env OK`, `$(warning) Env: N`, `$(error) Env: N`, `$(sync~spin) Checking…` or `$(circle-slash) Env: not analysed`, with a tooltip summarising the interpreter in use and the top finding; clicking opens the report. Colour SHALL never be the only signal. | M | R1 | Screen-reader text verified. |
| FR-VSC-004 | Interpreter resolution SHALL use the Python extension's Environments API when installed; otherwise the extension's own discovery plus `python.defaultInterpreterPath`, and shall say "Python extension not installed — limited context detection". | M | R1 | Tested with and without ms-python.python. |
| FR-VSC-005 | Findings with a location SHALL be published as VS Code Diagnostics (Problems panel, squiggles) with source `EnvLens`, the finding ID as code, and a link to the explanation. Findings without a location SHALL appear in the report view and status bar, not as fake file diagnostics. | M | R1 | Problems panel shows EL301 on import line. |
| FR-VSC-006 | Quick fixes (Code Actions) SHALL be offered: "Install X into <env name>", "Select project interpreter (.venv)", "Switch kernel to .venv", "Install ipykernel into .venv", "Add X to pyproject.toml", "Ignore EL### for this line", "Explain". | M | R1 | Each action has an integration test. |
| FR-VSC-007 | The report view SHALL be a webview panel with: summary, interpreter map (which context uses which Python), findings grouped by severity, per-finding Why/Sign/Fix/Alternatives, copy buttons, "Run in terminal", "Run with progress" (executor), and "Copy redacted report". | M | R1 | Visual and a11y tests. |
| FR-VSC-008 | The webview SHALL use a strict Content Security Policy (`default-src 'none'`; scripts by nonce; styles from extension URI), `localResourceRoots` limited to the extension's media folder, and SHALL escape every string from the engine. Messages from the webview SHALL carry action IDs only; the extension looks up the plan by ID. | M | R1 | Security review; injection test with finding text containing HTML/JS. |
| FR-VSC-009 | "Run in terminal" SHALL open (or reuse) a terminal named "EnvLens", detect its shell, send the shell-rendered command (FR-FIX-003) and, if shell integration is available, watch the exit code and re-check on completion. Without shell integration, it SHALL re-check when the user clicks "I ran it" or after manifest/site-packages change is detected. | M | R1 | Both modes tested. |
| FR-VSC-010 | Workspace Trust: in Restricted Mode the extension SHALL perform static-only analysis (no interpreter execution, no fixes) and show "Trust this folder to enable full checks". `capabilities.untrustedWorkspaces` = `limited`. | M | R1 | Untrusted folder fixture: no subprocess spawned. |
| FR-VSC-011 | Virtual workspaces (e.g. github.dev) SHALL be declared unsupported (`virtualWorkspaces: false`) with a clear message. | M | R1 | Manifest check. |
| FR-VSC-012 | Remote: `extensionKind: ["workspace"]` so the engine runs where the Python environment is (WSL, SSH, container, Codespaces). Paths SHALL never be translated across machines by string manipulation. | M | R1 | Remote matrix tests (§10). |
| FR-VSC-013 | The extension SHALL run the engine via `envlens serve --stdio` in a long-lived child process, restart it on crash with exponential backoff (1 s, 2 s, 4 s … max 60 s, max 5 restarts per 10 min), and fall back to one-shot CLI calls if the server keeps failing. | M | R1 | Crash-loop fault test. |
| FR-VSC-014 | Requests SHALL be cancellable; when a newer trigger arrives the older request is cancelled. Stale results SHALL never overwrite newer results (request sequence numbers). | M | R1 | Race test with rapid kernel switching. |
| FR-VSC-015 | An "EnvLens" output channel SHALL log at the configured level, with paths redacted unless `envlens.log.showPaths` is true. | M | R1 | Log review. |
| FR-VSC-016 | Commands (Command Palette): `EnvLens: Check Current File/Notebook`, `EnvLens: Scan Workspace`, `EnvLens: Show Report`, `EnvLens: Fix All Safe Issues…`, `EnvLens: Create Project Environment…`, `EnvLens: List Kernels`, `EnvLens: Prune Stale Kernels…`, `EnvLens: Explain Finding…`, `EnvLens: Copy Redacted Report`, `EnvLens: Preview Demo Report`, `EnvLens: Show Logs`, `EnvLens: Restart Engine`. | M | R1 | Command contribution test. |
| FR-VSC-017 | Settings (see §4.10.1) SHALL be contributed with descriptions, defaults, scopes (`resource` where per-folder makes sense) and `markdownDescription`. | M | R1 | Settings UI review. |
| FR-VSC-018 | First-run experience: a non-modal notification after the first check with findings, never more than one EnvLens notification per 10 minutes per workspace; a "Don't show again for this workspace" option. No walkthrough pop-ups on install. | M | R1 | Notification throttle test. |
| FR-VSC-019 | The extension SHALL be published to the Visual Studio Marketplace and Open VSX with the same version, and SHALL declare an engine range compatible with current Cursor/Windsurf/VSCodium builds. | M | R1 | Release checklist. |
| FR-VSC-020 | If no usable Python exists, the extension SHALL still run TypeScript-side static checks (Store stub detection, `pyvenv.cfg` home missing, kernelspec `argv[0]` missing) and show EL001 with OS-specific install guidance. | M | R1 | Machine-without-Python test. |
| FR-VSC-021 | Telemetry (R2, optional) SHALL respect `vscode.env.isTelemetryEnabled` and `envlens.telemetry.enabled` (default false), send only finding IDs, counts, durations and versions — never paths, package names from private indexes, file names or code. | C | R2 | Payload schema review. |
| FR-VSC-022 | UI strings SHALL be externalised (`vscode-l10n`) for localisation; R1 ships English. | S | R1 | No hard-coded UI strings in code review. |

#### 4.10.1 Extension Settings

| Setting | Type | Default | Scope |
|---|---|---|---|
| `envlens.enable` | boolean | `true` | resource |
| `envlens.checkOn` | array of `open`, `save`, `kernelChange`, `interpreterChange`, `manifestChange`, `terminalInstall` | all | resource |
| `envlens.pythonFiles.enabled` | boolean | `true` | resource |
| `envlens.notebooks.enabled` | boolean | `true` | resource |
| `envlens.importDiagnostics` | `off` \| `openFiles` \| `workspace` | `openFiles` | resource |
| `envlens.severityOverrides` | object `{ "EL302": "info" }` | `{}` | resource |
| `envlens.ignore` | array of IDs | `[]` | resource |
| `envlens.deepChecks` | boolean | `false` | resource |
| `envlens.engine.pythonPath` | string (host interpreter override) | `""` | machine-overridable |
| `envlens.engine.timeoutSeconds` | number 2–120 | `10` | machine-overridable |
| `envlens.fix.confirm` | `always` \| `perSession` | `always` | application |
| `envlens.fix.preferManager` | `auto` \| `pip` \| `uv` \| `conda` \| `poetry` \| `pdm` | `auto` | resource |
| `envlens.notifications` | `smart` \| `statusBarOnly` \| `off` | `smart` | resource |
| `envlens.log.level` | `error` \| `warn` \| `info` \| `debug` | `warn` | application |
| `envlens.log.showPaths` | boolean | `false` | application |
| `envlens.telemetry.enabled` | boolean | `false` | application |

### 4.11 Reporting and CI (FR-REP)

| ID | Requirement | Pri | Rel | Acceptance criterion |
|---|---|---|---|---|
| FR-REP-001 | Text output SHALL follow the message style guide (Appendix B): headline, What happened, Why, How you'd notice, Fix (copy-ready), Alternative. | M | R1 | Snapshot tests. |
| FR-REP-002 | SARIF output SHALL map findings to `results` with `ruleId`, level, locations (when present) and `fixes` descriptions, and validate against SARIF 2.1.0. | M | R1 | GitHub code-scanning upload accepted in test repo. |
| FR-REP-003 | JUnit output SHALL produce one testcase per check run for CI dashboards. | C | R1 | Jenkins/GitLab parse test. |
| FR-REP-004 | A GitHub Action (`envlens/action`) and a pre-commit hook SHALL be provided. | S | R1 | Example workflows pass. |
| FR-REP-005 | `report --redact` SHALL replace the home directory with `~`, the user name with `<user>`, the machine name with `<host>`, and private index URLs/credentials with `<redacted>`, and SHALL show the user the bundle before saving. | M | R1 | Redaction tests with credentials in index URLs. |

### 4.12 Demo and Education (FR-EDU)

| ID | Requirement | Pri | Rel | Acceptance criterion |
|---|---|---|---|---|
| FR-EDU-001 | `envlens demo` SHALL offer named scenarios (phantom-venv, numpy-abi, missing-ipykernel, shadowing, pep668, wrong-terminal) rendered from fixture data, clearly labelled "SIMULATED". | M | R1 | No filesystem writes during demo (verified by test). |
| FR-EDU-002 | `envlens explain` SHALL give a longer, beginner-level explanation with a diagram-free ASCII "who runs what" map. | S | R1 | Content review. |

## 5. Exception Handling and Critical Scenarios

### 5.1 Principles

1. **Never make it worse.** No action changes an environment without a shown plan, a snapshot and an explicit yes.
2. **Never crash silently.** Every failure becomes a finding (EL9xx for EnvLens's own failures) with a plain explanation, or an exit code with a message.
3. **Degrade, don't stop.** Probe → static mode → TypeScript-only checks. Each step down is visible to the user ("limited checks because…").
4. **One fault, one place.** A bad file, manifest, rule or environment affects only its own results.
5. **Bounded everything.** Every subprocess has a timeout, every file read has a size cap (manifests 5 MB, `.py` 2 MB, notebooks 50 MB with outputs skipped), every recursion has a depth limit.
6. **Errors are data.** Exceptions inside the engine are caught at module boundaries, turned into structured errors with an ID, and logged with a correlation ID; tracebacks appear only with `--debug` or in the redacted bundle.

### 5.2 Engine-Level Exception Policy

| Layer | Catches | Converts to | Continues? |
|---|---|---|---|
| Probe | Any exception per fact group | `facts.<group>.error` with type and message | Yes, other groups still reported |
| Probe runner | Spawn failure, timeout, non-zero exit, invalid JSON, oversize output (> 20 MB) | EL901–EL906, then static mode | Yes |
| Static inspector | Unreadable/corrupt metadata files | EL910 per distribution, skip it | Yes |
| Source analyzer | `SyntaxError`, `UnicodeDecodeError`, `RecursionError`, oversize file | EL390 / EL395 per file | Yes |
| Manifest reader | Parse errors, include cycles, oversize | EL392 / EL393 | Yes, without that manifest |
| Rule engine | Bad rule data, specifier parse error | EL920 per rule, rule skipped | Yes |
| Fix executor | Command failure, lock, interrupt | EL93x + stop + undo guidance | No — stop at first failed step |
| Top level | Anything uncaught | EL999 + exit 6 + bundle | No |

### 5.3 Critical Scenario Catalogue

| # | Scenario | Detection | System behaviour | User-facing message (summary) |
|---|---|---|---|---|
| X-01 | Target interpreter path does not exist | `stat` fails | Static mode if prefix exists; else EL010 | "The Python this project points to was deleted or moved." |
| X-02 | Venv moved/renamed (hard-coded paths in scripts, `pyvenv.cfg home` valid) | Prefix ≠ path recorded in `bin/activate`/`Scripts` launchers | EL014 warning; recommend recreate | "This environment was moved. Venvs can't be moved; recreate it." |
| X-03 | Base Python of a venv uninstalled/upgraded (Homebrew, Windows installer) | `pyvenv.cfg home` missing or version differs | EL010/EL011; static mode | "The Python this venv was built from is gone. Recreate the venv." |
| X-04 | Interpreter hangs on start (antivirus scan, network drive, broken `sitecustomize`) | Probe timeout | Kill process tree; EL902; static mode; suggest `--timeout` | "Python didn't respond within 10 s." |
| X-05 | Interpreter crashes (segfault, DLL load failure, `0xC0000135`) | Negative exit/NTSTATUS code | EL903 with decoded code; static mode | "Python crashed while starting (missing system library)." |
| X-06 | Python 2 or < 3.8 target | Probe reports version | EL020 error; limited checks | "This is Python 2.7; most packages no longer support it." |
| X-07 | Microsoft Store alias stub / exit code 9009 | Path in `WindowsApps` + size 0 or 9009 | EL012; exclude from targets | "This 'python' only opens the Microsoft Store." |
| X-08 | Conda env used without activation on Windows (DLLs in `Library\bin` not on `PATH`) | Conda prefix + deep-mode `ImportError: DLL load failed` or RC-TERM not activated | EL331; fix: select conda env in VS Code or `conda run -p` | "Conda packages need the env activated on Windows." |
| X-09 | Architecture mismatch (32-bit Python on 64-bit Windows; x86_64 Python under Rosetta on Apple Silicon; wheels built for another arch) | Probe `platform.machine`, pointer size, wheel tags in `WHEEL` files | EL040/EL041 | "This Python is 32-bit; many data packages only ship 64-bit." |
| X-10 | NumPy 2 ABI break (`numpy.dtype size changed`) | Rule pack + deep mode | EL201 with both fix alternatives | "Your pandas was built for NumPy 1, but NumPy 2 is installed." |
| X-11 | Package files locked by running kernel/process (Windows) | Process scan for interpreter path (best-effort), or pip `WinError 5/32` | EL904 before fix; EL934 after failure | "Close the running notebook kernel, then retry." |
| X-12 | PEP 668 externally managed Python | `EXTERNALLY-MANAGED` file | EL050; planner creates venv; never `--break-system-packages` | "This is your OS's Python. Use a project venv instead." |
| X-13 | No `pip` in target (`ensurepip` stripped, Debian `python3-venv` missing) | Probe | EL051; fix `-m ensurepip` or distro package hint | "pip isn't installed in this environment." |
| X-14 | pip itself broken (partial upgrade) | `-m pip --version` fails | EL052; fix `-m ensurepip --upgrade` | "pip is damaged; repair it first." |
| X-15 | Duplicate/conflicting dist-info for one package | Two metadata dirs with same name | EL060 | "Two versions of numpy are installed on top of each other." |
| X-16 | User site packages leaking into venv/kernel | `ENABLE_USER_SITE` + user site contains overlapping dists | EL061 | "Packages in your user folder override this environment." |
| X-17 | `PYTHONPATH`/`PYTHONHOME` set globally | Environment captured as data | EL062 (PYTHONHOME = error) | "A global setting forces Python to look in other folders." |
| X-18 | Local file shadows a module (`random.py`, `numpy.py`) | Source scan | EL304 | "Your file numpy.py hides the real NumPy." |
| X-19 | Corrupt/unreadable `METADATA` or `RECORD` | Parse error | EL910 per package; continue | "Package info for X is damaged; reinstall X." |
| X-20 | Non-UTF-8 output / Windows code page | `-X utf8`; decode with `errors="replace"` | Continue; EL905 info if replacement happened | — |
| X-21 | Paths with spaces, non-ASCII, `&`, `%`, quotes, OneDrive placeholders | Path analysis | Correct quoting; EL070 warning for OneDrive "Files On-Demand" envs | "Your venv is in OneDrive; syncing can corrupt it." |
| X-22 | Windows MAX_PATH (260) exceeded | Path length + `LongPathsEnabled` registry read | EL071 | "Path too long for Windows; enable long paths or use a shorter folder." |
| X-23 | Read-only or permission-denied environment | `os.access` + failure codes | EL072; no fix offered except new venv | "You don't have permission to change this environment." |
| X-24 | Disk full during fix | `ENOSPC`/`ERROR_DISK_FULL` | Stop; EL935; undo command | "Disk is full; free space and run the undo command." |
| X-25 | Network failure / proxy / private index unreachable during fix | pip exit + message classifier | Stop; EL936; mention `PIP_INDEX_URL` from config | "Couldn't reach the package index." |
| X-26 | Resolver conflict during fix | pip/uv resolver error text | Stop; EL937; show conflicting requirements; suggest alternative fix | "These packages can't be installed together." |
| X-27 | Build from source required (no wheel for this Python/platform) | pip output "Building wheel" failure | EL938; suggest supported Python version or conda | "No ready-made version for Python 3.14 yet." |
| X-28 | User cancels (Ctrl+C / Cancel button) mid-fix | Signal / cancellation token | Let current step finish or terminate gracefully (5 s), stop, print state and undo | "Stopped after step 1 of 3. Undo: …" |
| X-29 | Two EnvLens instances fixing same env | Lock file | Second waits 30 s then EL903 | "Another fix is running in this environment." |
| X-30 | Concurrent checks / rapid triggers | Sequence numbers, cancellation | Only latest result shown | — |
| X-31 | Huge environment (5,000+ distributions) or monorepo | Counts | Streamed parsing; partial results flagged EL391 if limits hit | "Large project: checked 5,000 of 12,431 files." |
| X-32 | Notebook JSON invalid or huge outputs | Parse error / size | EL395; outputs never parsed beyond cell source | "This notebook file is damaged." |
| X-33 | Remote kernel (Jupyter server URL) | Kernel connection type | EL190 limited; no local fixes offered | "This kernel runs on another machine." |
| X-34 | WSL/SSH/container path confusion | `extensionKind: workspace`; no path translation | Checks run remotely; local Windows Python ignored | — |
| X-35 | Python extension or Jupyter extension missing/disabled | API lookup fails | Reduced mode; info EL180 | "Install the Python extension for full detection." |
| X-36 | Untrusted workspace | Workspace Trust API | Static only; no subprocess | "Trust this folder to enable full checks." |
| X-37 | Engine crash loop | Restart counter | Backoff, fall back to one-shot, then status "EnvLens engine stopped" with Restart action | "EnvLens stopped after repeated errors. View logs." |
| X-38 | Corrupt or newer-schema rule pack (local or downloaded) | Schema validation / version check | Reject; use bundled; EL920/EL921 | "Your custom rules file has an error at rules[3].fix." |
| X-39 | Corrupt config | TOML/JSON parse error | Exit 2 (CLI); extension uses defaults + EL394 | "envlens.toml line 4: expected '='." |
| X-40 | Kernelspec points to a shell wrapper / non-Python launcher (`conda run`, `uv run`) | `argv` analysis | Resolve wrapped interpreter where possible; otherwise EL106 info | "This kernel starts Python through 'uv run'; checked the env it uses." |
| X-41 | Symlink loops in workspace | Visited real-path set | Skip loop; continue | — |
| X-42 | Clock skew / mtime unreliable (network FS) | Cache validation also uses size + dist count | Fallback to content hash on mismatch | — |
| X-43 | Antivirus quarantines probe temp file | Spawn failure with ENOENT | Retry using `-c` inline probe | — |
| X-44 | Extension updated while engine running | Version handshake mismatch | Restart engine transparently | — |
| X-45 | State directory not writable | Write test | Run without cache/snapshots; fixes disabled (snapshot is mandatory) with EL940 | "Can't save a backup, so fixes are disabled." |

### 5.4 Recovery and Rollback

1. A snapshot is mandatory before any fix (FR-FIX-006). If a snapshot cannot be written, fixing is disabled (X-45).
2. Undo is expressed as an install of the exact previous versions (`"<python>" -m pip install "pkg==old" ...`) or `uv pip sync`/`conda install --revision N` where the manager supports it.
3. Undo is offered, never automatic; automatic rollback after a failed resolver step can cause more damage than it repairs.
4. Snapshots older than 30 days or beyond the last 20 per environment are pruned.
5. When an environment is beyond repair (X-02, X-03, X-15 severe), the recommended fix is "recreate", with a plan that exports current requirements first.

## 6. Non-Functional Requirements

### 6.1 Performance

Reference machine: 4-core laptop CPU, SSD, 16 GB RAM; environment of 300 distributions; project of 200 `.py` files.

| ID | Requirement | Target |
|---|---|---|
| NFR-PERF-001 | Cold check of one notebook or file (probe + rules) | ≤ 1.5 s p95 |
| NFR-PERF-002 | Warm check (cache hit) | ≤ 150 ms p95 |
| NFR-PERF-003 | Static-mode check | ≤ 500 ms p95 |
| NFR-PERF-004 | Full project scan (200 files) | ≤ 4 s p95 |
| NFR-PERF-005 | Extension activation overhead | ≤ 150 ms |
| NFR-PERF-006 | Engine server memory | ≤ 80 MB RSS steady state |
| NFR-PERF-007 | Editor responsiveness | No synchronous work > 50 ms on the extension host thread |
| NFR-PERF-008 | Wheel size / VSIX size | ≤ 300 KB / ≤ 3 MB |

### 6.2 Reliability and Availability

| ID | Requirement |
|---|---|
| NFR-REL-001 | Crash-free sessions ≥ 99.5% (measured via opt-in telemetry or issue rate in R2). |
| NFR-REL-002 | Zero known cases where EnvLens changed an environment without confirmation (release blocker). |
| NFR-REL-003 | False-positive rate for `error` severity ≤ 2% on the 200-project validation corpus; for `warning` ≤ 10%. |
| NFR-REL-004 | All outputs deterministic for identical inputs (FR-RULE-003). |
| NFR-REL-005 | Engine survives all 45 scenarios in §5.3 without an unhandled exception (fault-injection suite). |

### 6.3 Security

| ID | Requirement |
|---|---|
| NFR-SEC-001 | No user code or third-party code is executed except in opt-in deep mode, which runs in a separate subprocess with timeout, neutral cwd and `-I`. |
| NFR-SEC-002 | No subprocess is launched through a shell by the engine. All arguments are arrays. |
| NFR-SEC-003 | No network access unless the user enables rule updates; then only to one HTTPS endpoint with signature verification. |
| NFR-SEC-004 | Webview CSP per FR-VSC-008; no `eval`, no inline handlers, no remote content. |
| NFR-SEC-005 | Supply chain: PyPI Trusted Publishing (OIDC), Sigstore attestations, VSIX published from CI only, SBOM (CycloneDX) per release, dependency review for extension dev-dependencies, reproducible wheel builds. |
| NFR-SEC-006 | Secrets: index URLs with credentials are redacted in logs, reports and UI. |
| NFR-SEC-007 | Temp files created with `mkstemp`/exclusive create in a private directory (0700 on POSIX), deleted in `finally`. |
| NFR-SEC-008 | A `SECURITY.md` with a private disclosure channel and 90-day disclosure policy. |

### 6.4 Privacy

| ID | Requirement |
|---|---|
| NFR-PRIV-001 | No data leaves the machine by default. |
| NFR-PRIV-002 | Optional telemetry (R2) is opt-in, documented field-by-field, and contains no paths, file names, user names or code. |
| NFR-PRIV-003 | Redacted reports are previewed before being saved or copied. |

### 6.5 Usability and Accessibility

| ID | Requirement |
|---|---|
| NFR-USE-001 | Every finding's headline is ≤ 90 characters, starts with what is wrong in plain words, and avoids jargon or explains it inline. |
| NFR-USE-002 | Readability of explanations at or below US grade 9 (Flesch–Kincaid) for `explain` text; checked in CI. |
| NFR-USE-003 | Every fix is copy-paste-ready for the user's shell. |
| NFR-USE-004 | Webview meets WCAG 2.1 AA: keyboard operable, visible focus, 4.5:1 contrast in light/dark/high-contrast themes, ARIA landmarks, severity conveyed by text + icon, not colour alone. |
| NFR-USE-005 | Notifications are throttled (FR-VSC-018); the status bar is the default channel. |

### 6.6 Compatibility, Portability and Maintainability

| ID | Requirement |
|---|---|
| NFR-COMP-001 | Test matrix: {Windows, macOS, Linux} × host Python {3.8, 3.10, 3.12, 3.13, 3.14} × env type {venv, uv, conda, Poetry, system}. |
| NFR-COMP-002 | Report JSON schema follows semantic versioning; additive changes only within a major version. |
| NFR-MAINT-001 | Core line coverage ≥ 90%, branch coverage ≥ 80%; extension ≥ 75%. |
| NFR-MAINT-002 | Static typing: Core passes `mypy --strict` (on 3.10+ syntax checks), extension `tsc --strict`. |
| NFR-MAINT-003 | Adding a rule requires only JSON + a fixture test; no code change. |
| NFR-MAINT-004 | Module size limit 800 lines; cyclomatic complexity ≤ 15 per function, enforced by linters. |

### 6.7 Observability

| ID | Requirement |
|---|---|
| NFR-OBS-001 | Each run has a correlation ID present in logs, report JSON and error messages. |
| NFR-OBS-002 | `--debug` prints timing per phase (discover, probe, analyse, rules, render). |
| NFR-OBS-003 | `report --redact` bundles: versions, config (redacted), report JSON, last 500 log lines, timings. |

## 7. Data Requirements

### 7.1 Report Contract (`report.v1`) — Key Fields

| Field | Type | Notes |
|---|---|---|
| `schema` | string | `"envlens.report/1"` |
| `engine_version`, `rulepack_version` | string | SemVer / date-version |
| `run_id` | string | Correlation ID |
| `mode` | enum | `full`, `static`, `limited` |
| `contexts[]` | object | `{id: "RC-NB", interpreter_ref, source, confidence}` |
| `interpreters[]` | object | `{ref, path, real_path, version, implementation, arch, kind: venv/conda/system/…, manager, health}` |
| `findings[]` | object | `{id, rule_id, severity, confidence, title, explain, sign, evidence[], location?, contexts[], fix_plan_ref?, suppressed}` |
| `fix_plans[]` | object | `{ref, target_interpreter_ref, steps[{argv, shell_rendered{pwsh,cmd,posix,fish}, undo_argv, verify}], requires_restart[], risk: low/medium/high}` |
| `errors[]` | object | EnvLens's own errors (EL9xx) |
| `timings` | object | ms per phase |

### 7.2 Location Model

`{ file, cell_index?, line, column, end_line, end_column }` — 1-based lines, 0-based columns (matching SARIF/VS Code conversion rules documented in code).

### 7.3 Persistent State

| Item | Location | Retention |
|---|---|---|
| Probe cache | `<user cache dir>/envlens/cache/` | 7 days or invalidation |
| Snapshots | `<user state dir>/envlens/snapshots/` | 30 days / 20 per env |
| Locks | `<user state dir>/envlens/locks/` | Removed on exit; stale after 10 min (PID check) |
| Logs | Extension output channel; CLI stderr; optional file with `--log-file` | User-managed |

User dirs follow platform conventions (XDG on Linux, `~/Library/Caches` on macOS, `%LOCALAPPDATA%` on Windows).

## 8. External Interface Requirements

### 8.1 User Interfaces

- CLI text UI (FR-CLI, Appendix B style).
- VS Code: status bar item, Problems panel diagnostics, Code Actions, hover on import (installed version, env, distribution), report webview, output channel, notifications, Command Palette.

### 8.2 Software Interfaces

| Interface | Use | Fallback |
|---|---|---|
| `@vscode/python-extension` Environments API | Selected interpreter per folder, change events, environment list | Own discovery + settings |
| Jupyter extension / notebook API | Selected kernel; restart kernel | Notebook metadata + kernelspec matching |
| VS Code Terminal shell integration API | Exit codes of fix commands; detect installs | Manual "I ran it" + file watchers |
| Package managers (pip, uv, conda, poetry, pdm, pixi) | Fix execution | Generic pip with warning |
| Jupyter data/config paths | Kernelspec discovery | Computed per-platform defaults |

### 8.3 Engine Protocol (`envlens serve --stdio`)

JSON-RPC 2.0 over stdio with `Content-Length` framing. Methods: `initialize` (version handshake), `check`, `scan`, `planFix`, `applyFix` (streams progress notifications), `explain`, `cancel` (`$/cancelRequest`), `shutdown`. Every response includes `run_id`. Protocol version mismatch → the extension restarts the bundled engine (X-44).

### 8.4 Hardware and Communication Interfaces

None required. Optional HTTPS for rule updates (R2).

## 9. Security Threat Model (STRIDE Summary)

| Threat | Example | Mitigation |
|---|---|---|
| Spoofing | Malicious `python.exe` in workspace chosen as target | Workspace Trust gating; discovered in-workspace interpreters shown with path before use; probe runs with timeout and no secrets in env |
| Tampering | Modified rule pack or local rules injecting commands | Rules cannot contain free-form commands: fixes are structured (`manager`, `action`, `packages`, `specifiers`) and rendered by EnvLens; specifiers validated against PEP 508 grammar |
| Repudiation | "EnvLens broke my env" | Snapshots + logged plan + correlation ID |
| Information disclosure | Paths/credentials in shared reports | Redaction (FR-REP-005), log path hiding |
| Denial of service | Huge files, symlink loops, hanging interpreter | Size caps, loop detection, timeouts |
| Elevation of privilege | Fix runs with sudo / into system Python | Never sudo; PEP 668 respected; system interpreters not modified |
| Injection | Package or path names containing shell metacharacters reaching the terminal | Argument arrays; shell-specific quoting with property tests; package names validated against PEP 508 name regex |
| Webview XSS | Finding text with `<script>` | CSP + escaping + action-ID messaging |

## 10. Verification and Validation

### 10.1 Test Levels

| Level | Scope | Tooling |
|---|---|---|
| Unit | Version parser, specifier matching, quoting, import extraction, mapping | `unittest` (stdlib), property tests via a vendored minimal generator (dev-only `hypothesis` allowed in test extras) |
| Golden | Report JSON / text / SARIF for ~150 fixture projects | Snapshot comparison |
| Real-environment | Build real venv/uv/conda/Poetry envs in CI, introduce faults (NumPy ABI, missing ipykernel, moved venv, PEP 668) | GitHub Actions matrix (Windows, macOS, Ubuntu, Alpine container) |
| Fault injection | All §5.3 scenarios | Fake interpreters (scripts that hang, crash, print garbage) |
| Extension integration | Triggers, diagnostics, code actions, webview, Workspace Trust, terminal | `@vscode/test-electron`, `@vscode/test-cli` |
| Remote | WSL, SSH, Dev Container | Scheduled nightly jobs |
| Accessibility | Webview | axe-core in headless test + manual screen-reader pass per release |
| Performance | §6.1 budgets | Benchmarks in CI with regression threshold 15% |
| Validation corpus | 200 public projects + 50 student-style projects | False-positive tracking (NFR-REL-003) |

### 10.2 Release Exit Criteria (R1)

1. All **M** requirements implemented and passing their AC.
2. No open Severity-1/2 defects; zero instances of NFR-REL-002.
3. Performance budgets met on reference machine.
4. Security review and threat-model sign-off; CSP verified.
5. Name availability confirmed (§1.2 gate).
6. Docs: README, `explain` texts, rule-authoring guide.

## 11. Release and Versioning

| ID | Requirement |
|---|---|
| REL-001 | EnvLens starts at **1.0.0** on PyPI as `envlens`. |
| REL-002 | Versioning: SemVer for engine and extension (kept in lock-step on minor versions); rule pack uses date versions (`2026.12.1`) and can ship independently in patch releases. |
| REL-003 | Deprecation policy: anything public (CLI flag, config key, JSON field, finding ID) is deprecated for at least two minor releases before removal. Finding IDs are never reused. |

## 12. Risks and Mitigations

| ID | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| RSK-01 | Python/Jupyter extension APIs change or stay limited for kernel info | Medium | High | Fallback layers (FR-VSC-004, A-02); pin tested API versions; contract tests nightly against Insiders |
| RSK-02 | False positives on import checks damage trust | Medium | High | Confidence levels, guard-context analysis, corpus testing, warnings default for uncertain cases |
| RSK-03 | A fix damages an environment | Low | Critical | Confirmation, snapshot, lock, kernel shutdown prompt, never sudo, stop on first failure |
| RSK-04 | Rule pack goes stale as ecosystems move | High | Medium | `last_reviewed` field; quarterly review; community rule PRs with fixture requirement |
| RSK-05 | Zero-dependency rule slows development (TOML, signatures) | Medium | Low | Small vetted vendored modules with licence/SBOM tracking |
| RSK-06 | Name conflict discovered late | Low | Medium | §1.2 pre-release gate with fallback names |
| RSK-07 | Performance on huge conda envs | Medium | Medium | Streaming metadata reads, cache, limits with partial results |
| RSK-08 | Fork editors (Cursor, Windsurf) lag VS Code API versions | Medium | Medium | Conservative `engines.vscode`; feature detection at runtime |

## 13. Roadmap (Indicative)

| Phase | Content | Exit |
|---|---|---|
| R1-M1 Foundation | Report contract, probe/static split, CLI formats and exit codes, config | Notebook checks in the CLI + JSON/SARIF |
| R1-M2 Scripts | `.py` run contexts, import analysis, manifests, shadowing | FR-PY / FR-MAN M items pass |
| R1-M3 Extension | Engine server, diagnostics, quick fixes, webview, trust, remote | FR-VSC M items pass |
| R1-M4 Safe fixes | Planner per manager, quoting, snapshot/lock/undo, kernel shutdown | FR-FIX M items + fault suite pass |
| R1-M5 Hardening | Performance, a11y, security review, corpus validation | §10.2 exit criteria |
| R2 | Signed online rules, telemetry (opt-in), lock-drift depth, JupyterLab/pre-commit polish | — |
| R3 | PyCharm plugin, JupyterLab extension, LSP for other editors | — |

## Appendix A. Check Catalogue

| ID | Title | Severity | Context | Source req. |
|---|---|---|---|---|
| EL001 | No Python interpreter found | error | all | FR-VSC-020 |
| EL010 | Interpreter or venv base Python missing | error | all | FR-DISC-007 |
| EL011 | Venv base Python version changed | error | all | FR-DISC-007 |
| EL012 | Microsoft Store alias stub, not a real Python | warning | all | FR-DISC-005 |
| EL014 | Virtual environment was moved | warning | all | X-02 |
| EL020 | Python version too old / end of life | error/warning | all | X-06 |
| EL040 | 32-bit interpreter on 64-bit OS | warning | all | X-09 |
| EL041 | Emulated architecture (Rosetta/ARM64EC) mismatch | warning | all | X-09 |
| EL050 | Externally managed (PEP 668) interpreter targeted | warning | all | FR-FIX-009 |
| EL051 | pip missing | warning | all | X-13 |
| EL052 | pip broken | error | all | X-14 |
| EL060 | Duplicate metadata for one distribution | error | all | X-15 |
| EL061 | User site-packages overlap | warning | all | X-16 |
| EL062 | `PYTHONPATH`/`PYTHONHOME` set | warning/error | all | X-17 |
| EL070 | Environment in cloud-synced folder | warning | all | X-21 |
| EL071 | Windows long-path limit risk | warning | all | X-22 |
| EL072 | Environment not writable | info | all | X-23 |
| EL101 | Notebook kernel is not the project environment (phantom venv) | error | RC-NB | FR-NB-001 |
| EL102 | `ipykernel` missing in project environment | error | RC-NB | FR-NB-002 |
| EL103 | Stale kernelspec (interpreter missing) | warning | RC-NB | FR-NB-003 |
| EL104 | Kernelspec name/interpreter mismatch | info | RC-NB | FR-NB-003 |
| EL105 | `!pip` targets another interpreter | warning | RC-NB | FR-NB-005 |
| EL106 | Kernel launched through wrapper | info | RC-NB | X-40 |
| EL110 | Selected interpreter is not the project environment | error | RC-RUN | FR-PY-002 |
| EL111 | Debug configuration interpreter differs/missing | warning | RC-DBG | FR-PY-003 |
| EL112 | Terminal environment differs from Run interpreter | warning | RC-TERM | FR-PY-004 |
| EL113 | Shebang points to another/missing interpreter | warning | RC-SHEBANG | FR-PY-005 |
| EL180 | Python/Jupyter extension unavailable — limited detection | info | editor | X-35 |
| EL190 | Kernel not analysed (non-Python or remote) | info | RC-NB | FR-NB-007 |
| EL2xx | Rule-pack known-bad combinations (e.g. EL201 NumPy 2 ABI) | per rule | all | FR-RULE-002 |
| EL250 | Broken installed dependency (`Requires-Dist` unmet) | error/warning | all | FR-INSP-002 |
| EL301 | Import cannot be resolved in target | error | RC-RUN/NB | FR-PY-015 |
| EL302 | Imported but not declared | warning | project | FR-PY-017 |
| EL303 | Stdlib module not available in this Python version | error | all | FR-PY-013 |
| EL304 | Local file shadows a module | error | all | FR-PY-016 |
| EL305 | Declared but not installed | error | project | FR-PY-017 |
| EL306 | Declared but never imported | info (off) | project | FR-PY-017 |
| EL320 | Installed version violates declared specifier | error | project | FR-MAN-004 |
| EL321 | Python version violates `requires-python` | error | project | FR-MAN-005 |
| EL322 | Lock file drift | warning | project | FR-MAN-006 |
| EL330 | pip used inside conda environment | info | conda | FR-FIX-002 |
| EL331 | Conda environment not activated (Windows DLLs) | warning | conda | X-08 |
| EL39x | Analysis notes (syntax error, limits, manifest errors, config) | info/warning | — | §5 |
| EL9xx | EnvLens internal/runtime errors | error | — | §5.2 |

## Appendix B. Message Style Guide

1. **Headline**: what is wrong, in user terms. *"Your notebook is using a different Python than your project."*
2. **Why**: one or two sentences, no unexplained jargon. Define a term the first time ("a *kernel* is the Python process that runs your cells").
3. **How you'd notice** (`sign`): the exact error users see, quoted, so search engines and memory connect.
4. **Fix**: one primary, copy-ready command for the detected shell, targeting the exact interpreter.
5. **Alternative**: at most one; say when to prefer it.
6. **After**: what to do next ("Restart the kernel").
7. Never blame the user; never say "simply" or "just"; never use all-caps except severity labels.

**Example (text format)**

```
EnvLens 1.0.0  ·  project: my-analysis  ·  mode: full

[ERROR] EL101  Your notebook is using a different Python than your project.
  Notebook kernel : C:\Users\<user>\AppData\Local\Programs\Python\Python312\python.exe
  Project env     : .venv (Python 3.12.7)
  Why   : You installed packages into .venv, but the notebook runs another Python,
          so it cannot see them.
  Sign  : ModuleNotFoundError: No module named 'pandas'
  Fix   : Select the kernel ".venv (Python 3.12.7)" — or run:
          & "C:\work\my-analysis\.venv\Scripts\python.exe" -m pip install ipykernel
  After : Reopen the kernel picker and choose .venv.

1 error, 0 warnings  ·  exit code 1
```

## Appendix C. Traceability Matrix (Excerpt)

| Business need | Requirements | Verification |
|---|---|---|
| Catch phantom venv before running a cell | FR-NB-001, FR-NB-002, FR-VSC-002, FR-VSC-006 | Integration tests T-NB-01..06 |
| Same protection for `.py` files | FR-PY-001..006, FR-PY-010..020 | Golden + integration T-PY-01..30 |
| Explain NumPy ABI errors | FR-RULE-002, FR-INSP-005, X-10 | Real-env test T-ENV-NUMPY |
| Never break the environment being fixed | C-01, C-04, FR-FIX-005..011, NFR-REL-002 | Fault suite T-FIX-01..40 |
| Work in CI | FR-CLI-003/004, FR-REP-002/004 | Contract tests T-CLI-* |
| Editors beyond VS Code | FR-VSC-019, RSK-08 | Release checklist |
| Safe under untrusted folders | FR-VSC-010, NFR-SEC-001/002 | T-SEC-TRUST |
| Predictable releases | REL-001..003 | T-REL-* |

## Appendix D. Open Issues

| ID | Issue | Owner | Due |
|---|---|---|---|
| OI-01 | Confirm the name "EnvLens" is available (PyPI, Marketplace, Open VSX, trademark) | Product owner | Before R1-M1 |
| OI-02 | Decide whether host Python 3.8 support continues past R1 | Tech lead (core) | R1-M5 |
| OI-03 | Confirm the stable API surface for reading the selected Jupyter kernel | Tech lead (extension) | R1-M3 |
| OI-04 | Choose the signature mechanism for R2 rule updates (Ed25519 vendored vs Sigstore) | Security reviewer | R2 planning |
| OI-05 | Define the validation corpus licence and refresh cadence | QA lead | R1-M2 |

*End of document.*
