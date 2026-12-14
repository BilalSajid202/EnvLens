// Long-lived engine process (FR-VSC-013/014): `python -I envlens_launcher.py serve --stdio`.
import { ChildProcess, execFile, spawn } from "node:child_process";
import * as os from "node:os";
import { Backoff, Decoder, RpcMessage, encode } from "./jsonrpc";

export const PROTOCOL_VERSION = "1.0";

export interface ClientLogger {
  info(m: string): void;
  warn(m: string): void;
  error(m: string): void;
  debug(m: string): void;
}

interface Pending {
  resolve: (v: unknown) => void;
  reject: (e: Error) => void;
  method: string;
}

export class RpcError extends Error {
  constructor(
    readonly code: number,
    message: string,
  ) {
    super(message);
  }
}

export type EngineState = "starting" | "running" | "restarting" | "fallback" | "stopped";

export class EngineClient {
  private proc: ChildProcess | undefined;
  private decoder = new Decoder();
  private pending = new Map<number, Pending>();
  private nextId = 1;
  private backoff = new Backoff();
  private restartTimer: NodeJS.Timeout | undefined;
  private disposed = false;
  state: EngineState = "stopped";
  onProgress: ((params: unknown) => void) | undefined;
  onStateChange: ((state: EngineState) => void) | undefined;

  constructor(
    private python: string,
    private readonly launcher: string,
    private readonly log: ClientLogger,
  ) {}

  /** [host python, launcher] — used to run CLI commands such as `init` in a terminal. */
  get commandPrefix(): [string, string] {
    return [this.python, this.launcher];
  }

  setPython(python: string): void {
    this.python = python;
  }

  private setState(state: EngineState): void {
    this.state = state;
    this.onStateChange?.(state);
  }

  async start(): Promise<void> {
    if (this.disposed) return;
    this.setState("starting");
    this.decoder = new Decoder();
    const proc = spawn(this.python, ["-I", this.launcher, "serve", "--stdio"], {
      stdio: ["pipe", "pipe", "pipe"],
      windowsHide: true,
      cwd: os.tmpdir(),
      env: { ...process.env, PYTHONIOENCODING: "utf-8" },
    });
    this.proc = proc;
    proc.stdout?.on("data", (chunk: Buffer) => {
      try {
        for (const msg of this.decoder.push(chunk)) this.handle(msg);
      } catch (e) {
        this.log.error(`engine framing error: ${String(e)}`);
      }
    });
    proc.stderr?.on("data", (chunk: Buffer) => this.log.debug(`engine: ${chunk.toString("utf8").trimEnd()}`));
    proc.on("exit", (code, signal) => this.onExit(proc, code, signal));
    proc.on("error", (err) => this.log.error(`engine spawn failed: ${err.message}`));
    const init = (await this.request("initialize", { protocolVersion: PROTOCOL_VERSION })) as {
      compatible: boolean;
      engineVersion: string;
    };
    if (!init.compatible) {
      // X-44: version mismatch → restart transparently with the bundled engine.
      this.log.warn(`engine protocol mismatch (engine ${init.engineVersion}); restarting`);
      this.kill();
      throw new Error("protocol mismatch");
    }
    this.backoff.reset();
    this.setState("running");
    this.log.info(`engine ${init.engineVersion} running on ${this.python}`);
  }

  private onExit(proc: ChildProcess, code: number | null, signal: string | null): void {
    if (proc !== this.proc) return;
    this.proc = undefined;
    for (const [, p] of this.pending) p.reject(new Error(`engine exited (${code ?? signal})`));
    this.pending.clear();
    if (this.disposed) return;
    const delay = this.backoff.next();
    if (delay === undefined) {
      this.log.error("engine keeps crashing; falling back to one-shot CLI calls (X-37)");
      this.setState("fallback");
      return;
    }
    this.log.warn(`engine exited (${code ?? signal}); restarting in ${delay} ms`);
    this.setState("restarting");
    this.restartTimer = setTimeout(() => {
      this.start().catch((e) => this.log.error(`engine restart failed: ${String(e)}`));
    }, delay);
  }

  private handle(msg: RpcMessage): void {
    if (msg.method === "$/progress") {
      this.onProgress?.(msg.params);
      return;
    }
    if (typeof msg.id !== "number") return;
    const pending = this.pending.get(msg.id);
    if (!pending) return;
    this.pending.delete(msg.id);
    if (msg.error) pending.reject(new RpcError(msg.error.code, msg.error.message));
    else pending.resolve(msg.result);
  }

  request<T = unknown>(method: string, params: unknown, token?: { onCancel(cb: () => void): void }): Promise<T> {
    const proc = this.proc;
    if (!proc || !proc.stdin) return Promise.reject(new Error("engine not running"));
    const id = this.nextId++;
    const promise = new Promise<T>((resolve, reject) => {
      this.pending.set(id, { resolve: resolve as (v: unknown) => void, reject, method });
    });
    token?.onCancel(() => {
      if (this.pending.has(id)) this.notify("$/cancelRequest", { id });
    });
    proc.stdin.write(encode({ jsonrpc: "2.0", id, method, params }));
    return promise;
  }

  notify(method: string, params: unknown): void {
    this.proc?.stdin?.write(encode({ jsonrpc: "2.0", method, params }));
  }

  /** Fallback path: run one CLI command and parse JSON from stdout. */
  oneShot<T>(args: string[], timeoutMs = 120_000): Promise<T> {
    return new Promise((resolve, reject) => {
      execFile(
        this.python,
        ["-I", this.launcher, ...args, "--format", "json", "--no-color"],
        { timeout: timeoutMs, windowsHide: true, maxBuffer: 64 * 1024 * 1024, cwd: os.tmpdir() },
        (err, stdout) => {
          // Exit code 1 just means "findings present".
          if (err && !stdout) return reject(err);
          try {
            resolve(JSON.parse(stdout) as T);
          } catch (e) {
            reject(e as Error);
          }
        },
      );
    });
  }

  private kill(): void {
    const proc = this.proc;
    this.proc = undefined;
    if (proc) {
      try {
        proc.stdin?.write(encode({ jsonrpc: "2.0", method: "exit" }));
      } catch {
        /* ignore */
      }
      setTimeout(() => proc.kill(), 1000);
    }
  }

  async restart(): Promise<void> {
    this.backoff.reset();
    if (this.restartTimer) clearTimeout(this.restartTimer);
    this.kill();
    await this.start();
  }

  dispose(): void {
    this.disposed = true;
    if (this.restartTimer) clearTimeout(this.restartTimer);
    this.kill();
    this.setState("stopped");
  }
}
