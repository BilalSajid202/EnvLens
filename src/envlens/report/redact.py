"""Redaction for shareable reports and logs (FR-REP-005, NFR-SEC-006, NFR-PRIV-003)."""

from __future__ import annotations

import getpass
import json
import os
import platform
import re
import socket
from typing import Any, List, Optional

_URL_CREDS = re.compile(r"(?P<scheme>[a-zA-Z][a-zA-Z0-9+.-]*://)(?P<creds>[^/\s@:]+(?::[^/\s@]*)?)@")
_TOKEN_QS = re.compile(r"(?i)([?&](?:token|access_token|auth|key|apikey|api_key|password|secret|sig)=)[^&\s\"']+")
_BEARER = re.compile(r"(?i)\b(bearer|token)\s+[A-Za-z0-9._\-]{16,}")


class Redactor:
    def __init__(
        self,
        home: Optional[str] = None,
        user: Optional[str] = None,
        host: Optional[str] = None,
        private_urls: Optional[List[str]] = None,
    ) -> None:
        self.home = home if home is not None else os.path.expanduser("~")
        try:
            self.user = user if user is not None else getpass.getuser()
        except (KeyError, OSError, ImportError):
            self.user = user or ""
        self.host = host if host is not None else (socket.gethostname() or platform.node())
        urls = (
            private_urls
            if private_urls is not None
            else [
                os.environ.get(k, "")
                for k in ("PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "UV_INDEX_URL", "UV_EXTRA_INDEX_URL")
            ]
        )
        self.private_urls = [u for chunk in urls for u in chunk.split() if u]
        from urllib.parse import urlsplit

        self.private_hosts = sorted(
            {(urlsplit(u).hostname or "") for u in self.private_urls} - {""}, key=len, reverse=True
        )

    def text(self, value: str) -> str:
        out = value
        for url in self.private_urls:
            out = out.replace(url, "<redacted>")
        for host in self.private_hosts:
            out = re.sub(re.escape(host), "<redacted>", out, flags=re.IGNORECASE)
        out = _URL_CREDS.sub(lambda m: m.group("scheme") + "<redacted>@", out)
        out = _TOKEN_QS.sub(lambda m: m.group(1) + "<redacted>", out)
        out = _BEARER.sub(lambda m: m.group(1) + " <redacted>", out)
        if self.home and len(self.home) > 3:
            for variant in {self.home, self.home.replace("\\", "/"), self.home.replace("\\", "\\\\")}:
                out = re.sub(re.escape(variant), "~", out, flags=re.IGNORECASE)
        if self.user and len(self.user) > 1:
            out = re.sub(
                r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(self.user), "<user>", out, flags=re.IGNORECASE
            )
        if self.host and len(self.host) > 1:
            out = re.sub(
                r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(self.host), "<host>", out, flags=re.IGNORECASE
            )
        return out

    def data(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.data(v) for v in value]
        if isinstance(value, dict):
            return {self.text(str(k)): self.data(v) for k, v in value.items()}
        return value

    def json(self, value: Any) -> str:
        return json.dumps(self.data(value), indent=2, ensure_ascii=False)
