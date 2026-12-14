# Writing rules

Rules describe known-bad package/Python combinations. They are **data**: adding one needs only JSON and
a fixture test (NFR-MAINT-003).

## Schema (`envlens.rulepack/2`)

```json
{
  "schema": "envlens.rulepack/2",
  "version": "2026.12.1",
  "import_map": { "cv2": "opencv-python" },
  "rules": [
    {
      "id": "EL201",
      "title": "Your pandas was built for NumPy 1, but NumPy 2 is installed.",
      "severity": "error",
      "confidence": "likely",
      "applies_when": {
        "python": ">=3.9",
        "platform": ["win32", "linux", "darwin"],
        "packages": { "numpy": ">=2", "pandas": "<2.2.2" },
        "any_package": { "opencv-python": "<4.10", "opencv-python-headless": "<4.10" }
      },
      "explain": "At most three plain sentences.",
      "sign": "The exact error text users see.",
      "deep_sign": ["numpy.dtype size changed"],
      "deep_module": "pandas",
      "fix": [
        { "label": "Upgrade pandas", "action": "install", "packages": ["pandas>=2.2.2"] },
        { "label": "Go back to NumPy 1", "action": "install", "packages": ["numpy<2"], "when": "you cannot upgrade pandas" }
      ],
      "references": ["https://…"],
      "added_in": "1.0.0",
      "last_reviewed": "2026-12-01"
    }
  ]
}
```

- `id` must match `EL2xx`. IDs are never reused.
- All conditions in `applies_when` must hold. `packages` means *all* of them are installed and match;
  `any_package` means at least one matches.
- `fix` entries are structured. `action` is `install`, `uninstall` or `recreate`; `packages` are PEP 508
  names with specifiers (no URLs, no markers). **No free-form commands**: EnvLens renders the command
  itself, targets the exact interpreter and picks the right manager.
- With deep mode on, a failing import of `deep_module` whose message contains a `deep_sign` raises the
  confidence to `certain`. If the module imports fine, the rule is suppressed.

## Validate

```bash
envlens rules validate my-rules.json
```

Errors name the field, for example `rules[3].fix[0].action: must be one of install, uninstall, recreate`.

## Local rules

```toml
[tool.envlens]
rules = ["./envlens-rules.json"]
```

A local rule with the same ID as a bundled rule replaces it and is labelled `local`.
