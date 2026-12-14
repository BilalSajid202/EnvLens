# Engine protocol (`envlens serve --stdio`)

JSON-RPC 2.0 over stdio, each message framed as `Content-Length: N\r\n\r\n<N bytes of UTF-8 JSON>`.
Nothing else is written to stdout. Logs go to stderr. Protocol version: **1.0**. Every result carries
a `run_id`.

| Method | Params | Result |
|---|---|---|
| `initialize` | `{protocolVersion}` | `{protocolVersion, engineVersion, rulepackVersion, reportSchema, compatible}`; the client restarts the bundled engine if `compatible` is false (X-44) |
| `check` | `{path, contexts?: {"RC-RUN": path, "RC-NB": path, "RC-TEST": path, "RC-TERM": path}, pythons?, static?, deep?, timeout?, cache?, settings?, kernelspecs?, remoteKernel?}` | `report.v1` + `fail_on` |
| `scan` | same as `check` | `report.v1` for the whole project |
| `planFix` | `{run_id, plan_ref}` | `{plan}` |
| `applyFix` | `{run_id, plan_ref, confirmed: true, progressToken?}` | fix outcome; streams `$/progress` notifications `{token, event: snapshot|step|output|step-done, data}`. Without `confirmed: true` it returns `EL932` and changes nothing |
| `explain` | `{id}` | `{text}` |
| `kernels` | `{prefixes?}` | `{kernelspecs}` |
| `demo` | `{scenario}` | simulated `report.v1` |
| `redact` | `{run_id}` | `{text}` |
| `shutdown` / `exit` | — | — |
| `$/cancelRequest` (notification) | `{id}` | the cancelled request fails with code `-32800` |

Requests run on worker threads, so cancellation is handled while a check runs. Error codes:
`-32700` parse, `-32601` unknown method, `-32602` bad params (unknown `run_id`/`plan_ref`), `-32603`
internal (`data.id = "EL999"`), `-32800` cancelled.

The server keeps the last 32 reports so that `planFix`/`applyFix` can look up plans by
`run_id` + `plan_ref`. The webview and quick fixes only ever send these IDs, never commands.
