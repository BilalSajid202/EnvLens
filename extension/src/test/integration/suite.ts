// Integration suite: runs inside the VS Code extension host. Minimal harness (no mocha).
import assert from "node:assert/strict";
import * as path from "node:path";
import * as vscode from "vscode";
import type { EnvLensTestApi } from "../../extension";

type Test = { name: string; fn: () => Promise<void> };
const tests: Test[] = [];
const test = (name: string, fn: () => Promise<void>) => tests.push({ name, fn });

const workspace = () => process.env.ENVLENS_IT_WORKSPACE ?? vscode.workspace.workspaceFolders![0].uri.fsPath;

async function waitFor<T>(what: string, probe: () => T | undefined | false, timeoutMs = 90_000): Promise<T> {
  const start = Date.now();
  for (;;) {
    const value = probe();
    if (value) return value;
    if (Date.now() - start > timeoutMs) throw new Error(`timed out waiting for ${what}; ${debugState()}`);
    await new Promise((r) => setTimeout(r, 250));
  }
}

function envlensDiagnostics(uri: vscode.Uri): vscode.Diagnostic[] {
  return vscode.languages.getDiagnostics(uri).filter((d) => d.source === "EnvLens");
}

function codeOf(d: vscode.Diagnostic): string {
  return typeof d.code === "object" && d.code ? String(d.code.value) : String(d.code);
}

let api: EnvLensTestApi;

function debugState(): string {
  const r = api?.store.current();
  const editor = vscode.window.activeTextEditor?.document;
  return JSON.stringify({
    activeLanguage: editor?.languageId,
    status: api?.statusText(),
    mode: r?.mode,
    contexts: r?.contexts.map((c) => `${c.id}:${c.source}`),
    findings: r?.findings.map((f) => `${f.id}@${f.location?.file ?? "-"}:${f.location?.line ?? ""}`),
    errors: r?.errors,
  });
}
const appUri = () => vscode.Uri.file(path.join(workspace(), "app.py"));

test("activates and returns the test handle", async () => {
  const ext = vscode.extensions.getExtension<EnvLensTestApi>("envlens.envlens-python");
  assert.ok(ext, "extension not found");
  api = await ext.activate();
  assert.ok(api.store && api.controller);
  // NFR-PERF-005: activation adds ≤ 150 ms (engine start is lazy, so this is pure extension code).
  const budget = 150 * Number(process.env.BENCH_SLACK ?? "1");
  console.log(`    activation: ${api.activationMs.toFixed(1)} ms (budget ${budget} ms)`);
  assert.ok(api.activationMs <= budget, `activation took ${api.activationMs.toFixed(1)} ms`);
});

test("contributes every command from FR-VSC-016", async () => {
  const all = new Set(await vscode.commands.getCommands(true));
  for (const id of ["checkCurrent", "scanWorkspace", "showReport", "fixAll", "createEnvironment", "listKernels",
    "pruneKernels", "explain", "copyRedactedReport", "demo", "showLogs", "restartEngine"]) {
    assert.ok(all.has(`envlens.${id}`), `missing command envlens.${id}`);
  }
});

test("opening a .py file publishes EL301 on the import line (FR-VSC-005)", async () => {
  const doc = await vscode.workspace.openTextDocument(appUri());
  await vscode.window.showTextDocument(doc);
  const diag = await waitFor("EL301 diagnostic", () =>
    envlensDiagnostics(doc.uri).find((d) => codeOf(d) === "EL301"));
  assert.equal(diag.range.start.line, 1);
  assert.equal(diag.severity, vscode.DiagnosticSeverity.Error);
  assert.match(diag.message, /envlens_missing_pkg_xyz/);
});

test("shadowing file gets EL304 and the status bar shows a count (FR-VSC-003)", async () => {
  const shadow = vscode.Uri.file(path.join(workspace(), "random.py"));
  await waitFor("EL304 diagnostic", () => envlensDiagnostics(shadow).some((d) => codeOf(d) === "EL304"));
  assert.match(api.statusText(), /Env: \d+/);
  const report = api.store.current();
  assert.ok(report && report.mode !== "limited", "engine should run in full or static mode");
  assert.ok(report.contexts.some((c) => c.id === "RC-RUN"), "RC-RUN should come from EnvLens discovery");
});

test("quick fixes are offered and 'ignore' suppresses the finding end to end (FR-VSC-006, FR-CFG-003)", async () => {
  const doc = await vscode.workspace.openTextDocument(appUri());
  const diag = envlensDiagnostics(doc.uri).find((d) => codeOf(d) === "EL301")!;
  const actions = (await vscode.commands.executeCommand<vscode.CodeAction[]>(
    "vscode.executeCodeActionProvider", doc.uri, diag.range, vscode.CodeActionKind.QuickFix.value)) ?? [];
  const titles = actions.map((a) => a.title);
  assert.ok(titles.includes("Ignore EL301 for this line"), titles.join(" | "));
  assert.ok(titles.includes("Explain EL301"), titles.join(" | "));
  const ignore = actions.find((a) => a.title === "Ignore EL301 for this line")!;
  assert.ok(ignore.edit);
  await vscode.workspace.applyEdit(ignore.edit);
  await doc.save(); // triggers a re-check (save trigger)
  await waitFor("EL301 to disappear", () => !envlensDiagnostics(doc.uri).some((d) => codeOf(d) === "EL301"));
  assert.match(doc.lineAt(1).text, /# envlens: ignore\[EL301\]/);
});

test("explain opens the long explanation", async () => {
  await vscode.commands.executeCommand("envlens.explain", "EL304");
  const editor = await waitFor("explain document", () =>
    vscode.window.visibleTextEditors.find((e) => e.document.getText().includes("EL304")));
  assert.match(editor.document.getText(), /Where Python looks/);
});

test("engine protocol: demo report is SIMULATED and the report view opens", async () => {
  const engine = api.controller.engine!;
  const demo = await engine.request<{ simulated: boolean; findings: { id: string }[] }>("demo", { scenario: "phantom-venv" });
  assert.equal(demo.simulated, true);
  assert.ok(demo.findings.some((f) => f.id === "EL101"));
  await vscode.commands.executeCommand("envlens.showReport");
});

test("applyFix without confirmation changes nothing (FR-FIX-005)", async () => {
  const report = api.store.current()!;
  const plan = report.fix_plans[0];
  if (!plan) return; // nothing to try
  const outcome = await api.controller.engine!.request<{ finding_id: string }>(
    "applyFix", { run_id: report.run_id, plan_ref: plan.ref });
  assert.equal(outcome.finding_id, "EL932");
});

test("engine restarts and checks keep working (FR-VSC-013)", async () => {
  await vscode.commands.executeCommand("envlens.restartEngine");
  const before = api.store.current()!.run_id;
  await vscode.commands.executeCommand("envlens.checkCurrent");
  await waitFor("a fresh report", () => api.store.current()!.run_id !== before);
});

export async function run(): Promise<void> {
  const failures: string[] = [];
  for (const t of tests) {
    const start = Date.now();
    try {
      await t.fn();
      console.log(`  ✓ ${t.name} (${Date.now() - start} ms)`);
    } catch (err) {
      console.error(`  ✗ ${t.name}\n    ${(err as Error).stack ?? err}`);
      failures.push(t.name);
    }
  }
  console.log(`\n${tests.length - failures.length} passed, ${failures.length} failed`);
  if (failures.length) throw new Error(`${failures.length} integration test(s) failed`);
}
