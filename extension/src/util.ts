// Pure helpers (no vscode import) — unit-tested with node:test.
import * as os from "node:os";

/** Redact home dir, user name and URL credentials (FR-VSC-015, NFR-SEC-006). */
export function redact(text: string, home = os.homedir(), user = safeUser()): string {
  let out = text.replace(/([a-z][a-z0-9+.-]*:\/\/)[^/\s@:]+(?::[^/\s@]*)?@/gi, "$1<redacted>@");
  if (home && home.length > 3) {
    for (const variant of new Set([home, home.replace(/\\/g, "/")])) {
      out = out.split(variant).join("~");
    }
  }
  if (user && user.length > 1) {
    out = out.replace(new RegExp(`(?<![A-Za-z0-9])${escapeRegExp(user)}(?![A-Za-z0-9])`, "gi"), "<user>");
  }
  return out;
}

function safeUser(): string {
  try {
    return os.userInfo().username;
  } catch {
    return "";
  }
}

export function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** HTML-escape every engine string before it reaches the webview (FR-VSC-008). */
export function escapeHtml(value: unknown): string {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function nonce(): string {
  const chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789";
  let out = "";
  for (let i = 0; i < 32; i++) out += chars.charAt(Math.floor(Math.random() * chars.length));
  return out;
}

export type ShellKind = "pwsh" | "cmd" | "posix" | "fish";

/** Map a terminal's shell path to the renderer EnvLens should use (FR-VSC-009). */
export function shellKind(shellPath: string | undefined, platform = process.platform): ShellKind {
  const name = (shellPath ?? "").toLowerCase().split(/[\\/]/).pop() ?? "";
  if (name.includes("pwsh") || name.includes("powershell")) return "pwsh";
  if (name === "cmd.exe" || name === "cmd") return "cmd";
  if (name.includes("fish")) return "fish";
  if (name.includes("bash") || name.includes("zsh") || name === "sh" || name.includes("dash")) return "posix";
  return platform === "win32" ? "pwsh" : "posix";
}

/** Detect a completed install command in terminal output (FR-VSC-002 terminalInstall). */
export function isInstallCommand(commandLine: string): boolean {
  return /\b(pip3?|uv|conda|mamba|micromamba|poetry|pdm|pixi)\b.*\b(install|add|sync|remove|uninstall|update|upgrade)\b/i.test(
    commandLine,
  );
}

/** Notification throttle: at most one per window per key (FR-VSC-018). */
export class Throttle {
  private last = new Map<string, number>();
  constructor(private readonly windowMs = 10 * 60 * 1000) {}
  allow(key: string, now = Date.now()): boolean {
    const prev = this.last.get(key);
    if (prev !== undefined && now - prev < this.windowMs) return false;
    this.last.set(key, now);
    return true;
  }
}

export function debounce<T extends unknown[]>(fn: (...args: T) => void, ms: number): (...args: T) => void {
  let timer: NodeJS.Timeout | undefined;
  return (...args: T) => {
    if (timer) clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}

/** Quote an argv for a shell (mirror of envlens/fix/shells.py, used for locally built commands). */
export function renderForShell(argv: string[], shell: ShellKind): string {
  const posixSafe = /^[A-Za-z0-9_@+:,./-]+$/;
  const pwshSafe = /^[A-Za-z0-9_+:,./\\-]+$/;
  switch (shell) {
    case "posix":
      return argv.map((a) => (posixSafe.test(a) ? a : `'${a.replace(/'/g, "'\\''")}'`)).join(" ");
    case "fish":
      return argv.map((a) => (posixSafe.test(a) ? a : `'${a.replace(/\\/g, "\\\\").replace(/'/g, "\\'")}'`)).join(" ");
    case "pwsh":
      return "& " + argv.map((a, i) => (i > 0 && pwshSafe.test(a) ? a : `'${a.replace(/['\u2018\u2019\u201a\u201b]/g, (q) => q + q)}'`)).join(" ");
    case "cmd":
      return argv.map((a) => {
        if (a.includes('"')) throw new Error("cannot quote double quotes for cmd.exe");
        return pwshSafe.test(a) ? a : a.split(/([%!])/).map((p) => (p === "%" || p === "!" ? `^${p}` : p ? `"${p}"` : "")).join("");
      }).join(" ");
  }
}
