import * as vscode from "vscode";
import type { Diagnostics } from "./diagnostics";
import type { ReportStore } from "../store";

/** FR-VSC-006 quick fixes. Commands carry IDs (run id + plan ref), never shell strings. */
export class EnvLensCodeActions implements vscode.CodeActionProvider {
  static readonly kinds = [vscode.CodeActionKind.QuickFix];

  constructor(
    private readonly diagnostics: Diagnostics,
    private readonly store: ReportStore,
  ) {}

  provideCodeActions(document: vscode.TextDocument, _range: vscode.Range, context: vscode.CodeActionContext): vscode.CodeAction[] {
    const actions: vscode.CodeAction[] = [];
    for (const diag of context.diagnostics) {
      if (diag.source !== "EnvLens") continue;
      const data = this.diagnostics.data.get(diag);
      if (!data) continue;
      const { finding, runId } = data;
      const report = this.store.byRunId(runId);
      const refs = [finding.fix_plan_ref, ...finding.alternative_plan_refs].filter((r): r is string => !!r);
      for (const ref of refs) {
        const plan = report?.fix_plans.find((p) => p.ref === ref);
        if (!plan) continue;
        const action = new vscode.CodeAction(plan.title, vscode.CodeActionKind.QuickFix);
        action.diagnostics = [diag];
        action.isPreferred = ref === finding.fix_plan_ref;
        action.command = { command: "envlens.runPlan", title: plan.title, arguments: [runId, ref] };
        actions.push(action);
      }
      if (finding.id === "EL302") {
        const pkg = String(finding.data?.package ?? "");
        if (pkg) {
          const add = new vscode.CodeAction(vscode.l10n.t("Add {0} to pyproject.toml", pkg), vscode.CodeActionKind.QuickFix);
          add.diagnostics = [diag];
          add.command = { command: "envlens.addDependency", title: "add", arguments: [pkg, document.uri] };
          actions.push(add);
        }
      }
      const ignore = new vscode.CodeAction(vscode.l10n.t("Ignore {0} for this line", finding.id), vscode.CodeActionKind.QuickFix);
      ignore.diagnostics = [diag];
      const line = document.lineAt(diag.range.start.line);
      ignore.edit = new vscode.WorkspaceEdit();
      ignore.edit.insert(document.uri, line.range.end, `  # envlens: ignore[${finding.id}]`);
      actions.push(ignore);
      const explain = new vscode.CodeAction(vscode.l10n.t("Explain {0}", finding.id), vscode.CodeActionKind.QuickFix);
      explain.command = { command: "envlens.explain", title: "explain", arguments: [finding.id] };
      actions.push(explain);
    }
    return actions;
  }
}

/** Hover on import lines: which environment the module resolves in (§8.1). */
export class ImportHover implements vscode.HoverProvider {
  constructor(private readonly diagnostics: Diagnostics) {}

  provideHover(document: vscode.TextDocument, position: vscode.Position): vscode.Hover | undefined {
    const diags = vscode.languages.getDiagnostics(document.uri).filter((d) => d.source === "EnvLens" && d.range.contains(position));
    if (!diags.length) return undefined;
    const md = new vscode.MarkdownString();
    for (const d of diags) {
      const data = this.diagnostics.data.get(d);
      if (!data) continue;
      md.appendMarkdown(`**${data.finding.id}** `);
      md.appendText(data.finding.title + "\n\n" + data.finding.explain + "\n\n");
      for (const e of data.finding.evidence.slice(0, 3)) md.appendText(`• ${e}\n`);
    }
    return new vscode.Hover(md);
  }
}
