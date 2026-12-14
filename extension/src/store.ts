import type { Report } from "./types";

/** Latest report per workspace folder plus a bounded history for plan lookup by run id. */
export class ReportStore {
  private latest = new Map<string, Report>();
  private byRun = new Map<string, Report>();
  private order: string[] = [];
  lastFolder: string | undefined;

  set(folder: string, report: Report): void {
    this.latest.set(folder, report);
    this.lastFolder = folder;
    this.byRun.set(report.run_id, report);
    this.order.push(report.run_id);
    while (this.order.length > 30) this.byRun.delete(this.order.shift()!);
  }

  get(folder: string | undefined): Report | undefined {
    return folder ? this.latest.get(folder) : undefined;
  }

  current(): Report | undefined {
    return this.get(this.lastFolder);
  }

  byRunId(runId: string): Report | undefined {
    return this.byRun.get(runId);
  }

  all(): Report[] {
    return [...this.latest.values()];
  }
}
