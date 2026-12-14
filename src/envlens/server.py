"""``envlens serve --stdio``: JSON-RPC 2.0 over stdio with Content-Length framing (§8.3).

Methods: initialize, check, scan, planFix, applyFix (streams ``$/progress``),
explain, kernels, demo, redact, shutdown, exit; notification ``$/cancelRequest``.
Every result includes ``run_id``. Requests run on worker threads so cancel
messages are processed while a check is running (FR-VSC-014).
"""

from __future__ import annotations

import io
import json
import logging
import sys
import threading
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, BinaryIO, Callable, Dict, List, Optional, Set

from . import engine as engine_mod
from ._version import PROTOCOL_VERSION, REPORT_SCHEMA, __version__
from .catalog import load_data
from .config import load_config
from .demo import demo_report
from .discovery import find_project_root, list_kernelspecs
from .explain import explain
from .fix.executor import Executor
from .models import Report
from .report import Redactor

log = logging.getLogger("envlens.server")

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603
REQUEST_CANCELLED = -32800
MAX_MESSAGE = 64 * 1024 * 1024
MAX_REPORTS = 32


def read_message(stream: BinaryIO) -> Optional[Dict[str, Any]]:
    headers: Dict[str, str] = {}
    while True:
        line = stream.readline()
        if not line:
            return None
        line = line.rstrip(b"\r\n")
        if not line:
            break
        name, _, value = line.decode("ascii", "replace").partition(":")
        headers[name.strip().lower()] = value.strip()
    length = int(headers.get("content-length", "0"))
    if length <= 0 or length > MAX_MESSAGE:
        raise ValueError("invalid Content-Length %d" % length)
    body = stream.read(length)
    return json.loads(body.decode("utf-8"))  # type: ignore[no-any-return]


def encode_message(payload: Dict[str, Any]) -> bytes:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return b"Content-Length: %d\r\n\r\n" % len(body) + body


