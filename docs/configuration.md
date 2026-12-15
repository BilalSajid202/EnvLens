# Configuration

## Sources and precedence (FR-CFG-001)

Lowest to highest:

1. Built-in defaults
2. User config: `~/.config/envlens/config.toml` (Linux/macOS, `XDG_CONFIG_HOME` honoured),
   `%APPDATA%\envlens\config.toml` (Windows), or the path in `ENVLENS_CONFIG`
3. `pyproject.toml` → `[tool.envlens]`
4. `envlens.toml` in the project root (top-level keys)
5. VS Code settings (extension only)
6. CLI flags (`--config FILE` is applied after `envlens.toml`)

Unknown keys and invalid values produce **EL394** warnings and are ignored. A file that cannot be
parsed makes the CLI exit with code `2`; the extension falls back to defaults.

## Keys (FR-CFG-002)

| Key | Type | Default | Meaning |
|---|---|---|---|
| `select` | list of IDs/prefixes | all (except default-off) | Report only these |
| `ignore` | list of IDs/prefixes | `[]` | Never report these |
| `severity_overrides` | table `ID = "error"/"warning"/"info"` | `{}` | Change severities |
| `fail_on` | `error`/`warning`/`info`/`never` | `error` | Severity that makes the CLI exit 1 |
| `exclude` | list of globs | `[]` | Paths skipped by `scan` |
| `extra_paths` | list of paths | `[]` | Extra first-party import roots |
| `import_map` | table `import = "distribution"` | `{}` | Extend the import → distribution map |
| `rules` | list of paths | `[]` | Local rule files (override bundled rules by ID) |
| `deep` | bool | `false` | Deep import tests |
| `deep_packages` | list | numpy, pandas, scipy, torch, tensorflow, cv2, matplotlib | Modules for deep mode |
| `timeout` | seconds | `10` | Per-probe timeout |
| `project_env` | path | auto | Force the project environment |
| `manager` | `auto`/`pip`/`uv`/`conda`/`poetry`/`pdm`/`pixi` | `auto` | Force the fix manager |
| `max_files` | int | `5000` | Scan limit (EL391 when reached) |
| `rule_updates` | bool | `false` | Use a rule pack downloaded with `envlens rules update` (signature re-verified on every run; see architecture.md) |

Default-off findings: **EL306** (declared but never imported) and **EL396** (dynamic import). Enable
them with `select`.

## Inline suppression (FR-CFG-003)

```python
import optional_thing  # envlens: ignore[EL301]
import a, b            # envlens: ignore            (all IDs on this line)
```

```python
# envlens: ignore-file[EL302]      (must be within the first 10 lines)
```

Notebook cells tagged `envlens-ignore` are skipped. Suppressed findings appear only with `--verbose`,
marked "suppressed".

## Environment variables

| Variable | Effect |
|---|---|
| `NO_COLOR` | Disable colour |
| `ENVLENS_CONFIG` | User config path |
| `ENVLENS_CACHE_DIR`, `ENVLENS_STATE_DIR` | Override cache and state (snapshots, locks) directories |
