// Launches a real VS Code with the extension under development (SRS §10.1 "Extension integration").
// Uses VSCODE_EXECUTABLE if set (a local install), otherwise downloads the stable build.
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { runTests } from "@vscode/test-electron";

async function main(): Promise<void> {
  const extensionDevelopmentPath = path.resolve(__dirname, "..");
  const extensionTestsPath = path.resolve(__dirname, "suite.js");
  // Copy the fixture so tests can edit files without touching the repository.
  const workspace = fs.mkdtempSync(path.join(os.tmpdir(), "envlens-it-"));
  fs.cpSync(path.resolve(extensionDevelopmentPath, "test-fixtures", "workspace"), workspace, { recursive: true });
  const userData = fs.mkdtempSync(path.join(os.tmpdir(), "envlens-it-user-"));
  try {
    await runTests({
      extensionDevelopmentPath,
      extensionTestsPath,
      vscodeExecutablePath: process.env.VSCODE_EXECUTABLE || undefined,
      version: process.env.VSCODE_EXECUTABLE ? undefined : "stable",
      launchArgs: [
        workspace,
        "--disable-extensions", // no Python extension: exercises EnvLens's own discovery (FR-VSC-004)
        "--disable-workspace-trust",
        "--skip-welcome",
        "--skip-release-notes",
        `--user-data-dir=${userData}`,
      ],
      extensionTestsEnv: { ENVLENS_IT_WORKSPACE: workspace },
    });
  } finally {
    fs.rmSync(workspace, { recursive: true, force: true });
    fs.rmSync(userData, { recursive: true, force: true });
  }
}

main().catch((err) => {
  console.error("Integration tests failed:", err);
  process.exit(1);
});
