"""Shared test helpers: fixture builders that create fake environments on disk."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from typing import Dict, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

os.environ.setdefault("ENVLENS_CACHE_DIR", tempfile.mkdtemp(prefix="envlens-test-cache-"))
os.environ.setdefault("ENVLENS_STATE_DIR", tempfile.mkdtemp(prefix="envlens-test-state-"))


def write(path: str, text: str) -> str:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


def site_packages(prefix: str) -> str:
    if sys.platform == "win32":
        return os.path.join(prefix, "Lib", "site-packages")
    return os.path.join(prefix, "lib", "python3.12", "site-packages")


def add_dist(
    site: str,
    name: str,
    version: str,
    top_level: Optional[str] = None,
    requires=(),
    installer: str = "pip",
    module: bool = True,
) -> None:
    info = os.path.join(site, "%s-%s.dist-info" % (name.replace("-", "_"), version))
    lines = ["Metadata-Version: 2.1", "Name: %s" % name, "Version: %s" % version]
    lines += ["Requires-Dist: %s" % r for r in requires]
    write(os.path.join(info, "METADATA"), "\n".join(lines) + "\n\nlong description\n")
    write(os.path.join(info, "INSTALLER"), installer + "\n")
    top = top_level or name.replace("-", "_").lower()
    write(os.path.join(info, "top_level.txt"), top + "\n")
    if module:
        write(os.path.join(site, top, "__init__.py"), "")


def make_venv(
    root: str,
    name: str = ".venv",
    dists: Optional[Dict[str, str]] = None,
    home: Optional[str] = None,
    version: str = "3.12.1",
    extra_cfg: str = "",
) -> str:
    """A fake venv: pyvenv.cfg + site-packages + a python 'executable' file (not runnable)."""
    prefix = os.path.join(root, name)
    write(
        os.path.join(prefix, "pyvenv.cfg"),
        "home = %s\ninclude-system-site-packages = false\nversion = %s\n%s"
        % (home if home is not None else os.path.dirname(sys.executable), version, extra_cfg),
    )
    exe = (
        os.path.join(prefix, "Scripts", "python.exe")
        if sys.platform == "win32"
        else os.path.join(prefix, "bin", "python")
    )
    write(exe, "")
    site = site_packages(prefix)
    os.makedirs(site, exist_ok=True)
    for dist, ver in (dists or {}).items():
        add_dist(site, dist, ver)
    return exe


class TempDirTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="envlens-test-")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def path(self, *parts: str) -> str:
        return os.path.join(self.tmp, *parts)

    def notebook(self, name: str, cells, kernel: str = "python3", language: str = "python") -> str:
        doc = {
            "cells": [{"cell_type": "code", "metadata": {}, "source": c, "outputs": []} for c in cells],
            "metadata": {"kernelspec": {"name": kernel, "display_name": kernel, "language": language}},
            "nbformat": 4,
            "nbformat_minor": 5,
        }
        return write(self.path(name), json.dumps(doc))