class Server:
    def __init__(self, reader: BinaryIO, writer: BinaryIO, workers: int = 4) -> None:
        self.reader = reader
        self.writer = writer
        self.write_lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="envlens-rpc")
        self.cancelled: Set[Any] = set()
        self.reports: Dict[str, Report] = {}
        self.report_order: List[str] = []
        self.running = True
        self.initialized = False
        self.methods: Dict[str, Callable[[Dict[str, Any], Callable[[], bool]], Any]] = {
            "initialize": self.m_initialize,
            "check": self.m_check,
            "scan": self.m_scan,
            "planFix": self.m_plan_fix,
            "applyFix": self.m_apply_fix,
            "explain": self.m_explain,
            "kernels": self.m_kernels,
            "demo": self.m_demo,
            "redact": self.m_redact,
            "shutdown": self.m_shutdown,
        }

    # -- transport -----------------------------------------------------------------------
    def send(self, payload: Dict[str, Any]) -> None:
        data = encode_message(payload)
        with self.write_lock:
            self.writer.write(data)
            self.writer.flush()

    def notify(self, method: str, params: Dict[str, Any]) -> None:
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def serve(self) -> int:
        while self.running:
            try:
                message = read_message(self.reader)
            except (ValueError, UnicodeDecodeError) as exc:
                self.send({"jsonrpc": "2.0", "id": None, "error": {"code": PARSE_ERROR, "message": str(exc)}})
                continue
            if message is None:
                break
            self.dispatch(message)
        self.pool.shutdown(wait=True)
        return 0

    def dispatch(self, message: Dict[str, Any]) -> None:
        method = message.get("method")
        msg_id = message.get("id")
        params = message.get("params") or {}
        if method == "$/cancelRequest":
            self.cancelled.add(params.get("id"))
            return
        if method == "exit":
            self.running = False
            return
        if not isinstance(method, str) or method not in self.methods:
            if msg_id is not None:
                self.send(
                    {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "error": {"code": METHOD_NOT_FOUND, "message": "unknown method %r" % method},
                    }
                )
            return
        if method in ("initialize", "shutdown"):
            self._run(msg_id, method, params)
        else:
            self.pool.submit(self._run, msg_id, method, params)

    def _run(self, msg_id: Any, method: str, params: Dict[str, Any]) -> None:
        def is_cancelled() -> bool:
            return msg_id in self.cancelled

        try:
            result = self.methods[method](params, is_cancelled)
            if msg_id is not None:
                self.send({"jsonrpc": "2.0", "id": msg_id, "result": result})
        except engine_mod.CancelledError:
            self.send({"jsonrpc": "2.0", "id": msg_id, "error": {"code": REQUEST_CANCELLED, "message": "cancelled"}})
        except (KeyError, TypeError, ValueError) as exc:
            self.send({"jsonrpc": "2.0", "id": msg_id, "error": {"code": INVALID_PARAMS, "message": str(exc)}})
        except Exception as exc:  # noqa: BLE001 - EL999 as data, server keeps running
            log.error("internal error: %s", traceback.format_exc())
            self.send(
                {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {
                        "code": INTERNAL_ERROR,
                        "message": "EL999: %s" % exc,
                        "data": {"id": "EL999", "run_id": uuid.uuid4().hex[:12]},
                    },
                }
            )
        finally:
            self.cancelled.discard(msg_id)

    def _remember(self, report: Report) -> None:
        self.reports[report.run_id] = report
        self.report_order.append(report.run_id)
        while len(self.report_order) > MAX_REPORTS:
            self.reports.pop(self.report_order.pop(0), None)

    # -- methods --------------------------------------------------------------------------
    def m_initialize(self, params: Dict[str, Any], _: Callable[[], bool]) -> Dict[str, Any]:
        client = str(params.get("protocolVersion", PROTOCOL_VERSION))
        self.initialized = True
        return {
            "protocolVersion": PROTOCOL_VERSION,
            "engineVersion": __version__,
            "rulepackVersion": load_data("rulepack.json")["version"],
            "reportSchema": REPORT_SCHEMA,
            "compatible": client.split(".")[0] == PROTOCOL_VERSION.split(".")[0],
            "run_id": uuid.uuid4().hex[:12],
        }

    def _options(
        self, params: Dict[str, Any], is_cancelled: Callable[[], bool], scan: bool
    ) -> engine_mod.EngineOptions:
        return engine_mod.EngineOptions(
            pythons=list(params.get("pythons") or []),
            static=bool(params.get("static", False)),
            deep=params.get("deep"),
            timeout=params.get("timeout"),
            scan=scan,
            hints={k: v for k, v in (params.get("contexts") or {}).items() if isinstance(v, str)},
            editor=True,
            use_cache=bool(params.get("cache", True)),
            is_cancelled=is_cancelled,
            include_kernelspecs=bool(params.get("kernelspecs", False)),
            remote_kernel=str(params.get("remoteKernel") or ""),
        )

    def _check(self, params: Dict[str, Any], is_cancelled: Callable[[], bool], scan: bool) -> Dict[str, Any]:
        path = str(params["path"])
        root = find_project_root(path)
        config = load_config(root, editor_settings=params.get("settings") or None, strict=False)
        report = engine_mod.Engine(path, self._options(params, is_cancelled, scan), config).run()
        self._remember(report)
        result = report.to_dict()
        result["fail_on"] = config.fail_on
        return result

    def m_check(self, params: Dict[str, Any], is_cancelled: Callable[[], bool]) -> Dict[str, Any]:
        return self._check(params, is_cancelled, scan=False)

    def m_scan(self, params: Dict[str, Any], is_cancelled: Callable[[], bool]) -> Dict[str, Any]:
        return self._check(params, is_cancelled, scan=True)

    def _plan(self, params: Dict[str, Any]) -> Any:
        report = self.reports[str(params["run_id"])]
        plan = report.plan(str(params["plan_ref"]))
        if plan is None:
            raise KeyError("unknown plan %s" % params["plan_ref"])
        return report, plan

    def m_plan_fix(self, params: Dict[str, Any], _: Callable[[], bool]) -> Dict[str, Any]:
        report, plan = self._plan(params)
        return {"run_id": report.run_id, "plan": plan.to_dict()}

    def m_apply_fix(self, params: Dict[str, Any], is_cancelled: Callable[[], bool]) -> Dict[str, Any]:
        if params.get("confirmed") is not True:  # FR-FIX-005: explicit confirmation only
            return {
                "run_id": params.get("run_id"),
                "status": "aborted",
                "finding_id": "EL932",
                "message": "applyFix requires confirmed: true",
            }
        report, plan = self._plan(params)
        token = params.get("progressToken") or uuid.uuid4().hex[:8]

        def progress(event: str, data: Dict[str, object]) -> None:
            self.notify("$/progress", {"token": token, "run_id": report.run_id, "event": event, "data": data})

        interps = {i.ref: i for i in report.interpreters}
        outcome = Executor(progress=progress, is_cancelled=is_cancelled).run(
            plan, interps.get(plan.target_interpreter_ref or ""), interps
        )
        result = outcome.to_dict()
        result["run_id"] = report.run_id
        result["requires_restart"] = plan.requires_restart
        return result

    def m_explain(self, params: Dict[str, Any], _: Callable[[], bool]) -> Dict[str, Any]:
        return {"run_id": uuid.uuid4().hex[:12], "id": params["id"], "text": explain(str(params["id"])) or ""}

    def m_kernels(self, params: Dict[str, Any], _: Callable[[], bool]) -> Dict[str, Any]:
        return {
            "run_id": uuid.uuid4().hex[:12],
            "kernelspecs": [k.to_dict() for k in list_kernelspecs(params.get("prefixes") or [])],
        }

    def m_demo(self, params: Dict[str, Any], _: Callable[[], bool]) -> Dict[str, Any]:
        return demo_report(str(params.get("scenario", "phantom-venv"))).to_dict()

    def m_redact(self, params: Dict[str, Any], _: Callable[[], bool]) -> Dict[str, Any]:
        report = self.reports[str(params["run_id"])]
        return {"run_id": report.run_id, "text": Redactor().json(report.to_dict())}

    def m_shutdown(self, params: Dict[str, Any], _: Callable[[], bool]) -> Dict[str, Any]:
        return {"run_id": uuid.uuid4().hex[:12]}


def serve_stdio() -> int:
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    # Nothing else may write to stdout: route stray prints to stderr.
    sys.stdout = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", line_buffering=True)
    return Server(stdin, stdout).serve()
