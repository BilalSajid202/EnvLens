import assert from "node:assert/strict";
import { test } from "node:test";
import { Backoff, Decoder, Sequencer, encode } from "../engine/jsonrpc";

test("encode/decode round trip across arbitrary chunk boundaries", () => {
  const messages = [
    { jsonrpc: "2.0" as const, id: 1, method: "check", params: { path: "C:\\work\\ünïcode & co" } },
    { jsonrpc: "2.0" as const, method: "$/progress", params: { n: 2 } },
  ];
  const wire = Buffer.concat(messages.map(encode));
  for (const size of [1, 3, 7, 64, wire.length]) {
    const decoder = new Decoder();
    const out = [];
    for (let i = 0; i < wire.length; i += size) out.push(...decoder.push(wire.subarray(i, i + size)));
    assert.deepEqual(out, messages);
  }
});

test("backoff doubles and stops after 5 restarts in 10 minutes", () => {
  const b = new Backoff();
  const delays = [0, 1, 2, 3, 4].map(() => b.next(1000));
  assert.deepEqual(delays, [1000, 2000, 4000, 8000, 16000]);
  assert.equal(b.next(1000), undefined);
  assert.equal(b.next(1000 + 11 * 60 * 1000), 1000);
});

test("sequencer only accepts the latest request per key", () => {
  const s = new Sequencer();
  const a = s.begin("nb");
  const b = s.begin("nb");
  assert.equal(s.isLatest("nb", a), false);
  assert.equal(s.isLatest("nb", b), true);
});
