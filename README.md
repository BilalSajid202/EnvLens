# EnvLens

**Python environment diagnostics for notebooks, scripts and editors.**

EnvLens finds the environment problems that break Python code *before* it runs, explains them in
plain language and fixes them safely:

- your notebook kernel is not your project's `.venv` (the "phantom venv"),
- `pip install` went into a different Python than the one that runs your file,
- `import sklearn` will fail because scikit-learn isn't installed *where it matters*,
- NumPy 2 is installed under a pandas that was built for NumPy 1,
- a `random.py` in your project hides the real `random` module,
- your OS Python is externally managed (PEP 668), your venv's base Python was uninstalled, and
  [40+ other checks](docs/findings.md).

EnvLens ships as:

| Channel | What |
|---|---|
| `envlens` CLI | Python ≥ 3.8, **zero runtime dependencies**; text, JSON, SARIF, Markdown and JUnit output for CI |
| VS Code extension | Status bar, Problems-panel diagnostics, quick fixes, report view; works in Cursor, Windsurf and VSCodium via Open VSX |
| GitHub Action and pre-commit hook | `envlens scan` as a CI gate |

## Quick start

**VS Code extension**: install [EnvLens](https://marketplace.visualstudio.com/items?itemName=envlens.envlens-python)
from the Marketplace, or run `code --install-extension envlens.envlens-python`. Cursor, Windsurf and
VSCodium users can install it from [Open VSX](https://open-vsx.org/extension/envlens/envlens-python).

**CLI**:

```bash
pip install envlens          # or: uv tool install envlens / pipx install envlens
envlens check                # check the current folder's run contexts
envlens scan                 # whole project: every .py/.ipynb, manifests, lock files
envlens demo phantom-venv    # see a simulated report; changes nothing
envlens explain EL101        # beginner-level explanation of a finding
envlens fix --dry-run        # show the exact, reversible fix plan
```

Example output:

```text
EnvLens 1.0.0  ·  project: my-analysis  ·  mode: full

[ERROR] EL101  Your notebook is using a different Python than your project.
  Notebook kernel : C:\Users\<user>\AppData\Local\Programs\Python\Python312\python.exe
  Project env     : .venv (Python 3.12.7)
  Why   : You installed packages into the project environment, but the notebook kernel runs
          another Python, so it cannot see them.
  Sign  : ModuleNotFoundError: No module named 'pandas'
  Fix   : Switch the kernel to .venv
  Alt   : Install ipykernel into .venv
          & 'C:\work\my-analysis\.venv\Scripts\python.exe' -m pip install ipykernel

1 error, 0 warnings, 0 info  ·  exit code 1
```

## Safety promises

- **Looks before it touches.** The engine never imports or runs your code or third-party
  packages. It inspects interpreters with a tiny standard-library-only probe, run with `-I`, a
  timeout, a scrubbed environment and a neutral working directory. Deep import tests are opt-in
  (`--deep`).
- **Never changes anything without a yes.** Every fix shows its full plan first and the default
  answer is *No*. Before any change, EnvLens takes a snapshot, locks the environment and prints
  the exact undo command.
- **Exact interpreter, correct quoting.** Fix commands always target the interpreter by
  absolute path (`"<python>" -m pip …`, `uv pip install --python …`, `conda install -p …`).
  A bare `pip install` is never emitted. Commands are quoted correctly for PowerShell, cmd,
  bash/zsh and fish.
- **Never `sudo`, never `--break-system-packages`.** For system or externally managed Pythons,
  EnvLens offers to create a project venv instead.
- **Offline by default.** All rules ship in the package.

## CLI reference

| Command | Purpose |
|---|---|
| `envlens check [PATH]` | Check run contexts for a folder, file or notebook |
| `envlens scan [PATH]` | Full project scan (for CI) |
| `envlens kernels [--prune]` | List Jupyter kernelspecs; remove stale ones after confirmation |
| `envlens envs` | List discovered interpreters and environments |
| `envlens explain EL101` | Long explanation of a finding |
| `envlens fix [--id EL301] [--dry-run]` | Plan and (after confirmation) apply fixes (`check --fix` is an alias) |
| `envlens init` | Create a project environment |
| `envlens demo [SCENARIO]` | Simulated report |
| `envlens rules list \| show ID \| validate FILE` | Inspect and validate rule packs |
| `envlens serve --stdio` | JSON-RPC server for editors |
| `envlens report --redact` | Shareable, redacted support bundle |
| `envlens version` | Engine, rule pack and schema versions |

Global flags: `--python PATH` (repeatable), `--format text|json|sarif|markdown|junit`,
`--output FILE`, `--select/--ignore IDS`, `--fail-on error|warning|info|never`, `--deep`,
`--static`, `--timeout S`, `--config FILE`, `--no-color`, `--quiet`, `--verbose`, `--debug`,
`--yes --non-interactive`.

Exit codes are stable: `0` ok · `1` findings at or above `--fail-on` · `2` usage/config error ·
`3` target not inspectable · `4` fix aborted (nothing changed) · `5` fix failed part-way (undo
printed) · `6` internal error · `130` interrupted.

## Configuration

`pyproject.toml`:

```toml
[tool.envlens]
fail_on = "warning"
ignore = ["EL306"]
severity_overrides = { EL302 = "info" }
exclude = ["notebooks/archive/**"]
import_map = { mycorp_utils = "mycorp-utils" }
rules = ["./envlens-rules.json"]
```

Precedence: defaults → user config (`~/.config/envlens/config.toml`,
`%APPDATA%\envlens\config.toml`) → `pyproject.toml [tool.envlens]` → `envlens.toml` →
editor settings → CLI flags. Inline suppression: `import x  # envlens: ignore[EL301]`,
`# envlens: ignore-file[EL302]` in the first 10 lines, or the `envlens-ignore` notebook cell tag.
See [docs/configuration.md](docs/configuration.md).

## CI

```yaml
# .github/workflows/envlens.yml
- uses: envlens/envlens@v1
  with:
    fail-on: error
```

The action uploads SARIF to GitHub code scanning. For pre-commit, see
[.pre-commit-hooks.yaml](.pre-commit-hooks.yaml).

## Repository layout

```text
src/envlens/          Python core, CLI and JSON-RPC server (stdlib only)
  inspect/            probe (Python 2.7-compatible syntax), static mode, cache, deep mode
  discovery/          venv/conda/uv/Poetry/PDM/Pipenv/pixi/pyenv/Windows discovery, run contexts, kernelspecs
  analysis/           ast import analysis, notebooks, first-party resolution, stdlib tables
  manifests/          pyproject/requirements/Pipfile/environment.yml/setup.cfg/PEP 723/locks; vendored TOML
  versioning/         PEP 440 versions and specifiers, PEP 508 requirements and markers
  rules/              rule-pack engine and built-in checks
  fix/                planner, shell quoting, executor, snapshots and locks
  report/             text, JSON, SARIF, Markdown, JUnit, redaction
  data/               finding catalogue, rule pack, stdlib list
extension/            VS Code extension (TypeScript, esbuild, no native modules)
tests/                unittest suite (fixtures are built on the fly)
docs/                 architecture, findings, configuration, rule authoring, protocol
```

## Development

```bash
python -m unittest discover -s tests -t .        # Python tests (no dependencies needed)
python scripts/real_env_checks.py                # real venvs with injected faults
python scripts/bench.py                          # performance budgets (SRS §6.1)
python scripts/corpus.py synthetic               # false-positive rate (NFR-REL-003)
sh scripts/remote_matrix.sh                      # same suite in Debian + Alpine containers
cd extension && npm ci && npm run typecheck && npm run test:unit && npm run build
npm run test:integration                         # real VS Code (set VSCODE_EXECUTABLE to use a local install)
```

Requirements traceability: [EnvLens_SRS.md](EnvLens_SRS.md) and
[docs/architecture.md](docs/architecture.md#traceability).

## License

MIT. See [LICENSE](LICENSE).
