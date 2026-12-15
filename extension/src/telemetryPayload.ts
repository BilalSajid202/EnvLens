// Telemetry payloads (FR-VSC-021, NFR-PRIV-002). Pure, so the allow-list is unit-tested.
// Only finding IDs, counts, durations and versions are ever included — never paths, file or
// package names, interpreter names, URLs or code. Field-by-field documentation: docs/telemetry.md.
import type { FixOutcome, Report } from "./types";

const FINDING_ID = /^EL\d{3}$/;
const VERSION = /^[0-9A-Za-z.+-]{1,32}$/;

export interface Versions {
  extension: string;
  vscode: string;
  platform: string; // process.platform, e.g. "win32"
}

export type TelemetryEvent = Record<string, string | number | boolean>;

function ids(values: Iterable<string>): string {
  return [...new Set([...values].filter((v) => FINDING_ID.test(v)))].sort().join(",");
}

function version(value: unknown): string {
  const text = String(value ?? "");
  return VERSION.test(text) ? text : "unknown";
}

function count(n: unknown): number {
  const v = Number(n);
  return Number.isFinite(v) && v >= 0 ? Math.min(Math.round(v), 1_000_000) : 0;
}

function base(versions: Versions): TelemetryEvent {
  return {
    extension_version: version(versions.extension),
    vscode_version: version(versions.vscode),
    platform: ["win32", "darwin", "linux"].includes(versions.platform) ? versions.platform : "other",
  };
}

export function checkEvent(report: Report, durationMs: number, versions: Versions): TelemetryEvent {
  const visible = report.findings.filter((f) => !f.suppressed);
  return {
    ...base(versions),
    engine_version: version(report.engine_version),
    rulepack_version: version(report.rulepack_version),
    mode: ["full", "static", "limited"].includes(report.mode) ? report.mode : "other",
    finding_ids: ids(visible.map((f) => f.id)),
    errors: count(visible.filter((f) => f.severity === "error").length),
    warnings: count(visible.filter((f) => f.severity === "warning").length),
    infos: count(visible.filter((f) => f.severity === "info").length),
    interpreters: count(report.interpreters.length),
    duration_ms: count(durationMs),
  };
}

export function fixEvent(findingIds: string[], outcome: Pick<FixOutcome, "status" | "finding_id">, durationMs: number,
  versions: Versions): TelemetryEvent {
  return {
    ...base(versions),
    finding_ids: ids(findingIds),
    status: ["ok", "failed", "aborted", "cancelled", "nothing-to-do"].includes(outcome.status) ? outcome.status : "other",
    failure_id: outcome.finding_id && FINDING_ID.test(outcome.finding_id) ? outcome.finding_id : "",
    duration_ms: count(durationMs),
  };
}
