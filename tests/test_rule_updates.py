"""Signed online rule updates (FR-RULE-005): verification, tamper rejection, fallback, offline."""

import base64
import json
import os
import unittest
from unittest import mock

from tests.helpers import TempDirTestCase, make_venv
from envlens.catalog import load_data
from envlens.engine import EngineOptions, check
from envlens.config import load_config
from envlens.rules import ed25519, load_rulepack
from envlens.rules import updates
from tests.test_cli_server import run_cli

SECRET = bytes(range(32))
KEYS = {"test": ed25519.public_key(SECRET)}


def newer_pack(**changes):
    data = json.loads(json.dumps(load_data("rulepack.json")))
    data["version"] = "2099.1.1"
    data["rules"][0]["title"] = "Updated title from a signed pack."
    data.update(changes)
    return json.dumps(data).encode("utf-8")


def signed(pack, secret=SECRET):
    return base64.b64encode(ed25519.sign(secret, pack)).decode()


class Ed25519Tests(unittest.TestCase):
    def test_rfc8032_vector_1(self):
        secret = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
        public = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
        signature = bytes.fromhex(
            "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
        )
        self.assertEqual(ed25519.public_key(secret), public)
        self.assertEqual(ed25519.sign(secret, b""), signature)
        self.assertTrue(ed25519.verify(public, b"", signature))

    def test_rfc8032_vector_2(self):
        secret = bytes.fromhex("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb")
        public = bytes.fromhex("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c")
        self.assertEqual(ed25519.public_key(secret), public)
        signature = bytes.fromhex(
            "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00"
        )
        self.assertTrue(ed25519.verify(public, bytes([0x72]), signature))
        self.assertFalse(ed25519.verify(public, bytes([0x73]), signature))
        self.assertFalse(ed25519.verify(public, bytes([0x72]), signature[:-1] + b"\x01"))
        self.assertFalse(ed25519.verify(b"\x00" * 31, bytes([0x72]), signature))


class VerifyTests(unittest.TestCase):
    def test_valid_signature(self):
        pack = newer_pack()
        self.assertEqual(updates.verify_pack(pack, signed(pack), KEYS), "test")
        self.assertEqual(updates.validate_update(pack)["version"], "2099.1.1")

    def test_tampered_pack_is_rejected(self):
        pack = newer_pack()
        sig = signed(pack)
        tampered = pack.replace(b"Updated title", b"Evil title!!!")
        with self.assertRaises(updates.UpdateError):
            updates.verify_pack(tampered, sig, KEYS)

    def test_wrong_key_and_no_keys(self):
        pack = newer_pack()
        with self.assertRaises(updates.UpdateError):
            updates.verify_pack(pack, signed(pack, bytes(32)), KEYS)
        with self.assertRaises(updates.UpdateError) as ctx:
            updates.verify_pack(pack, signed(pack), {})
        self.assertIn("no trusted release key", str(ctx.exception))

    def test_older_or_invalid_packs_are_rejected(self):
        old = newer_pack(version="2000.1.1")
        with self.assertRaises(updates.UpdateError):
            updates.validate_update(old)
        bad = newer_pack(
            rules=[{"id": "EL299", "title": "x", "severity": "fatal", "applies_when": {}, "explain": "x", "fix": []}]
        )
        with self.assertRaises(updates.UpdateError):
            updates.validate_update(bad)
        with self.assertRaises(updates.UpdateError):
            updates._get("http://insecure.example/rules.json")

    def test_shipped_trusted_keys_file_is_well_formed(self):
        self.assertIsInstance(updates.trusted_keys(), dict)


class DownloadAndLoadTests(TempDirTestCase):
    def fake_get(self, pack, sig):
        def _get(url):
            return sig.encode() if url.endswith(".sig") else pack

        return _get

    def test_download_store_and_use(self):
        pack = newer_pack()
        state = self.path("state")
        with mock.patch.object(updates, "_get", self.fake_get(pack, signed(pack))):
            result = updates.download(state_dir=state, keys=KEYS)
        self.assertEqual(result.version, "2099.1.1")
        with mock.patch.dict(os.environ, {"ENVLENS_STATE_DIR": state}), mock.patch.object(
            updates, "trusted_keys", lambda: KEYS
        ):
            loaded = load_rulepack(use_updates=True)
            self.assertEqual(loaded.version, "2099.1.1")
            self.assertEqual(loaded.rules[0].data["title"], "Updated title from a signed pack.")
            # Tamper with the stored copy: it is re-verified on every load and rejected.
            with open(result.path, "a", encoding="utf-8") as fh:
                fh.write(" ")
            fallback = load_rulepack(use_updates=True)
        self.assertNotEqual(fallback.version, "2099.1.1")
        self.assertEqual([e.id for e in fallback.errors], ["EL922"])

    def test_tampered_download_is_never_stored(self):
        pack = newer_pack()
        with mock.patch.object(updates, "_get", self.fake_get(pack + b" ", signed(pack))):
            with self.assertRaises(updates.UpdateError):
                updates.download(state_dir=self.path("state"), keys=KEYS)
        self.assertFalse(os.path.exists(self.path("state", "rules", "rulepack.json")))

    def test_disabled_by_default_and_offline_unaffected(self):
        self.assertFalse(load_config(self.tmp).rule_updates)
        exe = make_venv(self.tmp)
        with mock.patch.object(updates, "_get", side_effect=AssertionError("network used")):
            report = check(self.tmp, EngineOptions(pythons=[exe], static=True, use_cache=False))
        self.assertEqual(report.rulepack_version, load_data("rulepack.json")["version"])

    def test_cli_update_refuses_offline_and_reports_failures(self):
        self.assertEqual(run_cli("rules", "update", "--offline")[0], 2)
        with mock.patch.object(updates, "_get", side_effect=updates.UpdateError("download failed: offline")):
            code, _, err = run_cli("rules", "update")
        self.assertEqual(code, 1)
        self.assertIn("Bundled rules stay in use", err)


if __name__ == "__main__":
    unittest.main()
