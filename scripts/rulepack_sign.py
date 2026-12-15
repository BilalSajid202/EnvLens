"""Release tooling for signed rule-pack updates (FR-RULE-005).

python scripts/rulepack_sign.py keygen --out PATH
    Creates a 32-byte Ed25519 secret key at PATH (keep it OFF the repository, e.g. in a
    GitHub Actions secret) and prints the public key entry to add to
    src/envlens/data/trusted_keys.json.

python scripts/rulepack_sign.py sign --key PATH PACK.json
    Writes PACK.json.sig (base64 detached signature). Upload both files as release assets.

python scripts/rulepack_sign.py verify PACK.json
    Verifies PACK.json.sig against the trusted keys shipped with EnvLens.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import secrets
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from envlens.rules import ed25519  # noqa: E402
from envlens.rules.updates import UpdateError, validate_update, verify_pack  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keygen")
    k.add_argument("--out", required=True)
    k.add_argument("--id", default="release-1")
    s = sub.add_parser("sign")
    s.add_argument("--key", required=True)
    s.add_argument("pack")
    v = sub.add_parser("verify")
    v.add_argument("pack")
    args = ap.parse_args()
    if args.cmd == "keygen":
        if os.path.exists(args.out):
            print("refusing to overwrite %s" % args.out, file=sys.stderr)
            return 1
        secret = secrets.token_bytes(32)
        fd = os.open(args.out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(base64.b64encode(secret).decode())
        entry = {"id": args.id, "public_key": base64.b64encode(ed25519.public_key(secret)).decode()}
        print("Secret key written to %s — keep it out of the repository." % args.out)
        print('Add to src/envlens/data/trusted_keys.json "keys":')
        print(json.dumps(entry, indent=2))
        return 0
    with open(args.pack, "rb") as fh:
        pack = fh.read()
    if args.cmd == "sign":
        try:
            validate_update(pack)
        except UpdateError as exc:
            print("warning: %s" % exc, file=sys.stderr)
        with open(args.key) as fh:
            secret = base64.b64decode(fh.read().strip())
        with open(args.pack + ".sig", "w") as fh:
            fh.write(base64.b64encode(ed25519.sign(secret, pack)).decode())
        print("wrote %s.sig" % args.pack)
        return 0
    with open(args.pack + ".sig") as fh:
        try:
            print("valid, signed by %s" % verify_pack(pack, fh.read()))
            return 0
        except UpdateError as exc:
            print("INVALID: %s" % exc, file=sys.stderr)
            return 1


if __name__ == "__main__":
    sys.exit(main())
