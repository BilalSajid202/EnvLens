// EnvLens for VS Code — entry point. Activation does no synchronous heavy work
// (NFR-PERF-005/007): the engine starts lazily on the first check.
import * as vscode from "vscode";
import { Controller } from "./controller";
import { Log } from "./log";
import { PythonIntegration } from "./python";
import { ReportStore } from "./store";
import { Telemetry } from "./telemetry";
import { checkEvent, fixEvent } from "./telemetryPayload";
import { TerminalRunner } from "./terminal";
import type { FixOutcome, Report } from "./types";
import { EnvLensCodeActions, ImportHover } from "./ui/codeActions";
import { Diagnostics } from "./ui/diagnostics";
import { ReportMessage, ReportView } from "./ui/reportView";
import { StatusBar } from "./ui/statusBar";
import { redact, renderForShell } from "./util";

const SCENARIOS = ["phantom-venv", "numpy-abi", "missing-ipykernel", "shadowing", "pep668", "wrong-terminal"];

/** Handle returned from activate(); used by the integration tests, not a public API. */
export interface EnvLensTestApi {
  store: ReportStore;
  controller: Controller;
  statusText(): string;
  /** Wall time of activate() itself (NFR-PERF-005). */
  activationMs: number;
}

export async function activate(context: vscode.ExtensionContext): Promise<EnvLensTestApi> {
  const activationStart = performance.now();
  const log = new Log();
  const python = new PythonIntegration();
  const store = new ReportStore();
  const diagnostics = new Diagnostics();
  const statusBar = new StatusBar();
  const terminal = new TerminalRunner();
  const telemetry = new Telemetry({
    extension: String(context.extension.packageJSON.version ?? ""),
    vscode: vscode.version,
    platform: process.platform,
  });
  let sessionConfirmed = false;

  const view = new ReportView(context.extensionUri, (msg) => void onWebviewMessage(msg), () => terminal.shell);
  const controller = new Controller(context, log, python, store, diagnostics, statusBar, view);
  controller.onReport = (report, ms) => {
    if (!report.simulated && report.engine_version !== "extension") telemetry.send("check", checkEvent(report, ms, telemetry.versionsInfo));
  };
  context.subscriptions.push(log, python, diagnostics, statusBar, terminal, view, controller, telemetry);

  void python.activate().then(() => {
    if (!python.available) log.info("Python extension not installed — limited context detection (EL180)");
  });

  // -- helpers ------------------------------------------------------------------------------
  const checkActive = (reason: string, delay = 750): void => {
    const nbEditor = vscode.window.activeNotebookEditor;
    const editor = vscode.window.activeTextEditor;
    if (nbEditor && nbEditor.notebook.notebookType === "jupyter-notebook") {
      const nb = nbEditor.notebook;
      const folder = controller.folderFor(nb.uri);
      if (folder && controller.config_notebooks(nb.uri)) controller.schedule({ folder, target: nb.uri, notebook: nb, reason }, delay);
      return;
    }
    if (editor && editor.document.languageId === "python" && editor.document.uri.scheme === "file") {
      const folder = controller.folderFor(editor.document.uri);
      if (folder && controller.config_python(editor.document.uri)) controller.schedule({ folder, target: editor.document.uri, reason }, delay);
      return;
    }
    for (const folder of vscode.workspace.workspaceFolders ?? []) controller.schedule({ folder, reason }, delay);
  };

  const confirmFix = async (title: string, detail: string): Promise<boolean> => {
    const mode = vscode.workspace.getConfiguration("envlens").get<string>("fix.confirm", "always");
    if (mode === "perSession" && sessionConfirmed) return true;
    const apply = vscode.l10n.t("Apply");
    const choice = await vscode.window.showWarningMessage(title, { modal: true, detail }, apply);
    if (choice === apply && mode === "perSession") sessionConfirmed = true;
    return choice === apply;
  };

  const runEditorAction = async (action: string, args: Record<string, string>): Promise<void> => {
    if (action === "selectInterpreter" || action === "activateInTerminal") await python.selectInterpreter(args.python);
    else if (action === "selectKernel") await python.selectKernel();
    else if (action === "addDependency") await addDependency(args.packages?.split(",")[0] ?? "");
    else if (action === "installPython") void vscode.env.openExternal(vscode.Uri.parse("https://www.python.org/downloads/"));
  };

  const runPlan = async (runId: string, planRef: string, viaTerminal = false): Promise<void> => {
    if (!vscode.workspace.isTrusted) {
      void vscode.window.showInformationMessage(vscode.l10n.t("Trust this folder to enable fixes."));
      return;
    }
    const report = store.byRunId(runId);
    const plan = report?.fix_plans.find((p) => p.ref === planRef);
    if (!report || !plan) return;
    if (plan.steps.every((s) => s.kind === "editor")) {
      for (const s of plan.steps) await runEditorAction(s.editor_action ?? "", s.builtin_args);
      return recheckAll("editor action");
    }
    const shell = terminal.shell;
    const detail = [
      ...plan.steps.map((s, i) => `${i + 1}. ${s.description}${s.shell_rendered?.[shell] ? `\n   ${s.shell_rendered[shell]}` : ""}`),
      plan.note ? `\n${plan.note}` : "",
      plan.requires_restart.length ? `\nAfterwards restart: ${plan.requires_restart.join(", ")}.` : "",
      "\nA snapshot is saved first; the undo command is shown if anything fails.",
    ].join("\n");
    if (plan.requires_restart.includes("kernel")) {
      const shutdown = vscode.l10n.t("Shut down kernel and continue");
      const cont = vscode.l10n.t("Continue");
      const choice = await vscode.window.showWarningMessage(
        vscode.l10n.t("Running kernels or debug sessions using this Python must be stopped first (EL904)."),
        { modal: true }, shutdown, cont);
      if (!choice) return;
      if (choice === shutdown) await vscode.commands.executeCommand("jupyter.notebookeditor.shutdown").then(undefined, () => undefined);
    }
    if (!(await confirmFix(plan.title, detail))) return;
    if (viaTerminal) {
      const ok = await terminal.run(plan);
      if (ok === undefined) {
        const ran = vscode.l10n.t("I ran it");
        const choice = await vscode.window.showInformationMessage(vscode.l10n.t("Re-check when the command has finished."), ran);
        if (choice === ran) return recheckAll("manual");
        return;
      }
      if (!ok) void vscode.window.showErrorMessage(vscode.l10n.t("The fix command failed. See the EnvLens terminal."));
      return afterFix(plan.requires_restart);
    }
    if (!controller.engine) return;
    const fixStarted = Date.now();
    const outcome = await vscode.window.withProgress(
      { location: vscode.ProgressLocation.Notification, title: plan.title, cancellable: true },
      async (progress, token) => {
        controller.engine!.onProgress = (p) => {
          const data = (p as { event: string; data: Record<string, unknown> });
          if (data.event === "step") progress.report({ message: `${data.data.index}/${data.data.total} ${data.data.description}` });
        };
        return controller.engine!.request<FixOutcome>(
          "applyFix", { run_id: runId, plan_ref: planRef, confirmed: true },
          { onCancel: (cb) => token.onCancellationRequested(cb) });
      },
    );
    telemetry.send("fix", fixEvent(plan.finding_ids, outcome, Date.now() - fixStarted, telemetry.versionsInfo));
    if (outcome.status === "ok" || outcome.status === "nothing-to-do") {
      for (const a of outcome.editor_actions ?? []) await runEditorAction(a.action, a.args);
      void vscode.window.showInformationMessage(`EnvLens: ${plan.title} — ${outcome.message || "done"}`);
      return afterFix(outcome.requires_restart ?? plan.requires_restart);
    }
    const undo = outcome.undo_rendered?.[shell];
    const copyUndo = vscode.l10n.t("Copy undo command");
    const choice = await vscode.window.showErrorMessage(
      `EnvLens [${outcome.finding_id}] ${outcome.message}`, ...(undo ? [copyUndo] : []), vscode.l10n.t("Show logs"));
    log.error(outcome.steps.map((s) => `${s.description}: ${s.status}\n${s.stderr_tail}`).join("\n"));
    if (choice === copyUndo && undo) await vscode.env.clipboard.writeText(undo);
    else if (choice) log.show();
    await recheckAll("after failed fix");
  };

  const afterFix = async (restart: string[]): Promise<void> => {
    if (restart.includes("kernel") && vscode.window.activeNotebookEditor) {
      const restartBtn = vscode.l10n.t("Restart kernel");
      const choice = await vscode.window.showInformationMessage(
        vscode.l10n.t("Restart the kernel so it picks up the changes."), restartBtn);
      if (choice === restartBtn) await python.restartKernel();
    }
    await recheckAll("after fix"); // FR-FIX-012
  };

  const recheckAll = async (reason: string): Promise<void> => {
    checkActive(reason, 0);
  };

  const addDependency = async (pkg: string): Promise<void> => {
    const folder = controller.folderFor(vscode.window.activeTextEditor?.document.uri);
    if (!folder || !pkg) return;
    const uri = vscode.Uri.joinPath(folder.uri, "pyproject.toml");
    let doc: vscode.TextDocument;
    try {
      doc = await vscode.workspace.openTextDocument(uri);
    } catch {
      void vscode.window.showInformationMessage(vscode.l10n.t("No pyproject.toml found; add {0} to your requirements file.", pkg));
      return;
    }
    const text = doc.getText();
    const match = /^dependencies\s*=\s*\[/m.exec(text);
    if (!match) {
      await vscode.window.showTextDocument(doc);
      return;
    }
    const pos = doc.positionAt(match.index + match[0].length);
    const edit = new vscode.WorkspaceEdit();
    edit.insert(uri, pos, `\n    ${JSON.stringify(pkg)},`);
    await vscode.workspace.applyEdit(edit);
    await vscode.window.showTextDocument(doc);
  };

  async function onWebviewMessage(msg: ReportMessage): Promise<void> {
    const report = msg.runId ? store.byRunId(msg.runId) : store.current();
    switch (msg.action) {
      case "runPlan":
        if (msg.runId && msg.planRef) await runPlan(msg.runId, msg.planRef, false);
        break;
      case "runInTerminal":
        if (msg.runId && msg.planRef) await runPlan(msg.runId, msg.planRef, true);
        break;
      case "copyPlan": {
        const plan = report?.fix_plans.find((p) => p.ref === msg.planRef);
        const text = plan?.steps.map((s) => s.shell_rendered?.[terminal.shell]).filter(Boolean).join("\n");
        if (text) await vscode.env.clipboard.writeText(text);
        break;
      }
      case "explain":
        if (msg.id) await vscode.commands.executeCommand("envlens.explain", msg.id);
        break;
      case "copyRedacted":
        await vscode.commands.executeCommand("envlens.copyRedactedReport");
        break;
      case "recheck":
      case "iRanIt":
        await recheckAll(msg.action);
        break;
    }
  }

  // -- commands (FR-VSC-016) ------------------------------------------------------------------
  const reg = (id: string, fn: (...args: any[]) => unknown) => context.subscriptions.push(vscode.commands.registerCommand(id, fn));

  reg("envlens.checkCurrent", () => checkActive("command", 0));
  reg("envlens.scanWorkspace", async () => {
    for (const folder of vscode.workspace.workspaceFolders ?? []) {
      await vscode.window.withProgress({ location: vscode.ProgressLocation.Window, title: "EnvLens: scanning…" },
        () => controller.run({ folder, scan: true, reason: "scan" }));
    }
  });
  reg("envlens.showReport", () => view.show(store.current()));
  reg("envlens.runPlan", (runId: string, planRef: string) => runPlan(runId, planRef, false));
  reg("envlens.addDependency", (pkg: string) => addDependency(pkg));
  reg("envlens.fixAll", async () => {
    const report = store.current();
    if (!report) return checkActive("fixAll", 0);
    const plans = report.findings
      .filter((f) => !f.suppressed && f.fix_plan_ref)
      .map((f) => report.fix_plans.find((p) => p.ref === f.fix_plan_ref)!)
      .filter((p, i, all) => p && p.risk === "low" && p.steps.some((s) => s.kind === "command") && all.indexOf(p) === i);
    if (!plans.length) {
      void vscode.window.showInformationMessage(vscode.l10n.t("No safe automatic fixes available."));
      return;
    }
    const picked = await vscode.window.showQuickPick(
      plans.map((p) => ({ label: p.title, description: p.manager, picked: true, plan: p })),
      { canPickMany: true, title: vscode.l10n.t("EnvLens: choose fixes to apply") });
    for (const item of picked ?? []) await runPlan(report.run_id, item.plan.ref, false);
  });
  reg("envlens.createEnvironment", async () => {
    const folder = controller.folderFor(vscode.window.activeTextEditor?.document.uri);
    if (!folder || !vscode.workspace.isTrusted) return;
    const ok = await confirmFix(vscode.l10n.t("Create a project environment (.venv)?"),
      vscode.l10n.t("EnvLens will create .venv with uv (if available) or python -m venv, install declared dependencies, and select it."));
    if (!ok) return;
    if (!(await controller.ensureEngine()) || !controller.engine) {
      void vscode.window.showErrorMessage(vscode.l10n.t("No usable Python found to create an environment."));
      return;
    }
    const [host, launcher] = controller.engine.commandPrefix;
    const plan = {
      ref: "init", target_interpreter_ref: null, title: "Create project environment", requires_restart: [], risk: "low" as const,
      manager: "venv", finding_ids: [], alternative: false, note: "", after: "",
      steps: [{
        description: "envlens init", argv: [host, "-I", launcher, "init", folder.uri.fsPath, "--yes", "--non-interactive"],
        kind: "command" as const, cwd: folder.uri.fsPath, undo_argv: [], undo_rendered: {}, verify: {}, editor_action: null,
        builtin_action: null, builtin_args: {}, shell_rendered: { [terminal.shell]: renderForShell(
          [host, "-I", launcher, "init", folder.uri.fsPath, "--yes", "--non-interactive"], terminal.shell) },
      }],
    };
    await terminal.run(plan);
    void vscode.window.showInformationMessage(vscode.l10n.t("When it finishes, select .venv as your interpreter."));
  });
  reg("envlens.listKernels", async () => {
    if (!(await controller.ensureEngine()) || !controller.engine) return;
    const result = await controller.engine.request<{ kernelspecs: { name: string; display_name: string; python: string | null; healthy: boolean }[] }>("kernels", {});
    await vscode.window.showQuickPick(result.kernelspecs.map((k) => ({
      label: `${k.healthy ? "$(check)" : "$(warning)"} ${k.display_name}`, description: k.name, detail: k.python ?? "(unresolved)",
    })), { title: "Jupyter kernels" });
  });
  reg("envlens.pruneKernels", async () => {
    const folder = vscode.workspace.workspaceFolders?.[0];
    if (!folder) return;
    const report = await controller.run({ folder, scan: true, reason: "prune" });
    const stale = report?.findings.filter((f) => f.id === "EL103" && f.fix_plan_ref) ?? [];
    if (!stale.length) {
      void vscode.window.showInformationMessage(vscode.l10n.t("No stale kernels found."));
      return;
    }
    for (const f of stale) await runPlan(report!.run_id, f.fix_plan_ref!, false);
  });
  reg("envlens.explain", async (id?: string) => {
    const findingId = id ?? (await vscode.window.showInputBox({ prompt: "Finding ID (e.g. EL101)" }));
    if (!findingId) return;
    let text = "";
    if (controller.engine && (await controller.ensureEngine())) {
      text = (await controller.engine.request<{ text: string }>("explain", { id: findingId })).text;
    }
    const doc = await vscode.workspace.openTextDocument({ content: text || `No explanation for ${findingId}.`, language: "markdown" });
    await vscode.window.showTextDocument(doc, { preview: true, viewColumn: vscode.ViewColumn.Beside });
  });
  reg("envlens.copyRedactedReport", async () => {
    const report = store.current();
    if (!report) return;
    let text = redact(JSON.stringify(report, null, 2));
    if (controller.engine?.state === "running") {
      try {
        text = (await controller.engine.request<{ text: string }>("redact", { run_id: report.run_id })).text;
      } catch {
        /* keep the TS-side redaction */
      }
    }
    // NFR-PRIV-003: preview before copying.
    const doc = await vscode.workspace.openTextDocument({ content: text, language: "json" });
    await vscode.window.showTextDocument(doc, { preview: true });
    const copy = vscode.l10n.t("Copy to clipboard");
    if ((await vscode.window.showInformationMessage(vscode.l10n.t("Review the redacted report, then copy it."), copy)) === copy) {
      await vscode.env.clipboard.writeText(text);
    }
  });
  reg("envlens.demo", async () => {
    const scenario = await vscode.window.showQuickPick(SCENARIOS, { title: "EnvLens demo scenario (simulated)" });
    if (!scenario) return;
    let report: Report | undefined;
    if (await controller.ensureEngine()) report = await controller.engine?.request<Report>("demo", { scenario });
    if (report) {
      store.set(`demo:${scenario}`, report);
      view.show(report);
    }
  });
  reg("envlens.showLogs", () => log.show());
  reg("envlens.restartEngine", () => controller.restartEngine());

  // -- providers --------------------------------------------------------------------------------
  const selector: vscode.DocumentSelector = [{ language: "python", scheme: "file" }, { language: "python", scheme: "vscode-notebook-cell" }];
  context.subscriptions.push(
    vscode.languages.registerCodeActionsProvider(selector, new EnvLensCodeActions(diagnostics, store), {
      providedCodeActionKinds: EnvLensCodeActions.kinds,
    }),
    vscode.languages.registerHoverProvider(selector, new ImportHover(diagnostics)),
  );

  // -- triggers (FR-VSC-002) --------------------------------------------------------------------
  const watch = (name: string, resource?: vscode.Uri) => controller.triggerEnabled(name, resource);
  context.subscriptions.push(
    vscode.workspace.onDidOpenTextDocument((d) => d.languageId === "python" && watch("open", d.uri) && checkActive("open")),
    vscode.window.onDidChangeActiveTextEditor((e) => e?.document.languageId === "python" && watch("open", e.document.uri) && checkActive("open")),
    vscode.workspace.onDidOpenNotebookDocument((nb) => watch("open", nb.uri) && checkActive("open")),
    vscode.window.onDidChangeActiveNotebookEditor((e) => e && watch("open", e.notebook.uri) && checkActive("open")),
    vscode.workspace.onDidChangeNotebookDocument((e) => e.metadata && watch("kernelChange", e.notebook.uri) && checkActive("kernelChange")),
    vscode.workspace.onDidSaveTextDocument((d) => {
      if (controller.isManifest(d.uri) && watch("manifestChange", d.uri)) checkActive("manifestChange");
      else if (d.languageId === "python" && watch("save", d.uri)) checkActive("save");
    }),
    vscode.workspace.onDidSaveNotebookDocument((nb) => watch("save", nb.uri) && checkActive("save")),
    python.onDidChangeInterpreter(() => watch("interpreterChange") && checkActive("interpreterChange")),
    terminal.onDidFinishInstall(() => watch("terminalInstall") && checkActive("terminalInstall", 1500)),
    vscode.window.onDidChangeWindowState((s) => s.focused && controller.onFocus()),
    vscode.workspace.onDidGrantWorkspaceTrust(() => void controller.restartEngine().then(() => checkActive("trust", 0))),
    vscode.workspace.onDidChangeConfiguration((e) => e.affectsConfiguration("envlens") && checkActive("settings")),
    vscode.workspace.onDidChangeWorkspaceFolders(() => checkActive("folders")),
  );
  const watcher = vscode.workspace.createFileSystemWatcher(
    "**/{pyproject.toml,requirements*.txt,uv.lock,poetry.lock,Pipfile,environment.yml,pyvenv.cfg,.python-version}");
  watcher.onDidChange((u) => watch("manifestChange", u) && checkActive("manifestChange"));
  watcher.onDidCreate((u) => watch("manifestChange", u) && checkActive("manifestChange"));
  context.subscriptions.push(watcher);

  if (!vscode.workspace.isTrusted) statusBar.notAnalysed(vscode.l10n.t("Trust this folder to enable full checks."));
  checkActive("startup", 1500);
  const activationMs = performance.now() - activationStart;
  log.info(`activated in ${activationMs.toFixed(1)} ms`);
  return { store, controller, statusText: () => statusBar.text, activationMs };
}

export function deactivate(): void {
  /* disposables handle cleanup */
}
