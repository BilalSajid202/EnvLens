# EnvLens architecture

This document maps the SRS (ENVLENS-SRS-001) onto the code. Read it with
[EnvLens_SRS.md](../EnvLens_SRS.md).

## Components (§3.1)

| SRS component | Code |
|---|---|
| Discovery | `envlens/discovery/` — `workspace.py` (venvs, uv, Poetry, PDM, Pipenv, Hatch, pixi, conda by `environment.yml`), `system.py` (PATH, conda roots, pyenv, PEP 514 registry, long paths), `kernels.py` (Jupyter data paths and kernelspecs), `contexts.py` (RC-TERM, RC-DBG from `launch.json`, RC-SHEBANG, RC-NB from metadata, `.vscode/settings.json`) |
| Probe | `envlens/inspect/probe_script.py` (Python 2.7-compatible syntax, stdlib only) run by `envlens/inspect/probe.py` |
| Static inspector | `envlens/inspect/static.py` |
| Source analyzer | `envlens/analysis/` — `imports.py` (ast, guard contexts, suppressions), `notebooks.py`, `project.py` (walk, `.gitignore`, first-party), `stdlib.py` |
| Manifest reader | `envlens/manifests/` — `readers.py`, vendored `toml.py` (C-05) |
| Rule engine | `envlens/rules/` — `rulepack.py` (schema, local overrides), `checks_env.py`, `checks_contexts.py`, `checks_imports.py` |
| Fix planner | `envlens/fix/planner.py`, `envlens/fix/shells.py` |
| Fix executor | `envlens/fix/executor.py`, `envlens/fix/safety.py` (snapshot, lock, process detection, failure classes); extension: `extension/src/terminal.ts` |
| Reporters | `envlens/report/` — `text.py`, `formats.py` (JSON, SARIF, Markdown, JUnit), `redact.py` |
| Protocol server | `envlens/server.py` |
| Extension host | `extension/src/` |

`envlens/engine.py` orchestrates one check (§3.4). `envlens/models.py` defines the `report.v1`
contract (§7.1). `envlens/data/` holds the finding catalogue, rule pack and stdlib table.

## Check data flow

```text
trigger ─► Engine.resolve_contexts()   discovery + editor hints → RC-* hints, deduped by real path
        ─► Engine.collect_sources()    .py / .ipynb → ImportRef[] (+ PEP 723 manifests, shebangs)
        ─► Engine.inspect()            cache → probe (-I -X utf8, timeout) → static mode on failure
        ─► rules.evaluate()            each check isolated; failures become EL999 data
        ─► Engine._apply_config()      select/ignore, severity overrides, inline suppressions
        ─► fix.attach_plans()          intents → FixPlan (manager-aware, shell-rendered, undo/verify)
        ─► Report.sort()               deterministic order (FR-RULE-003)
```

Checks never build commands. They attach structured *fix intents* to `finding.data["fix"]`
(`install`, `reinstall`, `ensurepip`, `create_venv`, `recreate`, `select_interpreter`,
`select_kernel`, `activate`, `remove_kernelspec`, `sync`, `add_dependency`). The planner validates
every package against PEP 508 and turns intents into commands. Rule packs can therefore never inject
a command (§9, Tampering).

## Process and trust model (§3.2)

- The engine (host interpreter) and the target interpreter are separate processes. Only
  `probe_script.py` runs inside the target, with `-I -X utf8 -c`, stdin carrying the parent's
  `PYTHON*`/activation variables as data, a scrubbed environment and a private temp cwd.
- Interpreters that predate `-I` (Python 2.7) are retried with `-E -s`.
- Timeouts kill the whole process tree (`taskkill /T` on Windows, process groups on POSIX).
- Deep mode (`--deep`) is the only path that imports third-party code, one module per subprocess.

## Extension

```text
extension.ts      commands, triggers, providers, fix flow
controller.ts     debounce (750 ms), cancellation, sequence numbers, notifications, fallbacks
engine/client.ts  `python -I envlens_launcher.py serve --stdio`, restart backoff, one-shot fallback
engine/jsonrpc.ts framing, Backoff, Sequencer (pure, unit-tested)
python.ts         Python/Jupyter extension APIs (feature-detected)
staticChecks.ts   TypeScript-only checks (no Python / Restricted Mode)
ui/*              status bar, diagnostics, code actions + hover, report webview (CSP, escaping)
terminal.ts       "EnvLens" terminal, shell integration exit codes, install detection
```

The build (`esbuild.mjs`) bundles the TypeScript and copies `src/envlens` into `dist/engine`, so one
VSIX works on every platform (C-06).

## Decisions and deviations from the SRS text

