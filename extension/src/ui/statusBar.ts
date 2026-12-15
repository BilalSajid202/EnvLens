import * as vscode from "vscode";
import type { Report } from "../types";

/** FR-VSC-003: icon + text (never colour alone), tooltip with interpreter and top finding. */
export class StatusBar implements vscode.Disposable {
  private readonly item = vscode.window.createStatusBarItem("envlens.status", vscode.StatusBarAlignment.Left, 50);

  constructor() {
    this.item.name = "EnvLens";
    this.item.command = "envlens.showReport";
    this.item.text = "$(circle-slash) Env: not analysed";
    this.item.show();
  }

  checking(): void {
    this.item.text = vscode.l10n.t("$(sync~spin) Checking…");
    this.item.accessibilityInformation = { label: vscode.l10n.t("EnvLens is checking the environment") };
    this.item.backgroundColor = undefined;
  }

  notAnalysed(reason: string): void {
    this.item.text = vscode.l10n.t("$(circle-slash) Env: not analysed");
    this.item.tooltip = reason;
    this.item.accessibilityInformation = { label: vscode.l10n.t("EnvLens: not analysed. {0}", reason) };
    this.item.backgroundColor = undefined;
  }

  stopped(): void {
    this.item.text = vscode.l10n.t("$(debug-disconnect) EnvLens engine stopped");
    this.item.tooltip = vscode.l10n.t("EnvLens stopped after repeated errors. Click to view logs.");
    this.item.command = "envlens.showLogs";
  }

  update(report: Report): void {
    this.item.command = "envlens.showReport";
    const visible = report.findings.filter((f) => !f.suppressed);
    const errors = visible.filter((f) => f.severity === "error").length;
    const warnings = visible.filter((f) => f.severity === "warning").length;
    const primaryRef = (report.analysis?.primary_ref as string | undefined) ?? report.interpreters[0]?.ref;
    const primary = report.interpreters.find((i) => i.ref === primaryRef);
    const interp = primary ? `${primary.name || primary.path} (Python ${primary.version || "?"})` : "—";
    const top = visible[0];
    const md = new vscode.MarkdownString(undefined, true);
    md.appendMarkdown(`**EnvLens** — mode: ${report.mode}\n\n`);
    md.appendMarkdown(`Interpreter: \`${interp.replace(/`/g, "'")}\`\n\n`);
    if (top) md.appendText(`${top.id}: ${top.title}`);
    this.item.tooltip = md;
    if (errors > 0) {
      this.item.text = `$(error) Env: ${errors + warnings}`;
      this.item.backgroundColor = new vscode.ThemeColor("statusBarItem.errorBackground");
      this.item.accessibilityInformation = { label: vscode.l10n.t("EnvLens: {0} errors, {1} warnings", errors, warnings) };
    } else if (warnings > 0) {
      this.item.text = `$(warning) Env: ${warnings}`;
      this.item.backgroundColor = new vscode.ThemeColor("statusBarItem.warningBackground");
      this.item.accessibilityInformation = { label: vscode.l10n.t("EnvLens: {0} warnings", warnings) };
    } else {
      this.item.text = vscode.l10n.t("$(check) Env OK");
      this.item.backgroundColor = undefined;
      this.item.accessibilityInformation = { label: vscode.l10n.t("EnvLens: environment OK") };
    }
  }

  get text(): string {
    return this.item.text;
  }

  dispose(): void {
    this.item.dispose();
  }
}
