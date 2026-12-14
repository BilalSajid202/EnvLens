"""EnvLens — Python environment diagnostics for notebooks, scripts and editors.

The public, stable entry points are:

* :func:`envlens.engine.check` / :func:`envlens.engine.scan` — produce a
  :class:`envlens.models.Report`.
* The ``envlens`` CLI (:mod:`envlens.cli`).
* The JSON-RPC server (:mod:`envlens.server`).
"""

from ._version import PROTOCOL_VERSION, REPORT_SCHEMA, __version__

__all__ = ["__version__", "REPORT_SCHEMA", "PROTOCOL_VERSION"]
