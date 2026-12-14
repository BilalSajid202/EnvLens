import unittest

from tests import helpers  # noqa: F401  (sets sys.path)
from envlens.versioning import (
    InvalidRequirement,
    SpecifierSet,
    Version,
    canonicalize_name,
    parse_requirement,
    poetry_to_pep440,
)
from envlens.versioning.markers import default_environment, evaluate_marker


class VersionTests(unittest.TestCase):
    def test_ordering(self):
        ordered = ["1.0.dev0", "1.0a1", "1.0a2.dev1", "1.0b1", "1.0rc1", "1.0", "1.0.post1", "1.1", "2!0.1"]
        parsed = [Version(v) for v in ordered]
        self.assertEqual(parsed, sorted(parsed))

    def test_normalisation(self):
        self.assertEqual(str(Version("1.0-RC1")), "1.0rc1")
        self.assertEqual(str(Version("v2.0.post-1")), "2.0.post1")
        self.assertEqual(Version("1.0"), Version("1.0.0"))

    def test_local(self):
        self.assertTrue(Version("1.0+local") > Version("1.0"))
        self.assertTrue(SpecifierSet("==1.0").contains("1.0+cu121"))


class SpecifierTests(unittest.TestCase):
    def test_basic(self):
        self.assertTrue(SpecifierSet(">=1.2,<2").contains("1.5"))
        self.assertFalse(SpecifierSet(">=2.2").contains("1.5.3"))
        self.assertTrue(SpecifierSet("").contains("0.0.1"))

    def test_compatible_release(self):
        self.assertTrue(SpecifierSet("~=1.4.2").contains("1.4.9"))
        self.assertFalse(SpecifierSet("~=1.4.2").contains("1.5"))
        self.assertTrue(SpecifierSet("~=2.2").contains("2.9"))

    def test_wildcards_and_prereleases(self):
        self.assertTrue(SpecifierSet("==1.2.*").contains("1.2.7"))
        self.assertFalse(SpecifierSet("!=1.2.*").contains("1.2.7"))
        self.assertFalse(SpecifierSet("<2").contains("2.0rc1"))
        self.assertFalse(SpecifierSet(">1.0").contains("1.0.post1"))

    def test_poetry(self):
        self.assertEqual(poetry_to_pep440("^1.2.3"), ">=1.2.3,<2")
        self.assertEqual(poetry_to_pep440("^0.2"), ">=0.2,<0.3")
        self.assertEqual(poetry_to_pep440("~1.2"), ">=1.2,<1.3")
        self.assertEqual(poetry_to_pep440("*"), "")


class RequirementTests(unittest.TestCase):
    def test_full(self):
        r = parse_requirement('requests[security,socks] >= 2.8.1, == 2.8.* ; python_version < "2.7"')
        self.assertEqual((r.name, r.extras, str(r.specifier)), ("requests", ["security", "socks"], ">=2.8.1,==2.8.*"))
        self.assertEqual(r.marker, 'python_version < "2.7"')

    def test_url(self):
        self.assertEqual(parse_requirement("pip @ https://x/y.zip").url, "https://x/y.zip")

    def test_invalid(self):
        for bad in ["", "foo bar", "requests>=", "x; nonsense == 1", "pkg; os_name ==="]:
            with self.assertRaises(InvalidRequirement, msg=bad):
                parse_requirement(bad)

    def test_canonical(self):
        self.assertEqual(canonicalize_name("Foo_Bar.baz"), "foo-bar-baz")


class MarkerTests(unittest.TestCase):
    def test_evaluation(self):
        env = dict(default_environment(), python_version="3.10", sys_platform="linux", extra="")
        self.assertTrue(evaluate_marker('python_version >= "3.8" and sys_platform == "linux"', env))
        self.assertFalse(evaluate_marker('python_version >= "3.11"', env))
        self.assertTrue(evaluate_marker('(os_name == "nt" or sys_platform == "linux")', env))
        self.assertFalse(evaluate_marker('extra == "test"', env))
        self.assertTrue(evaluate_marker('"linux" in sys_platform', env))


if __name__ == "__main__":
    unittest.main()
