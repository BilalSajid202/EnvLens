// Content-Length framing for JSON-RPC 2.0 over stdio (§8.3). Pure: no vscode import.

export interface RpcMessage {
  jsonrpc: "2.0";
  id?: number | string | null;
  method?: string;
  params?: unknown;
  result?: unknown;
  error?: { code: number; message: string; data?: unknown };
}

export function encode(message: RpcMessage): Buffer {
  const body = Buffer.from(JSON.stringify(message), "utf8");
  return Buffer.concat([Buffer.from(`Content-Length: ${body.length}\r\n\r\n`, "ascii"), body]);
}

/** Incremental decoder: feed chunks, get complete messages. */
export class Decoder {
  private buffer: Buffer = Buffer.alloc(0);
  private static readonly MAX = 64 * 1024 * 1024;

  push(chunk: Buffer): RpcMessage[] {
    this.buffer = Buffer.concat([this.buffer, chunk]);
    const out: RpcMessage[] = [];
    for (;;) {
      const headerEnd = this.buffer.indexOf("\r\n\r\n");
      if (headerEnd < 0) break;
      const header = this.buffer.subarray(0, headerEnd).toString("ascii");
      const match = /content-length:\s*(\d+)/i.exec(header);
      if (!match) {
        // Unrecoverable framing error: drop the header and continue.
        this.buffer = this.buffer.subarray(headerEnd + 4);
        continue;
      }
      const length = Number(match[1]);
      if (length > Decoder.MAX) throw new Error(`message too large: ${length}`);
      const start = headerEnd + 4;
      if (this.buffer.length < start + length) break;
      const body = this.buffer.subarray(start, start + length).toString("utf8");
      this.buffer = this.buffer.subarray(start + length);
      out.push(JSON.parse(body) as RpcMessage);
    }
    return out;
  }
}

/** Restart policy (FR-VSC-013): 1 s, 2 s, 4 s … max 60 s; at most 5 restarts per 10 minutes. */
export class Backoff {
  private restarts: number[] = [];
  constructor(
    private readonly maxRestarts = 5,
    private readonly windowMs = 10 * 60 * 1000,
    private readonly maxDelayMs = 60_000,
  ) {}

  /** Returns the delay before the next restart, or undefined if the budget is spent. */
  next(now = Date.now()): number | undefined {
    this.restarts = this.restarts.filter((t) => now - t < this.windowMs);
    if (this.restarts.length >= this.maxRestarts) return undefined;
    const delay = Math.min(1000 * 2 ** this.restarts.length, this.maxDelayMs);
    this.restarts.push(now);
    return delay;
  }

  reset(): void {
    this.restarts = [];
  }
}

/** Sequence numbers so stale results never overwrite newer ones (FR-VSC-014, X-30). */
export class Sequencer {
  private latest = new Map<string, number>();
  private counter = 0;

  begin(key: string): number {
    const seq = ++this.counter;
    this.latest.set(key, seq);
    return seq;
  }

  isLatest(key: string, seq: number): boolean {
    return this.latest.get(key) === seq;
  }
}
