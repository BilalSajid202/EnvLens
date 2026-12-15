import assert from "node:assert/strict";
import { test } from "node:test";
import { checkEvent, fixEvent } from "../telemetryPayload";
import type { Report } from "../types";

const versions = { extension: "1.0.0", vscode: "1.150.0", platform: "win32" };

const secretsReport = {
  engine_version: "1.0.0", rulepack_version: "2026.12.1", mode: "full", run_id: "r",
  root: "C:\\Users\\alice\\secret-project", project_name: "secret-project",
  interpreters: [{ ref: "py1", path: "C:\\Users\\alice\\secret-project\\.venv\\Scripts\\python.exe", name: ".venv" }],
  contexts: [], fix_plans: [], errors: [], timings: {}, analysis: {}, summary: { error: 1, warning: 1, info: 0 },
  findings: [
    { id: "EL301", severity: "error", suppressed: false, title: "'acme_internal' can't be found",
      evidence: ["C:\\Users\\alice\\x.py"], data: { module: "acme_internal", distribution: "acme-internal" },
      location: { file: "C:\\Users\\alice\\secret-project\\app.py", line: 3 } },
    { id: "EL302", severity: "warning", suppressed: false, title: "private-pkg", evidence: [], data: {}, location: null },
    { id: "EL301", severity: "error", suppressed: true, title: "x", evidence: [], data: {}, location: null },
    { id: "<script>", severity: "info", suppressed: false, title: "x", evidence: [], data: {}, location: null },
  ],
} as unknown as Report;

const ALLOWED_CHECK = ["extension_version", "vscode_version", "platform", "engine_version", "rulepack_version", "mode",
  "finding_ids", "errors", "warnings", "infos", "interpreters", "duration_ms"].sort();

test("check event contains only allow-listed fields", () => {
  const event = checkEvent(secretsReport, 1234.56, versions);
  assert.deepEqual(Object.keys(event).sort(), ALLOWED_CHECK);
  assert.equal(event.finding_ids, "EL301,EL302");
  assert.equal(event.errors, 1);
  assert.equal(event.duration_ms, 1235);
});

test("no paths, user names, project, module or package names can leak", () => {
  const text = JSON.stringify([checkEvent(secretsReport, 1, versions),
    fixEvent(["EL301", "C:\\Users\\alice"], { status: "failed", finding_id: "EL936" }, 5, versions)]);
  for (const secret of ["alice", "secret-project", "acme", "private-pkg", "python.exe", "\\\\", "<script>", ".venv"]) {
    assert.ok(!text.includes(secret), `leaked ${secret}: ${text}`);
  }
});

test("untrusted values are normalised", () => {
  const event = fixEvent(["EL301"], { status: "weird" as never, finding_id: "rm -rf" }, -5, {
    extension: "1.0.0; DROP", vscode: "1.150.0", platform: "plan9" });
  assert.equal(event.status, "other");
  assert.equal(event.failure_id, "");
  assert.equal(event.duration_ms, 0);
  assert.equal(event.extension_version, "unknown");
  assert.equal(event.platform, "other");
});
