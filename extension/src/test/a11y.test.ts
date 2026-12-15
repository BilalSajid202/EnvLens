// Accessibility check of the report webview (NFR-USE-004, SRS §10.1 "Accessibility") with axe-core.
// Colour contrast is not checked here: jsdom has no layout engine, and every colour in report.css
// comes from VS Code theme variables, which are WCAG AA in the default and high-contrast themes.
import assert from "node:assert/strict";
import { test } from "node:test";
import * as fs from "node:fs";
import * as path from "node:path";
import { JSDOM } from "jsdom";
import type { Report } from "../types";
import { renderReportHtml } from "../ui/reportHtml";

function sampleReport(): Report {
  const finding = (id: string, severity: "error" | "warning" | "info", plan: string | null) => ({
    id, rule_id: id, severity, confidence: severity === "info" ? "possible" : "certain",
    title: `${id} title <with markup>`, explain: "Why it matters.", sign: "ModuleNotFoundError: x",
    evidence: ["Python: /p/.venv/bin/python (3.12.1)"], contexts: ["RC-RUN"], interpreter_ref: "py1",
    location: { file: "/p/app.py", line: 2, column: 0, end_line: 2, end_column: 10 },
    fix_plan_ref: plan, alternative_plan_refs: [], suppressed: false, source: "builtin", data: {},
  });
  return {
    schema: "envlens.report/1", engine_version: "1.0.0", rulepack_version: "2026.12.1", run_id: "r1", mode: "full",
    simulated: false, root: "/p", project_name: "demo", summary: { error: 1, warning: 1, info: 1 },
    contexts: [{ id: "RC-RUN", interpreter_ref: "py1", source: "editor", confidence: "certain", path: "", detail: "" }],
    interpreters: [{ ref: "py1", path: "/p/.venv/bin/python", real_path: "", version: "3.12.1", kind: "venv",
      manager: "pip", health: "ok", prefix: "/p/.venv", mode: "full", name: ".venv" }],
    findings: [finding("EL301", "error", "fix-001"), finding("EL302", "warning", null), finding("EL396", "info", null)],
    fix_plans: [{
      ref: "fix-001", target_interpreter_ref: "py1", title: "Install x into .venv", requires_restart: [], risk: "low",
      manager: "pip", finding_ids: ["EL301"], alternative: false, note: "", after: "",
      steps: [{ description: "pip install", argv: ["/p/.venv/bin/python", "-m", "pip", "install", "x"], kind: "command",
        cwd: null, shell_rendered: { posix: "/p/.venv/bin/python -m pip install x" }, undo_argv: [], undo_rendered: {},
        verify: {}, editor_action: null, builtin_action: null, builtin_args: {} }],
    }],
    errors: [], timings: {}, analysis: {},
  } as unknown as Report;
}

async function axeViolations(html: string): Promise<{ id: string; help: string; nodes: number }[]> {
  const dom = new JSDOM(html, { runScripts: "outside-only", pretendToBeVisual: true });
  const axeSource = fs.readFileSync(require.resolve("axe-core/axe.min.js"), "utf8");
  dom.window.eval(axeSource);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const axe = (dom.window as any).axe;
  const result = await axe.run(dom.window.document, {
    runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "best-practice"] },
    rules: { "color-contrast": { enabled: false } },
  });
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  // JSON round-trip: the array comes from the jsdom realm.
  return JSON.parse(JSON.stringify(result.violations.map((v: any) => ({ id: v.id, help: v.help, nodes: v.nodes.length }))));
}

const options = { cspSource: "vscode-resource:", nonce: "n0nce", styleUri: "report.css", scriptUri: "report.js", shell: "posix" as const };

test("report view has no axe violations (trusted, with findings)", async () => {
  const violations = await axeViolations(renderReportHtml(sampleReport(), { ...options, trusted: true }));
  assert.deepEqual(violations, []);
});

test("report view has no axe violations (restricted mode, empty and simulated)", async () => {
  const empty = { ...sampleReport(), findings: [], fix_plans: [], summary: { error: 0, warning: 0, info: 0 } } as Report;
  for (const html of [
    renderReportHtml(empty, { ...options, trusted: false }),
    renderReportHtml({ ...sampleReport(), simulated: true } as Report, { ...options, trusted: false }),
    renderReportHtml(undefined, { ...options, trusted: true }),
  ]) {
    assert.deepEqual(await axeViolations(html), []);
  }
});

test("severity is conveyed by text, not colour alone; controls are native buttons", () => {
  const html = renderReportHtml(sampleReport(), { ...options, trusted: true });
  const doc = new JSDOM(html).window.document;
  const labels = [...doc.querySelectorAll(".sev-label")].map((n) => n.textContent);
  assert.deepEqual(labels, ["Error", "Warning", "Info"]);
  for (const el of doc.querySelectorAll("[data-action]")) assert.equal(el.tagName, "BUTTON");
  assert.ok(doc.querySelector("main[aria-label]"));
});

test("stylesheet keeps a visible focus indicator and only theme colours", () => {
  const css = fs.readFileSync(path.join(__dirname, "..", "media", "report.css"), "utf8");
  assert.match(css, /:focus-visible\s*{[^}]*outline/);
  const literalColours = css.match(/#[0-9a-f]{3,8}\b|rgb\(/gi) ?? [];
  assert.deepEqual(literalColours, [], "use VS Code theme variables, not literal colours");
});

test("negative control: axe does flag a broken page", async () => {
  const ids = (await axeViolations('<!DOCTYPE html><html><body><img src="x.png"><button></button></body></html>')).map((v) => v.id);
  assert.ok(ids.includes("image-alt"), ids.join(","));
  assert.ok(ids.includes("button-name"), ids.join(","));
});
