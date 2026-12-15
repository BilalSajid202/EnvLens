// Build script: bundles the extension (C-06: no native modules) and copies the
// Python engine into dist/engine so one VSIX works on every platform.
import { build, context } from "esbuild";
import { cpSync, mkdirSync, rmSync, writeFileSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const args = new Set(process.argv.slice(2));
const production = args.has("--production");

function copyEngine() {
  const dest = join(here, "dist", "engine");
  rmSync(dest, { recursive: true, force: true });
  mkdirSync(dest, { recursive: true });
  cpSync(join(here, "..", "src", "envlens"), join(dest, "envlens"), {
    recursive: true,
    filter: (src) => !src.includes("__pycache__"),
  });
  // Launcher: with -I the script dir is not on sys.path, so add it explicitly.
  writeFileSync(
    join(dest, "envlens_launcher.py"),
    [
      "import os, sys",
      "sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))",
      "from envlens.cli import main",
      "sys.exit(main())",
      "",
    ].join("\n"),
  );
}

if (args.has("--integration")) {
  // Integration suite runs inside VS Code; the launcher runs in plain Node.
  await build({
    entryPoints: {
      suite: join(here, "src", "test", "integration", "suite.ts"),
      runTest: join(here, "src", "test", "integration", "runTest.ts"),
    },
    outdir: join(here, "out-integration"),
    bundle: true,
    platform: "node",
    format: "cjs",
    target: "node18",
    external: ["vscode"],
    sourcemap: "inline",
  });
} else if (args.has("--tests")) {
  // Pure modules only (no 'vscode' import) are unit-tested with node:test.
  const entries = readdirSync(join(here, "src", "test")).filter((f) => f.endsWith(".test.ts"));
  rmSync(join(here, "out-test"), { recursive: true, force: true });
  await build({
    entryPoints: entries.map((f) => join(here, "src", "test", f)),
    outdir: join(here, "out-test"),
    bundle: true,
    platform: "node",
    format: "cjs",
    target: "node18",
    sourcemap: "inline",
    external: ["jsdom", "axe-core"],
  });
} else {
  const options = {
    entryPoints: [join(here, "src", "extension.ts")],
    outfile: join(here, "dist", "extension.js"),
    bundle: true,
    platform: "node",
    format: "cjs",
    target: "node18",
    external: ["vscode"],
    minify: production,
    sourcemap: !production,
    logLevel: "info",
  };
  copyEngine();
  if (args.has("--watch")) {
    const ctx = await context(options);
    await ctx.watch();
  } else {
    await build(options);
  }
}
