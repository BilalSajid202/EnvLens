import * as vscode from "vscode";
import type { Report } from "../types";
import { nonce, ShellKind } from "../util";
import { renderReportHtml } from "./reportHtml";

export interface ReportMessage {
  action: string;
  runId?: string;
  planRef?: string;
  id?: string;
}

/** The EnvLens report webview (FR-VSC-007, FR-VSC-008). */
export class ReportView implements vscode.Disposable {
  private panel: vscode.WebviewPanel | undefined;
  private report: Report | undefined;

  constructor(
    private readonly extensionUri: vscode.Uri,
    private readonly onMessage: (msg: ReportMessage) => void,
    private readonly shell: () => ShellKind,
  ) {}

  show(report: Report | undefined): void {
    this.report = report;
    if (!this.panel) {
      const media = vscode.Uri.joinPath(this.extensionUri, "media");
      this.panel = vscode.window.createWebviewPanel("envlens.report", "EnvLens Report", vscode.ViewColumn.Beside, {
        enableScripts: true,
        localResourceRoots: [media],
        retainContextWhenHidden: false,
      });
      this.panel.onDidDispose(() => (this.panel = undefined));
      this.panel.webview.onDidReceiveMessage((msg: unknown) => {
        // Accept only the expected shape; never evaluate anything from the webview.
        if (!msg || typeof msg !== "object") return;
        const m = msg as Record<string, unknown>;
        const str = (v: unknown) => (typeof v === "string" && v.length < 200 ? v : undefined);
        const action = str(m.action);
        if (action) this.onMessage({ action, runId: str(m.runId), planRef: str(m.planRef), id: str(m.id) });
      });
    }
    this.render();
    this.panel.reveal(undefined, true);
  }

  update(report: Report): void {
    if (this.panel && (!this.report || this.report.root === report.root || report.simulated)) {
      this.report = report;
      this.render();
    }
  }

  private render(): void {
    if (!this.panel) return;
    const webview = this.panel.webview;
    const media = vscode.Uri.joinPath(this.extensionUri, "media");
    webview.html = renderReportHtml(this.report, {
      cspSource: webview.cspSource,
      nonce: nonce(),
      styleUri: webview.asWebviewUri(vscode.Uri.joinPath(media, "report.css")).toString(),
      scriptUri: webview.asWebviewUri(vscode.Uri.joinPath(media, "report.js")).toString(),
      shell: this.shell(),
      trusted: vscode.workspace.isTrusted && !this.report?.simulated,
    });
  }

  dispose(): void {
    this.panel?.dispose();
  }
}
