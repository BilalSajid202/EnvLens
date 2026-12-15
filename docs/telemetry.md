# Telemetry (opt-in)

EnvLens sends **no data** by default (NFR-PRIV-001). The VS Code extension can send anonymous usage
events only when **all three** of these are true:

1. VS Code telemetry is on (`telemetry.telemetryLevel` is not `off`),
2. `envlens.telemetry.enabled` is `true` (default `false`),
3. `envlens.telemetry.endpoint` is an `https://` URL (default empty, so there is nowhere to send).

The CLI and engine never send telemetry. Error telemetry is never sent, because error text can
contain paths.

## Fields (NFR-PRIV-002)

Payloads are built by `extension/src/telemetryPayload.ts` from an allow-list. Anything not listed
here is never sent. Unit tests (`extension/src/test/telemetry.test.ts`) check that paths, user
names, project names and package names cannot leak.

Every event is posted as `{"schema": "envlens.telemetry/1", "event": "<name>", "data": {…}}`.

### Common fields

| Field | Example | Meaning |
|---|---|---|
| `extension_version` | `1.0.0` | EnvLens extension version |
| `vscode_version` | `1.150.0` | Editor version |
| `platform` | `win32` | `win32`, `darwin`, `linux` or `other` |

### `check` (after each completed check)

| Field | Example | Meaning |
|---|---|---|
| `engine_version` | `1.0.0` | Engine version |
| `rulepack_version` | `2026.12.1` | Rule pack version |
| `mode` | `full` | `full`, `static` or `limited` |
| `finding_ids` | `EL101,EL301` | Distinct finding IDs (pattern `EL` + 3 digits only) |
| `errors`, `warnings`, `infos` | `2` | Counts of visible findings |
| `interpreters` | `3` | Number of interpreters inspected |
| `duration_ms` | `840` | Check duration |

### `fix` (after a fix run from the editor)

| Field | Example | Meaning |
|---|---|---|
| `finding_ids` | `EL301` | Findings the fix addressed |
| `status` | `ok` | `ok`, `failed`, `aborted`, `cancelled`, `nothing-to-do` or `other` |
| `failure_id` | `EL936` | Failure class for failed fixes, else empty |
| `duration_ms` | `5200` | Fix duration |

Never sent: file or folder paths, file names, project names, user or machine names, interpreter
paths or names, package or module names, URLs, finding titles or evidence, code, and VS Code's
built-in machine and session identifiers (`ignoreBuiltInCommonProperties`).
