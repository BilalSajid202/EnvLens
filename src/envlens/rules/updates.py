"""Optional online rule-pack updates (FR-RULE-005, NFR-SEC-003). Off by default.

* Fetched only by the explicit ``envlens rules update`` command (or the editor command), only over
  HTTPS, only from one fixed URL, with a size cap and timeout.
* Accepted only if a detached Ed25519 signature verifies against a key in
  ``envlens/data/trusted_keys.json``, the schema is ``rulepack.v2``, every rule validates, and the
  version is newer than the bundled pack.
* Used only when ``rule_updates = true`` in the configuration; any problem means the bundled rules
  are used (and a note is reported).
"""

from __future__ import annotations

import base64
import json
import os
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .._version import RULEPACK_SCHEMA
from ..catalog import load_data
from ..paths import atomic_write, ensure_private_dir, user_state_dir
from . import ed25519

#: The one place updates come from (a release asset of the EnvLens repository).
UPDATE_URL = "https://github.com/BilalSajid202/EnvLens/releases/latest/download/rulepack.json"
SIGNATURE_SUFFIX = ".sig"
MAX_BYTES = 5 * 1024 * 1024
TIMEOUT = 20.0


class UpdateError(Exception):
    pass


@dataclass
class UpdateResult:
    version: str
    path: str
    key_id: str


def trusted_keys() -> Dict[str, bytes]:
    data = load_data("trusted_keys.json")
    keys: Dict[str, bytes] = {}
    for entry in data.get("keys", []):
        try:
            raw = base64.b64decode(entry["public_key"], validate=True)
        except (KeyError, ValueError):
            continue
        if len(raw) == 32:
            keys[str(entry.get("id", ""))] = raw
    return keys


def _version_key(version: str) -> List[int]:
    return [int(p) if p.isdigit() else -1 for p in version.split(".")]


def verify_pack(pack_bytes: bytes, signature_b64: str, keys: Optional[Dict[str, bytes]] = None) -> str:
    """Return the id of the key that signed ``pack_bytes``; raise :class:`UpdateError` otherwise."""
    keys = trusted_keys() if keys is None else keys
    if not keys:
        raise UpdateError("no trusted release key is configured; online rule updates are unavailable")
    try:
        signature = base64.b64decode(signature_b64.strip(), validate=True)
    except ValueError:
        raise UpdateError("signature is not valid base64") from None
    for key_id, key in keys.items():
        if ed25519.verify(key, pack_bytes, signature):
            return key_id
    raise UpdateError("signature does not match any trusted key (tampered or wrong key)")


def validate_update(pack_bytes: bytes) -> Dict[str, Any]:
    from .rulepack import validate_pack

    try:
        data = json.loads(pack_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise UpdateError("rule pack is not valid JSON: %s" % exc) from None
    if not isinstance(data, dict) or data.get("schema") != RULEPACK_SCHEMA:
        raise UpdateError("rule pack schema is not %s" % RULEPACK_SCHEMA)
    errors = validate_pack(data)
    if errors:
        raise UpdateError("rule pack failed validation: %s" % errors[0])
    bundled = str(load_data("rulepack.json").get("version", "0"))
    if _version_key(str(data.get("version", "0"))) <= _version_key(bundled):
        raise UpdateError("downloaded rule pack %s is not newer than bundled %s" % (data.get("version"), bundled))
    return data


def _get(url: str) -> bytes:
    if not url.startswith("https://"):
        raise UpdateError("refusing non-HTTPS URL")
    request = urllib.request.Request(url, headers={"User-Agent": "envlens-rule-update"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as resp:  # noqa: S310 - HTTPS checked above
            data = resp.read(MAX_BYTES + 1)
    except OSError as exc:
        raise UpdateError("download failed: %s" % exc) from None
    if len(data) > MAX_BYTES:
        raise UpdateError("download larger than %d bytes" % MAX_BYTES)
    return bytes(data)


def store_dir(state_dir: Optional[str] = None) -> str:
    return os.path.join(state_dir or user_state_dir(), "rules")


def download(
    url: str = UPDATE_URL, state_dir: Optional[str] = None, keys: Optional[Dict[str, bytes]] = None
) -> UpdateResult:
    pack = _get(url)
    signature = _get(url + SIGNATURE_SUFFIX).decode("ascii", "replace")
    key_id = verify_pack(pack, signature, keys)
    data = validate_update(pack)
    directory = store_dir(state_dir)
    if not ensure_private_dir(directory):
        raise UpdateError("cannot write %s" % directory)
    path = os.path.join(directory, "rulepack.json")
    atomic_write(path + SIGNATURE_SUFFIX, signature)
    atomic_write(path, pack.decode("utf-8"))
    return UpdateResult(version=str(data["version"]), path=path, key_id=key_id)


def load_stored(state_dir: Optional[str] = None, keys: Optional[Dict[str, bytes]] = None) -> Dict[str, Any]:
    """Re-verify the stored pack on every load (the state dir is not trusted storage)."""
    path = os.path.join(store_dir(state_dir), "rulepack.json")
    try:
        with open(path, "rb") as fh:
            pack = fh.read(MAX_BYTES + 1)
        with open(path + SIGNATURE_SUFFIX, encoding="ascii") as fh:
            signature = fh.read()
    except OSError:
        raise UpdateError("no downloaded rule pack; run 'envlens rules update'") from None
    verify_pack(pack, signature, keys)
    return validate_update(pack)
