# Contributing to EnvLens

## Ground rules

1. **Zero runtime dependencies** in `src/envlens` (C-01). Use the standard library; vendor tiny,
   licence-compatible code only with a note in `docs/architecture.md`.
2. **The probe** (`src/envlens/inspect/probe_script.py`) must keep Python 2.7-compatible syntax and must
   never import a third-party module.
3. **Never run a shell.** Subprocesses take argument arrays. Shell strings exist only for display and for
   the editor terminal, and come from `envlens.fix.shells`.
4. **Errors are data.** Catch at module boundaries and turn failures into EL9xx findings or errors.
5. Modules stay under 800 lines; functions under cyclomatic complexity 15.

## Adding a known-bad rule (no code change needed)

1. Add an entry to `src/envlens/data/rulepack.json` with the next free `EL2xx` ID.
2. Run `envlens rules validate src/envlens/data/rulepack.json`.
3. Add a fixture test in `tests/test_engine.py` (see `test_rulepack_numpy_abi`).

See [docs/rule-authoring.md](docs/rule-authoring.md) for the schema.

## Running tests

```bash
python -m unittest discover -s tests -t .
cd extension && npm ci && npm run typecheck && npm run test:unit
```

Finding IDs are never reused. Deprecate public surface (CLI flags, config keys, JSON fields, IDs) for at
least two minor releases before removal.
