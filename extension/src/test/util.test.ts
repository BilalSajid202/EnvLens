import assert from "node:assert/strict";
import { test } from "node:test";
import { Throttle, escapeHtml, isInstallCommand, redact, renderForShell, shellKind } from "../util";
import { renderReportHtml } from "../ui/reportHtml";
import type { Report } from "../types";

test("escapeHtml neutralises markup", () => {
  assert.equal(escapeHtml(`<script>alert("x")</script>&'`), "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;&amp;&#39;");
});

test("redact removes home, user and URL credentials", () => {
  const out = redact("C:\\Users\\alice\\proj https://bob:s3cret@pypi.corp/simple alice", "C:\\Users\\alice", "alice");
  assert.equal(out, "~\\proj https://<redacted>@pypi.corp/simple <user>");
});

test("shellKind maps common shells", () => {
  assert.equal(shellKind("C:\\Program Files\\PowerShell\\7\\pwsh.exe"), "pwsh");
  assert.equal(shellKind("C:\\Windows\\System32\\cmd.exe"), "cmd");
  assert.equal(shellKind("/usr/bin/fish"), "fish");
  assert.equal(shellKind("/bin/zsh"), "posix");
  assert.equal(shellKind(undefined, "linux"), "posix");
});

test("install command detection", () => {
  assert.ok(isInstallCommand("python -m pip install pandas"));
  assert.ok(isInstallCommand("uv add requests"));
  assert.ok(!isInstallCommand("git status"));
});

test("throttle allows one notification per window", () => {
  const t = new Throttle(1000);
  assert.ok(t.allow("w", 0));
  assert.ok(!t.allow("w", 500));
  assert.ok(t.allow("w", 1500));
});

test("renderForShell quotes dangerous characters", () => {
  const argv = ["C:\\it's me\\py.exe", "-m", "pip", "install", "numpy<2"];
  assert.equal(renderForShell(argv, "pwsh"), "& 'C:\\it''s me\\py.exe' -m pip install 'numpy<2'");
  assert.equal(renderForShell(["/a b/python", "x$y"], "posix"), "'/a b/python' 'x$y'");
  assert.equal(renderForShell(["C:\\100%\\py.exe"], "cmd"), '"C:\\100"^%"\\py.exe"');
});

test("report HTML escapes engine strings and uses a nonce CSP", () => {
  const report = {
    schema: "envlens.report/1", engine_version: "1", rulepack_version: "x", run_id: "r1", mode: "full", simulated: false,
    root: "/p", project_name: "<img src=x onerror=alert(1)>", summary: { error: 1, warning: 0, info: 0 }, contexts: [],
    interpreters: [], fix_plans: [], errors: [], timings: {}, analysis: {},
    findings: [{
      id: "EL301", rule_id: "EL301", severity: "error", confidence: "certain", title: "<script>evil()</script>",
      explain: "", sign: "", evidence: [], location: null, contexts: [], interpreter_ref: null, fix_plan_ref: null,
      alternative_plan_refs: [], suppressed: false, source: "builtin", data: {},
    }],
  } as unknown as Report;
  const html = renderReportHtml(report, { cspSource: "vscode-resource:", nonce: "abc", styleUri: "s.css", scriptUri: "r.js", shell: "posix", trusted: true });
  assert.ok(!html.includes("<script>evil"));
  assert.ok(!html.includes("<img src=x"));
  assert.ok(html.includes("default-src 'none'"));
  assert.ok(html.includes("script-src 'nonce-abc'"));
  assert.ok(!/onclick=/i.test(html));
});
