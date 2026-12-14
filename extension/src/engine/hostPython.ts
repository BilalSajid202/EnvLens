// Choose the host interpreter that runs the EnvLens engine (§3.2 #1).
import { execFile } from "node:child_process";
import * as fs from "node:fs";
import * as path from "node:path";

export interface HostCandidate {
  path: string;
  source: string;
}

function runVersion(python: string, timeoutMs = 5000): Promise<[number, number] | undefined> {
  return new Promise((resolve) => {
    // Argument array, no shell (NFR-SEC-002).
    execFile(
      python,
      ["-I", "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
      { timeout: timeoutMs, windowsHide: true },
      (err, stdout) => {
        if (err) return resolve(undefined);
        const m = /^(\d+)\.(\d+)/.exec(stdout.trim());
        resolve(m ? [Number(m[1]), Number(m[2])] : undefined);
      },
    );
  });
}

export function isStoreStub(p: string): boolean {
  const norm = p.replace(/\//g, "\\").toLowerCase();
  if (!norm.includes("\\microsoft\\windowsapps\\")) return false;
  const parent = path.dirname(p);
  if (path.basename(parent).toLowerCase() !== "windowsapps") return false;
  try {
    return !fs.readdirSync(parent).some((s) => s.toLowerCase().startsWith("pythonsoftwarefoundation.python"));
  } catch {
    return true;
  }
}

function onPath(names: string[]): HostCandidate[] {
  const out: HostCandidate[] = [];
  const exts = process.platform === "win32" ? [".exe"] : [""];
  for (const dir of (process.env.PATH ?? "").split(path.delimiter)) {
    for (const name of names) {
      for (const ext of exts) {
        const candidate = path.join(dir, name + ext);
        try {
          if (fs.statSync(candidate).isFile() && !isStoreStub(candidate)) out.push({ path: candidate, source: "PATH" });
        } catch {
          /* not here */
        }
      }
    }
  }
  return out;
}

/** First healthy Python >= 3.8: setting override → target interpreters → PATH. */
export async function chooseHostPython(override: string, targets: string[]): Promise<HostCandidate | undefined> {
  const candidates: HostCandidate[] = [];
  if (override) candidates.push({ path: override, source: "envlens.engine.pythonPath" });
  for (const t of targets) candidates.push({ path: t, source: "target interpreter" });
  candidates.push(...onPath(process.platform === "win32" ? ["python", "py"] : ["python3", "python"]));
  const seen = new Set<string>();
  for (const c of candidates) {
    if (!c.path || seen.has(c.path)) continue;
    seen.add(c.path);
    const version = await runVersion(c.path);
    if (version && (version[0] > 3 || (version[0] === 3 && version[1] >= 8))) return c;
  }
  return undefined;
}
