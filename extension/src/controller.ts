// Check orchestration: triggers → debounce → cancellable, sequenced engine requests →
// diagnostics, status bar, report view, notifications (FR-VSC-002, -013, -014, -018).
import * as fs from "node:fs";
import * as path from "node:path";
import * as vscode from "vscode";
import { chooseHostPython } from "./engine/hostPython";
import { EngineClient, RpcError } from "./engine/client";
import { Sequencer } from "./engine/jsonrpc";
import type { Log } from "./log";
import type { PythonIntegration } from "./python";
import { runStaticChecks, staticReport } from "./staticChecks";
import type { ReportStore } from "./store";
import type { Report } from "./types";
import type { Diagnostics } from "./ui/diagnostics";
import type { ReportView } from "./ui/reportView";
import type { StatusBar } from "./ui/statusBar";
import { Throttle } from "./util";

export interface CheckRequest {
  folder: vscode.WorkspaceFolder;
  target?: vscode.Uri; // file or notebook; undefined = folder
  scan?: boolean;
  notebook?: vscode.NotebookDocument;
  reason: string;
}

export class Controller implements vscode.Disposable {
  engine: EngineClient | undefined;
  private readonly sequencer = new Sequencer();
  private readonly inflight = new Map<string, vscode.CancellationTokenSource>();
  private readonly timers = new Map<string, NodeJS.Timeout>();
  private readonly throttle = new Throttle();
  private engineReady: Promise<boolean> | undefined;
  private lastActivity = Date.now();
  /** Called after each successful check (used for opt-in telemetry). */
  onReport: ((report: Report, durationMs: number) => void) | undefined;

  constructor(
    private readonly context: vscode.ExtensionContext,
    private readonly log: Log,
    private readonly python: PythonIntegration,
    private readonly store: ReportStore,
    private readonly diagnostics: Diagnostics,
    private readonly statusBar: StatusBar,
    private readonly view: ReportView,
  ) {}

  private config(resource?: vscode.Uri): vscode.WorkspaceConfiguration {
    return vscode.workspace.getConfiguration("envlens", resource);
  }

  enabledFor(resource?: vscode.Uri): boolean {
    return this.config(resource).get<boolean>("enable", true);
  }

  config_notebooks(resource?: vscode.Uri): boolean {
    return this.config(resource).get<boolean>("notebooks.enabled", true);
  }

  config_python(resource?: vscode.Uri): boolean {
    return this.config(resource).get<boolean>("pythonFiles.enabled", true);
  }

  triggerEnabled(name: string, resource?: vscode.Uri): boolean {
    return this.config(resource).get<string[]>("checkOn", []).includes(name);
  }

  // -- engine lifecycle ------------------------------------------------------------------
  ensureEngine(): Promise<boolean> {
    if (!vscode.workspace.isTrusted) return Promise.resolve(false); // FR-VSC-010: no subprocesses
    if (!this.engineReady) this.engineReady = this.startEngine();
    return this.engineReady;
  }

  private async startEngine(): Promise<boolean> {
    const launcher = vscode.Uri.joinPath(this.context.extensionUri, "dist", "engine", "envlens_launcher.py").fsPath;
    if (!fs.existsSync(launcher)) {
      this.log.error(`bundled engine missing at ${launcher}; run 'npm run build'`);
      return false;
    }
    const targets = (vscode.workspace.workspaceFolders ?? [])
      .map((f) => this.python.selectedInterpreter(f.uri))
      .filter((p): p is string => !!p);
    const host = await chooseHostPython(this.config().get<string>("engine.pythonPath", ""), targets);
    if (!host) {
      this.log.warn("no Python 3.8+ found to run the engine; TypeScript-only checks");
      return false;
    }
    this.log.info(`engine host: ${host.path} (${host.source})`);
    const client = new EngineClient(host.path, launcher, this.log);
    client.onStateChange = (state) => {
      if (state === "fallback") this.log.warn("engine in one-shot fallback mode");
    };
    this.engine = client;
    try {
      await client.start();
      return true;
    } catch (e) {
      this.log.error(`engine failed to start: ${String(e)}`);
      return client.state === "fallback" || client.state === "restarting";
    }
  }

  async restartEngine(): Promise<void> {
    this.engine?.dispose();
    this.engine = undefined;
    this.engineReady = undefined;
    await this.ensureEngine();
  }

  // -- scheduling -------------------------------------------------------------------------
  schedule(req: CheckRequest, delayMs = 750): void {
    if (!this.enabledFor(req.folder.uri)) return;
    const key = this.key(req);
    const timer = this.timers.get(key);
    if (timer) clearTimeout(timer);
    this.timers.set(key, setTimeout(() => {
      this.timers.delete(key);
      void this.run(req);
    }, delayMs));
  }

  /** Cheap revalidation after a long idle period (window focus after 10 min). */
  onFocus(): void {
    const idle = Date.now() - this.lastActivity;
    this.lastActivity = Date.now();
    if (idle < 10 * 60 * 1000) return;
    for (const folder of vscode.workspace.workspaceFolders ?? []) this.schedule({ folder, reason: "focus" }, 100);
  }

  private key(req: CheckRequest): string {
    return `${req.folder.uri.toString()}|${req.scan ? "scan" : req.target?.toString() ?? "folder"}`;
  }

