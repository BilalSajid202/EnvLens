import * as vscode from "vscode";
import { redact } from "./util";

const LEVELS = { error: 0, warn: 1, info: 2, debug: 3 } as const;
type Level = keyof typeof LEVELS;

/** "EnvLens" output channel; paths redacted unless envlens.log.showPaths (FR-VSC-015). */
export class Log implements vscode.Disposable {
  readonly channel = vscode.window.createOutputChannel("EnvLens");

  private get level(): Level {
    return vscode.workspace.getConfiguration("envlens").get<Level>("log.level", "warn");
  }

  private get showPaths(): boolean {
    return vscode.workspace.getConfiguration("envlens").get<boolean>("log.showPaths", false);
  }

  private write(level: Level, message: string): void {
    if (LEVELS[level] > LEVELS[this.level]) return;
    const text = this.showPaths ? message : redact(message);
    this.channel.appendLine(`[${new Date().toISOString()}] [${level}] ${text}`);
  }

  error(message: string): void {
    this.write("error", message);
  }
  warn(message: string): void {
    this.write("warn", message);
  }
  info(message: string): void {
    this.write("info", message);
  }
  debug(message: string): void {
    this.write("debug", message);
  }
  show(): void {
    this.channel.show(true);
  }
  dispose(): void {
    this.channel.dispose();
  }
}
