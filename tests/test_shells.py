"""FR-FIX-003 property tests: dangerous strings round-trip through every shell renderer."""

import random
import unittest

from tests import helpers  # noqa: F401
from envlens.fix.shells import parse_cmd, parse_fish, parse_posix, parse_pwsh, render, render_all

NASTY = [
    "C:\\Program Files\\Python 3.12\\python.exe",
    "/home/me/my project/.venv/bin/python",
    "a&b",
    "$HOME",
    "it's",
    'say "hi"',
    "100%",
    "(paren)",
    "semi;colon",
    "naïve/日本語",
    "pkg>=1,<2",
    "numpy<2",
    "back`tick",
    "smart\u2019quote",
    "pipe|x",
    "star*",
    "tilde~",
    "-m",
    "",
    "trailing\\",
]


def _random_strings(n=300, seed=1234):
    rng = random.Random(seed)
    alphabet = "abcXYZ019 &$'\"%();|<>=!*~`\\/:,._-\u00e9\u2019"
    for _ in range(n):
        yield "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 16)))


class ShellQuotingTests(unittest.TestCase):
    def roundtrip(self, shell, parse, args):
        argv = ["C:\\it's\\py.exe"] + list(args)
        rendered = render(argv, shell)
        self.assertEqual(parse(rendered), argv, rendered)

    def test_posix(self):
        self.roundtrip("posix", parse_posix, NASTY)
        for s in _random_strings():
            self.roundtrip("posix", parse_posix, [s])

    def test_fish(self):
        self.roundtrip("fish", parse_fish, NASTY)
        for s in _random_strings():
            self.roundtrip("fish", parse_fish, [s])

    def test_pwsh(self):
        self.roundtrip("pwsh", parse_pwsh, [a for a in NASTY if a])
        for s in _random_strings():
            self.roundtrip("pwsh", parse_pwsh, [s])

    def test_cmd(self):
        args = [a for a in NASTY if '"' not in a and a]
        self.roundtrip("cmd", parse_cmd, args)
        for s in _random_strings():
            if '"' not in s:
                self.roundtrip("cmd", parse_cmd, [s])

    def test_cmd_refuses_double_quotes(self):
        with self.assertRaises(ValueError):
            render(["py", 'a"b'], "cmd")
        self.assertEqual(render_all(["py", 'a"b'])["cmd"], "")

    def test_specifiers_always_quoted(self):
        for shell, out in render_all(["python", "-m", "pip", "install", "numpy<2", "pandas>=2.2", "x==1"]).items():
            for spec in ("numpy<2", "pandas>=2.2", "x==1"):
                self.assertNotIn(" " + spec, out.replace("'" + spec, "").replace('"' + spec, ""), (shell, out))


if __name__ == "__main__":
    unittest.main()
