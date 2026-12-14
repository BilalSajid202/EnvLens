# Security Policy

## Reporting a vulnerability

Please report vulnerabilities **privately** through GitHub's
[private vulnerability reporting](https://github.com/envlens/envlens/security/advisories/new).
Do not open a public issue.

We acknowledge reports within 3 working days. Our disclosure policy is **90 days**: we aim to release a fix
and publish an advisory within 90 days of the report, sooner for actively exploited issues.

## Scope

Of particular interest (see the threat model in SRS §9):

- Any way EnvLens changes an environment without explicit confirmation.
- Command injection through package names, paths, rule packs or notebook content reaching a shell.
- Webview script injection (finding text rendered as HTML).
- EnvLens executing user code or third-party packages outside opt-in deep mode.
- Leaks of credentials (private index URLs, tokens) in reports or logs.

## Design safeguards

- The engine runs every subprocess with an argument array, never through a shell.
- Rule packs cannot contain commands; fixes are structured (`action`, `packages`) and package specs are
  validated against PEP 508 before rendering.
- The probe runs with `-I`, a timeout, a scrubbed environment and a private temporary working directory.
- The webview uses `default-src 'none'`, nonce-only scripts, escapes every string and receives only
  action IDs.
- Supply chain: releases are published from CI only (PyPI Trusted Publishing, Sigstore attestations,
  CycloneDX SBOM).
