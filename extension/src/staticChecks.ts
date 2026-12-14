// TypeScript-only checks used when no Python can run the engine, or in Restricted Mode
// (FR-VSC-010, FR-VSC-020). They only read files — never start a process.
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { isStoreStub } from "./engine/hostPython";
import type { Finding, Report } from "./types";

function finding(id: string, severity: Finding["severity"], title: string, explain: string, evidence: string[], file?: string): Finding {
  return {
    id, rule_id: id, severity, confidence: "certain", title, explain, sign: "", evidence,
    location: file ? { file, line: 1, column: 0, end_line: 1, end_column: 0 } : null,
    contexts: [], interpreter_ref: null, fix_plan_ref: null, alternative_plan_refs: [],
    suppressed: false, source: "extension", data: {},
  };
}

function readPyvenvHome(prefix: string): string | undefined {
  try {
    const text = fs.readFileSync(path.join(prefix, "pyvenv.cfg"), "utf8");
    const m = /^\s*home\s*=\s*(.+)$/im.exec(text);
    return m?.[1].trim();
  } catch {
    return undefined;
  }
}

function jupyterKernelDirs(): string[] {
  const home = os.homedir();
  const dirs: string[] = [];
  if (process.platform === "win32") dirs.push(path.join(process.env.APPDATA ?? path.join(home, "AppData", "Roaming"), "jupyter", "kernels"));
  else if (process.platform === "darwin") dirs.push(path.join(home, "Library", "Jupyter", "kernels"));
  else dirs.push(path.join(process.env.XDG_DATA_HOME ?? path.join(home, ".local", "share"), "jupyter", "kernels"));
  return dirs;
}

export function runStaticChecks(root: string, noPython: boolean, candidates: string[]): Finding[] {
  const out: Finding[] = [];
  if (noPython) {
    const guidance =
      process.platform === "win32"
        ? "Install Python from python.org and tick 'Add python.exe to PATH', or run: winget install Python.Python.3.12"
        : process.platform === "darwin"
          ? "Install Python from python.org or with Homebrew: brew install python"
          : "Install Python with your package manager, e.g. sudo apt install python3 python3-venv";
    out.push(finding("EL001", "error", "No Python interpreter was found on this computer.", guidance, []));
  }
  for (const c of candidates) {
    if (isStoreStub(c)) {
      out.push(finding("EL012", "warning", "This 'python' only opens the Microsoft Store; it is not a real Python.",
        "Install Python, or turn off the App Execution Aliases for python.exe.", [c]));
    }
  }
  for (const name of [".venv", "venv", "env", ".env"]) {
    const prefix = path.join(root, name);
    const home = readPyvenvHome(prefix);
    if (home !== undefined && !fs.existsSync(home)) {
      out.push(finding("EL010", "error", "The Python this environment points to was deleted or moved.",
        "Recreate the environment; venvs cannot be repaired in place.", [`pyvenv.cfg home = ${home}`],
        path.join(prefix, "pyvenv.cfg")));
    }
  }
  for (const dir of jupyterKernelDirs()) {
    let entries: string[] = [];
    try {
      entries = fs.readdirSync(dir);
    } catch {
      continue;
    }
    for (const entry of entries) {
      const kernelJson = path.join(dir, entry, "kernel.json");
      try {
        const spec = JSON.parse(fs.readFileSync(kernelJson, "utf8")) as { argv?: string[]; display_name?: string };
        const exe = spec.argv?.[0];
        if (exe && path.isAbsolute(exe) && !fs.existsSync(exe)) {
          out.push(finding("EL103", "warning", `Kernel '${spec.display_name ?? entry}' points to a Python that no longer exists.`,
            "Remove the stale kernelspec.", [`argv[0]: ${exe}`], kernelJson));
        }
      } catch {
        /* unreadable spec: ignore */
      }
    }
  }
  return out;
}

export function staticReport(root: string, findings: Finding[], reason: string): Report {
  const summary = { error: 0, warning: 0, info: 0 };
  for (const f of findings) summary[f.severity]++;
  return {
    schema: "envlens.report/1", engine_version: "extension", rulepack_version: "", run_id: `ts-${Date.now()}`,
    mode: "limited", simulated: false, root, project_name: path.basename(root), summary, contexts: [],
    interpreters: [], findings, fix_plans: [], errors: [{ id: "EL180", message: reason, detail: "" }], timings: {},
    analysis: { limited_reason: reason },
  };
}
