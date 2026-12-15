// Opt-in telemetry (FR-VSC-021, R2). Sends only when ALL of these hold:
//   1. VS Code telemetry is enabled (vscode.env.isTelemetryEnabled — enforced by TelemetryLogger),
//   2. envlens.telemetry.enabled is true (default false),
//   3. envlens.telemetry.endpoint is an https:// URL (default empty: nowhere to send).
// Error telemetry is never sent (error messages can contain paths).
import * as https from "node:https";
import * as vscode from "vscode";
import { TelemetryEvent, Versions } from "./telemetryPayload";

export class Telemetry implements vscode.Disposable {
  private readonly logger: vscode.TelemetryLogger;

  constructor(private readonly versions: Versions) {
    this.logger = vscode.env.createTelemetryLogger(
      {
        sendEventData: (eventName, data) => this.post(eventName, data ?? {}),
        sendErrorData: () => undefined,
      },
      { ignoreBuiltInCommonProperties: true, ignoreUnhandledErrors: true },
    );
  }

  get versionsInfo(): Versions {
    return this.versions;
  }

  private endpoint(): URL | undefined {
    const config = vscode.workspace.getConfiguration("envlens");
    if (!config.get<boolean>("telemetry.enabled", false)) return undefined;
    try {
      const url = new URL(config.get<string>("telemetry.endpoint", ""));
      return url.protocol === "https:" ? url : undefined;
    } catch {
      return undefined;
    }
  }

  /** True only when an event would actually leave the machine. */
  get active(): boolean {
    return this.logger.isUsageEnabled && this.endpoint() !== undefined;
  }

  send(eventName: "check" | "fix", event: TelemetryEvent): void {
    if (!this.active) return;
    this.logger.logUsage(eventName, event);
  }

  private post(eventName: string, data: Record<string, unknown>): void {
    const url = this.endpoint();
    if (!url) return;
    const body = JSON.stringify({ schema: "envlens.telemetry/1", event: eventName.replace(/^.*\//, ""), data });
    const req = https.request(url, {
      method: "POST",
      timeout: 5000,
      headers: { "content-type": "application/json", "content-length": Buffer.byteLength(body) },
    });
    req.on("error", () => undefined); // telemetry must never affect the user
    req.on("timeout", () => req.destroy());
    req.end(body);
  }

  dispose(): void {
    this.logger.dispose();
  }
}