  async run(req: CheckRequest): Promise<Report | undefined> {
    this.lastActivity = Date.now();
    const key = this.key(req);
    this.inflight.get(key)?.cancel(); // newer trigger cancels the older request
    const cts = new vscode.CancellationTokenSource();
    this.inflight.set(key, cts);
    const seq = this.sequencer.begin(key);
    this.statusBar.checking();
    try {
      const started = Date.now();
      const report = await this.execute(req, cts.token);
      if (!report || !this.sequencer.isLatest(key, seq) || cts.token.isCancellationRequested) return undefined;
      this.apply(req, report);
      this.onReport?.(report, Date.now() - started);
      return report;
    } catch (e) {
      if (e instanceof RpcError && e.code === -32800) return undefined; // cancelled
      this.log.error(`check failed (${req.reason}): ${String(e)}`);
      this.statusBar.notAnalysed(vscode.l10n.t("EnvLens could not complete the check. See logs."));
      return undefined;
    } finally {
      if (this.inflight.get(key) === cts) this.inflight.delete(key);
      cts.dispose();
    }
  }

  private async execute(req: CheckRequest, token: vscode.CancellationToken): Promise<Report | undefined> {
    const root = req.folder.uri.fsPath;
    const ok = await this.ensureEngine();
    if (!ok || !this.engine) {
      const reason = vscode.workspace.isTrusted
        ? vscode.l10n.t("No usable Python found to run full checks.")
        : vscode.l10n.t("Trust this folder to enable full checks.");
      const candidates = [this.python.selectedInterpreter(req.folder.uri)].filter((p): p is string => !!p);
      // Trusted but no engine means no usable Python (EL001); untrusted means we chose not to run one.
      return staticReport(root, runStaticChecks(root, vscode.workspace.isTrusted, candidates), reason);
    }
    const contexts: Record<string, string> = {};
    const run = this.python.selectedInterpreter(req.target ?? req.folder.uri);
    if (run) {
      contexts["RC-RUN"] = run;
      contexts["RC-TEST"] = run;
    }
    let remoteKernel: string | undefined;
    if (req.notebook) {
      const nb = await this.python.notebookInterpreter(req.notebook);
      if (nb.python) contexts["RC-NB"] = nb.python;
      remoteKernel = nb.remote;
    }
    const cfg = this.config(req.folder.uri);
    const params = {
      path: req.target?.fsPath ?? root,
      contexts,
      deep: cfg.get<boolean>("deepChecks", false),
      timeout: cfg.get<number>("engine.timeoutSeconds", 10),
      remoteKernel,
      kernelspecs: !!req.scan,
      settings: {
        severity_overrides: cfg.get<Record<string, string>>("severityOverrides", {}),
        ignore: cfg.get<string[]>("ignore", []),
        manager: cfg.get<string>("fix.preferManager", "auto"),
      },
    };
    if (this.engine.state === "fallback") {
      const args = [req.scan ? "scan" : "check", params.path];
      if (run) args.push("--python", run);
      return this.engine.oneShot<Report>(args);
    }
    const tokenAdapter = { onCancel: (cb: () => void) => token.onCancellationRequested(cb) };
    return this.engine.request<Report>(req.scan ? "scan" : "check", params, tokenAdapter);
  }

  apply(req: CheckRequest, report: Report): void {
    const scope = req.folder.uri.toString();
    this.store.set(scope, report);
    const mode = this.config(req.folder.uri).get<"off" | "openFiles" | "workspace">("importDiagnostics", "openFiles");
    this.diagnostics.publish(report, scope + (req.scan ? "#scan" : ""), mode);
    this.statusBar.update(report);
    this.view.update(report);
    this.maybeNotify(req, report);
    if (!this.python.available && !this.notifiedLimited) {
      this.notifiedLimited = true;
      this.log.info("EL180: Python extension not installed — limited context detection");
    }
  }

  private notifiedLimited = false;

  private maybeNotify(req: CheckRequest, report: Report): void {
    const setting = this.config(req.folder.uri).get<string>("notifications", "smart");
    if (setting !== "smart") return;
    const muted = this.context.workspaceState.get<boolean>("envlens.muted", false);
    const problems = report.findings.filter((f) => !f.suppressed && f.severity !== "info");
    if (muted || !problems.length || !this.throttle.allow(req.folder.uri.toString())) return;
    const top = problems[0];
    const show = vscode.l10n.t("Show report");
    const never = vscode.l10n.t("Don't show again for this workspace");
    void vscode.window.showWarningMessage(`EnvLens: ${top.title}`, show, never).then((choice) => {
      if (choice === show) void vscode.commands.executeCommand("envlens.showReport");
      if (choice === never) void this.context.workspaceState.update("envlens.muted", true);
    });
  }

  folderFor(uri: vscode.Uri | undefined): vscode.WorkspaceFolder | undefined {
    if (uri) {
      const folder = vscode.workspace.getWorkspaceFolder(uri);
      if (folder) return folder;
    }
    return vscode.workspace.workspaceFolders?.[0];
  }

  isManifest(uri: vscode.Uri): boolean {
    const name = path.basename(uri.fsPath).toLowerCase();
    return /^(pyproject\.toml|setup\.cfg|pipfile|environment\.ya?ml|uv\.lock|poetry\.lock|pdm\.lock|pixi\.toml|requirements.*\.txt|\.python-version|envlens\.toml)$/.test(name)
      || uri.fsPath.replace(/\\/g, "/").endsWith(".vscode/launch.json");
  }

  dispose(): void {
    for (const t of this.timers.values()) clearTimeout(t);
    for (const c of this.inflight.values()) c.cancel();
    this.engine?.dispose();
  }
}
