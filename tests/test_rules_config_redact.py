import json
import os
import unittest

from tests.helpers import TempDirTestCase, write
from envlens.catalog import catalog, load_data
from envlens.config import ConfigError, load_config
from envlens.report.redact import Redactor
from envlens.rules import load_rulepack, validate_pack


class RulePackTests(TempDirTestCase):
    def test_bundled_pack_is_valid(self):
        data = load_data("rulepack.json")
        self.assertEqual(validate_pack(data), [])
        pack = load_rulepack()
        self.assertEqual(pack.errors, [])
        self.assertGreaterEqual(len(pack.rules), 8)
        self.assertEqual(pack.import_map["sklearn"], "scikit-learn")

    def test_validation_reports_field_path(self):
        bad = {
            "schema": "envlens.rulepack/2",
            "rules": [
                {"id": "EL299", "title": "t", "severity": "fatal", "applies_when": {}, "explain": "x", "fix": []}
            ],
        }
        errors = validate_pack(bad)
        self.assertEqual(errors[0].path, "rules[0].severity")
        cmd = {
            "schema": "envlens.rulepack/2",
            "rules": [
                {
                    "id": "EL298",
                    "title": "t",
                    "severity": "error",
                    "applies_when": {},
                    "explain": "x",
                    "fix": [{"label": "x", "action": "install", "packages": ["x"], "command": "rm -rf /"}],
                }
            ],
        }
        self.assertIn("free-form", str(validate_pack(cmd)[0]))

    def test_local_override_wins(self):
        rule = load_data("rulepack.json")["rules"][0]
        local = dict(rule, title="Local title")
        write(self.path("rules.json"), json.dumps({"schema": "envlens.rulepack/2", "rules": [local]}))
        pack = load_rulepack(["rules.json"], self.tmp)
        self.assertEqual(pack.rule(rule["id"]).data["title"], "Local title")
        self.assertEqual(pack.rule(rule["id"]).source, "local")
        self.assertTrue(pack.conflicts)

    def test_newer_schema_rejected(self):
        write(self.path("rules.json"), json.dumps({"schema": "envlens.rulepack/9", "rules": []}))
        pack = load_rulepack(["rules.json"], self.tmp)
        self.assertEqual(pack.errors[0].id, "EL921")

    def test_catalog_headlines_are_short(self):
        for fid, entry in catalog().items():
            self.assertLessEqual(len(entry["title"]), 90, fid)
            for word in (" simply ", " just "):
                self.assertNotIn(word, " " + entry["explain"].lower() + " ", fid)


class ConfigTests(TempDirTestCase):
    def test_precedence(self):
        os.environ["ENVLENS_CONFIG"] = self.path("user.toml")
        try:
            write(self.path("user.toml"), 'fail_on = "warning"\ntimeout = 5\n')
            write(self.path("pyproject.toml"), '[tool.envlens]\nfail_on = "info"\nignore = ["EL302"]\n')
            write(self.path("envlens.toml"), "timeout = 20\n")
            cfg = load_config(self.tmp, overrides={"timeout": 30})
            self.assertEqual((cfg.fail_on, cfg.timeout, cfg.ignore), ("info", 30.0, ["EL302"]))
            cfg = load_config(self.tmp, editor_settings={"ignore": ["EL1"]})
            self.assertEqual(cfg.ignore, ["EL1"])
        finally:
            del os.environ["ENVLENS_CONFIG"]

    def test_unknown_keys_and_bad_values_warn(self):
        write(self.path("envlens.toml"), 'nope = 1\nfail_on = "sometimes"\n')
        cfg = load_config(self.tmp)
        self.assertEqual(len(cfg.warnings), 2)
        self.assertEqual(cfg.fail_on, "error")

    def test_corrupt_config(self):
        write(self.path("envlens.toml"), "x = \n")
        with self.assertRaises(ConfigError):
            load_config(self.tmp)
        self.assertTrue(load_config(self.tmp, strict=False).warnings)

    def test_default_off(self):
        cfg = load_config(self.tmp)
        self.assertFalse(cfg.is_enabled("EL306"))
        cfg = load_config(self.tmp, overrides={"select": ["EL306"]})
        self.assertTrue(cfg.is_enabled("EL306"))


class RedactTests(unittest.TestCase):
    def test_redaction(self):
        r = Redactor(home="/home/alice", user="alice", host="devbox", private_urls=["https://pypi.corp.example/simple"])
        text = (
            "/home/alice/proj on devbox: https://alice:tok3n@pypi.corp.example/simple "
            "https://pypi.corp.example/simple ?token=abc123 by alice"
        )
        out = r.text(text)
        for secret in ("alice", "tok3n", "devbox", "abc123", "pypi.corp.example"):
            self.assertNotIn(secret, out)
        self.assertIn("~/proj", out)
        self.assertEqual(r.data({"k": ["/home/alice/x"]}), {"k": ["~/x"]})


if __name__ == "__main__":
    unittest.main()
