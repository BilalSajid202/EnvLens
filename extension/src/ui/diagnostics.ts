import * as path from "node:path";
import * as vscode from "vscode";
import type { Finding, Report } from "../types";

const SEVERITY: Record<Finding["severity"], vscode.DiagnosticSeverity> = {
  error: vscode.DiagnosticSeverity.Error,
  warning: vscode.DiagnosticSeverity.Warning,
  info: vscode.DiagnosticSeverity.Information,
};

/** Findings governed by envlens.importDiagnostics (per-import problems). */
const IMPORT_IDS = new Set(["EL301", "EL302", "EL303", "EL396"]);

export interface DiagnosticData {
  finding: Finding;
  runId: string;
}

/** FR-VSC-005: only findings with a location become diagnostics; others stay in the report. */
export class Diagnostics implements vscode.Disposable {
  readonly collection = vscode.languages.createDiagnosticCollection("envlens");
  /** diagnostic → finding, for code actions. */
  readonly data = new WeakMap<vscode.Diagnostic, DiagnosticData>();
  private owned = new Map<string, Set<string>>(); // workspace root -> uris we set

  private targetUri(finding: Finding): vscode.Uri | undefined {
    const loc = finding.location;
    if (!loc || !loc.file) return undefined;
    if (!path.isAbsolute(loc.file)) return undefined;
    const fileUri = vscode.Uri.file(loc.file);
    if (loc.cell_index === undefined || loc.cell_index === null) return fileUri;
    const nb = vscode.workspace.notebookDocuments.find((d) => d.uri.fsPath === fileUri.fsPath);
    const cell = nb?.cellAt(loc.cell_index);
    return cell?.document.uri;
  }

  publish(report: Report, scope: string, mode: "openFiles" | "workspace" | "off"): void {
    const byUri = new Map<string, { uri: vscode.Uri; diags: vscode.Diagnostic[] }>();
    for (const finding of report.findings) {
      if (finding.suppressed || mode === "off") continue;
      const uri = this.targetUri(finding);
      if (!uri) continue;
      if (mode === "openFiles" && IMPORT_IDS.has(finding.id) && !this.isOpen(uri)) continue;
      const loc = finding.location!;
      const start = new vscode.Position(Math.max(0, loc.line - 1), Math.max(0, loc.column));
      const end = new vscode.Position(Math.max(0, (loc.end_line || loc.line) - 1), Math.max(loc.column, loc.end_column || 0));
      const range = new vscode.Range(start, end.isAfter(start) ? end : start.translate(0, 0));
      const diag = new vscode.Diagnostic(range, finding.title, SEVERITY[finding.severity]);
      diag.source = "EnvLens";
      diag.code = {
        value: finding.id,
        target: vscode.Uri.parse(`command:envlens.explain?${encodeURIComponent(JSON.stringify([finding.id]))}`),
      };
      if (finding.confidence !== "certain") diag.message += ` (${finding.confidence})`;
      this.data.set(diag, { finding, runId: report.run_id });
      const key = uri.toString();
      if (!byUri.has(key)) byUri.set(key, { uri, diags: [] });
      byUri.get(key)!.diags.push(diag);
    }
    for (const old of this.owned.get(scope) ?? []) {
      if (!byUri.has(old)) this.collection.delete(vscode.Uri.parse(old));
    }
    for (const { uri, diags } of byUri.values()) this.collection.set(uri, diags);
    this.owned.set(scope, new Set(byUri.keys()));
  }

  private isOpen(uri: vscode.Uri): boolean {
    return (
      vscode.workspace.textDocuments.some((d) => d.uri.toString() === uri.toString()) ||
      uri.scheme === "vscode-notebook-cell"
    );
  }

  clear(scope: string): void {
    for (const uri of this.owned.get(scope) ?? []) this.collection.delete(vscode.Uri.parse(uri));
    this.owned.delete(scope);
  }

  dispose(): void {
    this.collection.dispose();
  }
}
