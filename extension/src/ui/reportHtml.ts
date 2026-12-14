// Pure HTML renderer for the report webview (FR-VSC-007/008). Every engine string is
// escaped; buttons carry only data-* IDs which the extension resolves itself.
import type { Finding, FixPlan, Report } from "../types";
import { escapeHtml as e, ShellKind } from "../util";

export interface HtmlOptions {
  cspSource: string;
  nonce: string;
  styleUri: string;
  scriptUri: string;
  shell: ShellKind;
  trusted: boolean;
}

const LABEL: Record<Finding["severity"], string> = { error: "Error", warning: "Warning", info: "Info" };
const ICON: Record<Finding["severity"], string> = { error: "⛔", warning: "⚠️", info: "ℹ️" };

function planHtml(plan: FixPlan, report: Report, shell: ShellKind, trusted: boolean, label: string): string {
  const commands = plan.steps
    .map((s) => {
      const cmd = s.shell_rendered?.[shell] ?? "";
      if (!cmd) return `<li>${e(s.description)}</li>`;
      return `<li>${e(s.description)}<pre class="cmd"><code>${e(cmd)}</code></pre></li>`;
    })
    .join("");
  const runnable = plan.steps.some((s) => s.kind !== "editor");
  const editorOnly = plan.steps.every((s) => s.kind === "editor");
  const buttons: string[] = [];
  if (trusted) {
    if (runnable) {
      buttons.push(`<button data-action="runInTerminal" data-run="${e(report.run_id)}" data-plan="${e(plan.ref)}">Run in terminal</button>`);
      buttons.push(`<button data-action="runPlan" data-run="${e(report.run_id)}" data-plan="${e(plan.ref)}">Run with progress</button>`);
    } else if (editorOnly) {
      buttons.push(`<button data-action="runPlan" data-run="${e(report.run_id)}" data-plan="${e(plan.ref)}">${e(plan.title)}</button>`);
    }
  }
  if (runnable) buttons.push(`<button class="secondary" data-action="copyPlan" data-run="${e(report.run_id)}" data-plan="${e(plan.ref)}">Copy command</button>`);
  return `<div class="plan"><div class="plan-title"><strong>${e(label)}:</strong> ${e(plan.title)}
    <span class="risk risk-${e(plan.risk)}">risk: ${e(plan.risk)}</span></div>
    <ol>${commands}</ol>${plan.note ? `<p class="note">${e(plan.note)}</p>` : ""}
    <div class="buttons">${buttons.join("")}</div></div>`;
}

function findingHtml(f: Finding, report: Report, opts: HtmlOptions): string {
  const loc = f.location
    ? `<div class="where">${e(f.location.file)}${f.location.cell_index != null ? ` (cell ${f.location.cell_index + 1})` : ""}:${f.location.line}</div>`
    : "";
  const plans = [f.fix_plan_ref, ...f.alternative_plan_refs]
    .map((ref, i) => {
      const plan = report.fix_plans.find((p) => p.ref === ref);
      return plan ? planHtml(plan, report, opts.shell, opts.trusted, i === 0 ? "Fix" : "Alternative") : "";
    })
    .join("");
  return `<article class="finding sev-${e(f.severity)}" aria-labelledby="f-${e(f.id)}-${e(f.fix_plan_ref ?? "")}">
    <h3 id="f-${e(f.id)}-${e(f.fix_plan_ref ?? "")}"><span class="sev" aria-hidden="true">${ICON[f.severity]}</span>
      <span class="sev-label">${LABEL[f.severity]}</span> <code>${e(f.id)}</code> ${e(f.title)}</h3>
    ${loc}
    ${f.evidence.length ? `<ul class="evidence">${f.evidence.map((x) => `<li>${e(x)}</li>`).join("")}</ul>` : ""}
    ${f.explain ? `<p><strong>Why:</strong> ${e(f.explain)}</p>` : ""}
    ${f.sign ? `<p><strong>How you'd notice:</strong> <code>${e(f.sign)}</code></p>` : ""}
    ${f.confidence !== "certain" ? `<p class="confidence">Confidence: ${e(f.confidence)}</p>` : ""}
    ${plans}
    <div class="buttons"><button class="secondary" data-action="explain" data-id="${e(f.id)}">Explain</button></div>
  </article>`;
}

export function renderReportHtml(report: Report | undefined, opts: HtmlOptions): string {
  const csp = [
    "default-src 'none'",
    `style-src ${opts.cspSource}`,
    `script-src 'nonce-${opts.nonce}'`,
    `img-src ${opts.cspSource}`,
    `font-src ${opts.cspSource}`,
  ].join("; ");
  const body = report ? reportBody(report, opts) : `<p>No report yet. Open a Python file or notebook, or run “EnvLens: Check Current File/Notebook”.</p>`;
  return `<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8">
<meta http-equiv="Content-Security-Policy" content="${csp}">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<link rel="stylesheet" href="${e(opts.styleUri)}"><title>EnvLens report</title></head>
<body><main aria-label="EnvLens report">${body}</main>
<script nonce="${opts.nonce}" src="${e(opts.scriptUri)}"></script></body></html>`;
}

function reportBody(report: Report, opts: HtmlOptions): string {
  const visible = report.findings.filter((f) => !f.suppressed);
  const groups: Finding["severity"][] = ["error", "warning", "info"];
  const contexts = report.contexts
    .map((c) => {
      const interp = report.interpreters.find((i) => i.ref === c.interpreter_ref);
      return `<tr><th scope="row">${e(c.id)}</th><td><code>${e(interp ? interp.path : "(not resolved)")}</code></td>
        <td>${e(interp?.version ?? "")}</td><td>${e(c.source)}</td></tr>`;
    })
    .join("");
  const sections = groups
    .map((sev) => {
      const items = visible.filter((f) => f.severity === sev);
      if (!items.length) return "";
      return `<section aria-labelledby="h-${sev}"><h2 id="h-${sev}">${LABEL[sev]}s (${items.length})</h2>
        ${items.map((f) => findingHtml(f, report, opts)).join("")}</section>`;
    })
    .join("");
  const banner = report.simulated
    ? `<p class="banner" role="note"><strong>SIMULATED</strong> — demo data; nothing on this computer was inspected or changed.</p>`
    : "";
  const trust = opts.trusted ? "" : `<p class="banner" role="note">Restricted Mode: static checks only. Trust this folder to enable full checks and fixes.</p>`;
  return `${banner}${trust}
  <header><h1>EnvLens — ${e(report.project_name)}</h1>
  <p class="summary">${report.summary.error} error(s), ${report.summary.warning} warning(s), ${report.summary.info} info · mode: ${e(report.mode)} · engine ${e(report.engine_version)} · rules ${e(report.rulepack_version)}</p>
  <div class="buttons"><button data-action="recheck">Re-check</button>
  <button class="secondary" data-action="copyRedacted">Copy redacted report</button>
  <button class="secondary" data-action="iRanIt">I ran it</button></div></header>
  <section aria-labelledby="h-map"><h2 id="h-map">Who runs what</h2>
  <table><thead><tr><th scope="col">Context</th><th scope="col">Interpreter</th><th scope="col">Version</th><th scope="col">Found via</th></tr></thead>
  <tbody>${contexts || `<tr><td colspan="4">No run contexts resolved.</td></tr>`}</tbody></table></section>
  ${sections || `<p class="ok">✅ Env OK — no problems found.</p>`}`;
}