| Topic | Decision |
|---|---|
| EL903 used twice in the SRS (probe crash, X-05; second fix in the same env, X-29/FR-FIX-007) | EL903 = interpreter crashed. Lock conflicts use **EL939**. |
| EL904 | Running process holds the interpreter (FR-FIX-008, X-11), as in the SRS. |
| EL260 | New: deep-mode import failure not explained by a rule. |
| EL396 | New: dynamic import (info, off by default). |
| `pip` health (EL052) | Detected from files (missing `pip/_internal`), because running `-m pip` would execute third-party code (C-04). |
| "System" interpreters (FR-FIX-009) | Installing is refused (a venv is offered instead) when the target is externally managed or not writable. Other global installs get a normal plan with risk `medium` and a note. |
| Unknown import → distribution | No fix plan is generated (FR-PY-014: never guess). |
| Poetry `||` constraints | First alternative only; reported with lower confidence. |
| PowerShell quoting | Arguments use single quotes (`''` and smart quotes doubled) instead of double quotes, so `$` and backticks are never expanded. |
| Manager CLIs (`poetry env info -p`) | Not called. Poetry envs are found from its cache directory (calls are optional per FR-DISC-002). |

## Traceability

| Requirement group | Implementation | Tests |
|---|---|---|
| FR-DISC | `discovery/*`, `inspect/__init__.py` | `test_probe.py`, `test_engine.py` |
| FR-INSP | `inspect/*` | `test_probe.py` (incl. fault injection X-01/04/05/20/43) |
| FR-NB | `checks_contexts.py`, `analysis/notebooks.py`, `discovery/kernels.py` | `test_engine.py::test_phantom_venv_and_missing_ipykernel`, `test_analysis.py` |
| FR-PY | `analysis/*`, `checks_imports.py`, `discovery/contexts.py` | `test_analysis.py`, `test_engine.py` |
| FR-MAN | `manifests/*`, `checks_imports.py` | `test_manifests.py`, `test_engine.py` |
| FR-RULE | `rules/rulepack.py`, `data/rulepack.json` | `test_rules_config_redact.py`, `test_engine.py::test_determinism` |
| FR-FIX | `fix/*` | `test_fix.py`, `test_shells.py`, `test_engine.py::PlannerTests` |
| FR-CLI | `cli.py` | `test_cli_server.py::CliTests` |
| FR-CFG | `config.py`, `analysis/imports.py` | `test_rules_config_redact.py::ConfigTests`, `test_engine.py::test_suppression_and_config` |
| FR-VSC | `extension/src/*`, `extension/package.json` | `extension/src/test/*` |
| FR-REP | `report/*`, `action.yml`, `.pre-commit-hooks.yaml` | `test_cli_server.py::test_sarif_and_junit`, `RedactTests` |
| FR-EDU | `demo.py`, `explain.py` | `test_cli_server.py::test_demo_explain_rules_version` |
| §8.3 protocol | `server.py`, `extension/src/engine/*` | `test_cli_server.py::ServerTests`, `jsonrpc.test.ts` |

## Verification beyond unit tests (§10.1)

| Level | How | Where |
|---|---|---|
| Extension integration | Real VS Code via `@vscode/test-electron`: activation time, commands, diagnostics, quick fixes, suppression, explain, demo, fix guard, engine restart | `extension/src/test/integration/`, `npm run test:integration`; CI under `xvfb-run` |
| Real environments | Real venvs with injected faults: NumPy 2 ABI break (confirmed by deep mode), moved venv, missing base Python, pip missing/broken, shadowing, PEP 668, uv, and a real end-to-end fix | `scripts/real_env_checks.py`; CI on Windows, macOS, Linux |
| Remote | The same suite inside Linux containers: Debian (glibc, distro-managed Python) and Alpine (musl). The dev container (`.devcontainer/`) is the Codespaces/remote reference environment | `scripts/remote_matrix.sh`; CI `remote-containers` |
| Accessibility | axe-core (WCAG 2.1 A/AA + best practice) on every report-view state, with a negative control; text-not-colour and focus checks | `extension/src/test/a11y.test.ts` |
| Performance | §6.1 budgets on a 300-distribution environment and a 200-file project; activation time; VSIX and wheel size | `scripts/bench.py`, integration suite, CI `performance` and `extension` |
| Validation corpus | 50 generated student-style projects with exact ground truth; 200 public projects scanned weekly and triaged against `corpus/triage.json` | `scripts/corpus.py`, `.github/workflows/corpus.yml` |

Still manual: a screen-reader pass per release, WSL and SSH sessions specifically (the container
runs cover the same engine code paths, because the extension runs remotely with `extensionKind:
workspace`), and triaging new public-corpus findings into `corpus/triage.json`.

## Optional online features (R2)

- **Signed rule updates** (FR-RULE-005): `envlens rules update` downloads `rulepack.json` + `.sig`
  from one fixed HTTPS URL, verifies an Ed25519 signature (vendored pure-Python RFC 8032
  implementation, `rules/ed25519.py`) against `data/trusted_keys.json`, validates the schema and
  requires a newer version. The stored pack is re-verified on every load and used only with
  `rule_updates = true`. The trusted key list ships empty: maintainers create the release key with
  `scripts/rulepack_sign.py keygen` and add the public half.
- **Telemetry** (FR-VSC-021): extension only, off by default, needs VS Code telemetry on, the
  setting on and an HTTPS endpoint. Fields: [telemetry.md](telemetry.md).
