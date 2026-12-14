# EnvLens — Python & Jupyter Environment Doctor

EnvLens tells you, before you run anything, when your code will run in the wrong Python — and how to
fix it safely.

- **Status bar**: `Env OK`, `Env: N`, or `Checking…`, with the interpreter in use in the tooltip.
- **Problems panel and squiggles** on imports that will fail in the interpreter that runs the file or
  notebook cell (EL301), shadowing files (EL304), undeclared dependencies (EL302) and more.
- **Quick fixes**: install the missing package *into the right environment*, select the project
  interpreter, switch the kernel to `.venv`, install `ipykernel`, add a dependency, ignore a line.
- **Report view**: a "who runs what" map (notebook kernel, Run, Debug, Test, Terminal) and every finding
  with why, how you'd notice, and copy-ready fix commands for your shell.
- **Safe fixes**: plans run only after you confirm. EnvLens snapshots the environment first and shows the
  undo command if anything fails.

## Requirements

- VS Code 1.90+ (or Cursor, Windsurf, VSCodium via Open VSX).
- Any Python 3.8+ to run the bundled engine. Without one, EnvLens still runs file-only checks and
  shows how to install Python.
- Recommended: the Python and Jupyter extensions, for exact interpreter and kernel detection.

## Workspace Trust

In Restricted Mode, EnvLens only reads files: it starts no Python process and offers no fixes. Trust
the folder to enable full checks.

## Remote development

The extension runs where your code runs (WSL, SSH, Dev Containers, Codespaces), so it inspects the
remote environment and never translates paths between machines.

## Settings

| Setting | Default | |
|---|---|---|
| `envlens.enable` | `true` | Turn checks on or off per folder |
| `envlens.checkOn` | all | `open`, `save`, `kernelChange`, `interpreterChange`, `manifestChange`, `terminalInstall` |
| `envlens.importDiagnostics` | `openFiles` | `off`, `openFiles` or `workspace` |
| `envlens.severityOverrides` | `{}` | e.g. `{ "EL302": "info" }` |
| `envlens.ignore` | `[]` | Finding IDs to hide |
| `envlens.deepChecks` | `false` | Test-import compiled packages in an isolated process |
| `envlens.engine.pythonPath` | `""` | Python used to run the engine |
| `envlens.engine.timeoutSeconds` | `10` | Interpreter inspection timeout |
| `envlens.fix.confirm` | `always` | Or `perSession` |
| `envlens.fix.preferManager` | `auto` | `pip`, `uv`, `conda`, `poetry`, `pdm` |
| `envlens.notifications` | `smart` | At most one notification per 10 minutes per workspace |
| `envlens.log.level` | `warn` | Output channel level |
| `envlens.log.showPaths` | `false` | Paths are redacted in logs by default |

## Privacy

EnvLens sends no data. Telemetry is not implemented in this release.
