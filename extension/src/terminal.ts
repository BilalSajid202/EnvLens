import * as vscode from "vscode";
import type { FixPlan } from "./types";
import { ShellKind, isInstallCommand, shellKind } from "./util";

/** FR-VSC-009: run a plan's shell-rendered commands in an "EnvLens" terminal. */
export class TerminalRunner implements vscode.Disposable {
  private terminal: vscode.Terminal | undefined;
  private disposables: vscode.Disposable[] = [];
  private readonly installEmitter = new vscode.EventEmitter<void>();
  /** Fires when a pip/uv/conda/poetry install finishes in any terminal (terminalInstall trigger). */
  readonly onDidFinishInstall = this.installEmitter.event;

  constructor() {
    this.disposables.push(vscode.window.onDidCloseTerminal((t) => t === this.terminal && (this.terminal = undefined)));
    const onEnd = (vscode.window as unknown as { onDidEndTerminalShellExecution?: vscode.Event<{ execution: { commandLine: { value: string } }; exitCode: number | undefined }> })
      .onDidEndTerminalShellExecution;
    if (onEnd) {
      this.disposables.push(
        onEnd((e) => {
          if (isInstallCommand(e.execution.commandLine.value)) this.installEmitter.fire();
        }),
      );
    }
  }

  get shell(): ShellKind {
    const configured = (vscode.env as { shell?: string }).shell;
    return shellKind(configured);
  }

  private get(): vscode.Terminal {
    if (!this.terminal) this.terminal = vscode.window.createTerminal({ name: "EnvLens" });
    return this.terminal;
  }

  /** Returns true if shell integration reported success, false on failure, undefined if unknown. */
  async run(plan: FixPlan): Promise<boolean | undefined> {
    const terminal = this.get();
    terminal.show(true);
    const shell = this.shell;
    const commands = plan.steps.map((s) => s.shell_rendered?.[shell]).filter((c): c is string => !!c && c.length > 0);
    if (!commands.length) return undefined;
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const integration: any = (terminal as any).shellIntegration;
    if (integration?.executeCommand) {
      for (const cmd of commands) {
        const execution = integration.executeCommand(cmd);
        const exitCode = await new Promise<number | undefined>((resolve) => {
          const onEnd = (vscode.window as any).onDidEndTerminalShellExecution as vscode.Event<any>;
          const sub = onEnd((e: any) => {
            if (e.execution === execution) {
              sub.dispose();
              resolve(e.exitCode);
            }
          });
          setTimeout(() => {
            sub.dispose();
            resolve(undefined);
          }, 30 * 60 * 1000);
        });
        if (exitCode !== 0) return exitCode === undefined ? undefined : false;
      }
      return true;
    }
    // No shell integration: send the pre-quoted strings only (never interpolate data here).
    for (const cmd of commands) terminal.sendText(cmd, true);
    return undefined;
  }

  dispose(): void {
    this.installEmitter.dispose();
    this.disposables.forEach((d) => d.dispose());
    this.terminal?.dispose();
  }
}
