"""Probe and static mode, including fault injection (§5.3 X-01, X-04, X-05, X-20, X-43)."""

import os
import sys
import unittest

from tests.helpers import TempDirTestCase, add_dist, make_venv, site_packages, write
from envlens.inspect import InspectOptions, inspect_interpreter, is_store_stub
from envlens.inspect.probe import decode_exit_code, run_probe
from envlens.inspect.static import inspect_static


class ProbeTests(unittest.TestCase):
    def test_host_probe(self):
        result = run_probe(sys.executable, timeout=30)
        self.assertTrue(result.ok, result.error + result.detail)
        facts = result.facts
        self.assertEqual(facts["schema"], "envlens.probe/1")
        self.assertEqual(facts["errors"], {})
        self.assertEqual(facts["version"].split(".")[:2], [str(sys.version_info[0]), str(sys.version_info[1])])
        for key in (
            "executable",
            "prefix",
            "base_prefix",
            "platform",
            "machine",
            "pointer_bits",
            "sys_path",
            "site_dirs",
            "user_site",
            "pip_status",
            "externally_managed",
            "filesystem_encoding",
            "distributions",
            "importable",
            "markers",
            "stdlib_module_names",
        ):
            self.assertIn(key, facts)

    def test_probe_source_is_python2_compatible_syntax(self):
        from envlens.inspect.probe import probe_source

        src = probe_source()
        for forbidden in ('f"', "f'", ":=", "nonlocal", "async ", "->"):
            self.assertNotIn(forbidden, src.replace("lambda", ""), forbidden)

    def test_timeout_is_el902(self):
        r = run_probe(sys.executable, timeout=1, argv_override=[sys.executable, "-c", "import time; time.sleep(30)"])
        self.assertEqual(r.error_id, "EL902")

    def test_crash_is_el903(self):
        r = run_probe(sys.executable, argv_override=[sys.executable, "-c", "import os; os._exit(3)"])
        self.assertEqual(r.error_id, "EL903")

    def test_garbage_is_el906(self):
        r = run_probe(sys.executable, argv_override=[sys.executable, "-c", "print('hello from sitecustomize')"])
        self.assertEqual(r.error_id, "EL906")

    def test_missing_binary_is_el901(self):
        r = run_probe(os.path.join("no", "such", "python"), argv_override=[os.path.join("no", "such", "python")])
        self.assertEqual(r.error_id, "EL901")

    def test_decode_exit(self):
        self.assertIn("DLL", decode_exit_code(-1073741515))
        self.assertIn("9009", decode_exit_code(9009))

    def test_third_party_module_that_raises_does_not_affect_probe(self):
        # FR-INSP-003: the probe never imports site-packages modules.
        import tempfile

        tmp = tempfile.mkdtemp()
        write(os.path.join(tmp, "evil", "__init__.py"), "raise SystemExit('imported!')\n")
        r = run_probe(sys.executable, timeout=30, environ=dict(os.environ, PYTHONPATH=tmp))
        self.assertTrue(r.ok)
        self.assertEqual(r.facts["parent_env"].get("PYTHONPATH"), tmp)


class StaticTests(TempDirTestCase):
    def test_static_mode_lists_packages_with_binary_deleted(self):
        exe = make_venv(self.tmp, dists={"numpy": "2.1.0", "pandas": "2.1.4"}, extra_cfg="uv = 0.4.0\n")
        os.unlink(exe)
        interp = inspect_interpreter(exe, "py1", InspectOptions(use_cache=False))
        self.assertEqual(interp.health, "missing")
        self.assertEqual(interp.mode, "static")
        self.assertEqual(sorted(d.name for d in interp.distributions), ["numpy", "pandas"])
        self.assertEqual(interp.manager, "uv")

    def test_corrupt_metadata_is_data(self):
        exe = make_venv(self.tmp, dists={"good": "1.0"})
        write(
            os.path.join(site_packages(os.path.dirname(os.path.dirname(exe))), "bad-1.0.dist-info", "METADATA"),
            "garbage\n",
        )
        facts = inspect_static(exe)
        self.assertEqual([d["name"] for d in facts["distributions"]], ["good"])
        self.assertEqual(len(facts["distribution_errors"]), 1)

    def test_editable_and_record_top_level(self):
        exe = make_venv(self.tmp)
        site = site_packages(os.path.dirname(os.path.dirname(exe)))
        info = os.path.join(site, "proj-0.1.dist-info")
        write(os.path.join(info, "METADATA"), "Name: proj\nVersion: 0.1\n")
        write(os.path.join(info, "RECORD"), "proj_mod/__init__.py,,\nproj-0.1.dist-info/METADATA,,\n../../bin/x,,\n")
        write(os.path.join(info, "direct_url.json"), '{"url": "file:///x", "dir_info": {"editable": true}}')
        write(os.path.join(site, "__editable___proj_0_1_finder.py"), "MAPPING = {'proj_mod': '/src/proj_mod'}\n")
        facts = inspect_static(exe)
        dist = facts["distributions"][0]
        self.assertTrue(dist["editable"])
        self.assertEqual(dist["top_level"], ["proj_mod"])
        self.assertIn("proj_mod", facts["importable"])

    def test_store_stub_detection(self):
        stub_dir = self.path("AppData", "Local", "Microsoft", "WindowsApps")
        write(os.path.join(stub_dir, "python.exe"), "")
        self.assertTrue(is_store_stub(os.path.join(stub_dir, "python.exe")))
        os.makedirs(os.path.join(stub_dir, "PythonSoftwareFoundation.Python.3.12_x"))
        self.assertFalse(is_store_stub(os.path.join(stub_dir, "python.exe")))

    def test_duplicate_dist_info_is_seen(self):
        exe = make_venv(self.tmp)
        site = site_packages(os.path.dirname(os.path.dirname(exe)))
        add_dist(site, "numpy", "1.26.4")
        add_dist(site, "numpy", "2.1.0")
        names = [d["normalized"] for d in inspect_static(exe)["distributions"]]
        self.assertEqual(names.count("numpy"), 2)


if __name__ == "__main__":
    unittest.main()


class ScrubbedEnvTests(unittest.TestCase):
    def test_os_essentials_survive_a_minimal_caller_environment(self):
        from envlens.inspect.probe import scrubbed_env

        env = scrubbed_env({"PATH": "", "PYTHONPATH": "/evil"})
        self.assertNotIn("PYTHONPATH", env)
        self.assertEqual(env["PATH"], "")
        if sys.platform == "win32":
            self.assertIn("SYSTEMROOT", {k.upper() for k in env})

    def test_probe_succeeds_with_minimal_environment(self):
        r = run_probe(sys.executable, timeout=30, environ={"PATH": ""})
        self.assertTrue(r.ok, r.error + r.detail)
