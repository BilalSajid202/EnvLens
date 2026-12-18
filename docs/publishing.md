# Publishing EnvLens

Releases are automated by `.github/workflows/release.yml`: push a tag `vX.Y.Z` and CI builds,
tests (unit + real VS Code integration), packages, and publishes. These one-time steps need your
accounts, so they are done by hand.

## 1. VS Code Marketplace (VS Code)

1. Sign in at <https://marketplace.visualstudio.com/manage> with a Microsoft account and **create a
   publisher**. Its ID must match `"publisher"` in `extension/package.json` (currently `envlens`; if
   that ID is taken, pick another and change `package.json` to match).
2. At <https://dev.azure.com>, create a **Personal Access Token**: Organization *All accessible
   organizations*, Scope *Marketplace → Manage*.
3. In GitHub: *Settings → Secrets and variables → Actions → New repository secret*, name
   `VSCE_PAT`, value = the token.

## 2. Open VSX (Cursor, Windsurf, VSCodium)

1. Sign in at <https://open-vsx.org> with GitHub and sign the publisher agreement in your profile.
2. Create an access token (profile → *Access Tokens*).
3. Create the namespace once, matching the publisher ID:
   `npx ovsx create-namespace envlens -p <token>`
4. Add the GitHub secret `OVSX_PAT`.

## 3. PyPI (the `envlens` CLI) — optional

1. On <https://pypi.org/manage/account/publishing/> add a *pending trusted publisher*: project
   `envlens`, owner `BilalSajid202`, repository `EnvLens`, workflow `release.yml`, environment `pypi`.
2. In GitHub, create the environment `pypi` and the repository variable `PUBLISH_PYPI = true`.

## 4. Release

```powershell
git tag v1.0.0
git push origin v1.0.0
```

The workflow checks that the tag matches `extension/package.json`, then publishes to every store
whose secret exists, and attaches `envlens-python.vsix` to a GitHub Release. For the next version, bump
`"version"` in `extension/package.json` (and `src/envlens/_version.py`), update the changelogs,
commit, and tag again.

## Manual alternative (no CI)

```powershell
cd extension
npx @vscode/vsce login envlens        # asks for the Marketplace token
npx @vscode/vsce publish
npx ovsx publish -p <open-vsx-token>
```

## Local install (testing a build)

```powershell
cd extension
npx @vscode/vsce package -o envlens-python-1.0.0.vsix
code --install-extension envlens-python-1.0.0.vsix --force
```

Uninstall with `code --uninstall-extension envlens.envlens-python`.
