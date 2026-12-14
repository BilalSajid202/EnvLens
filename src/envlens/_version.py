"""Single source of truth for EnvLens versions."""

__version__ = "1.0.0"

#: Report contract identifier (§7.1). Additive changes only within a major version.
REPORT_SCHEMA = "envlens.report/1"
#: Probe output identifier (FR-INSP-001).
PROBE_SCHEMA = "envlens.probe/1"
#: Rule pack schema accepted by this engine (FR-RULE-001).
RULEPACK_SCHEMA = "envlens.rulepack/2"
#: JSON-RPC protocol version for `envlens serve --stdio` (§8.3).
PROTOCOL_VERSION = "1.0"
