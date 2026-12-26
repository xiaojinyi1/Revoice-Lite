#!/usr/bin/env node
// Build step for the zero-dependency frontend: validate all locale bundles,
// then copy the static site into the Python package so the backend can serve it.
import { copyFileSync, existsSync, mkdirSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { validateLocales } from "./src/i18n.js";

const here = dirname(fileURLToPath(import.meta.url));
const srcDir = join(here, "src");
const outDir = resolve(here, "..", "src", "revoice_lite", "static");
const version = readFileSync(join(here, "..", "pyproject.toml"), "utf8").match(/^version\s*=\s*"([^"]+)"/m)?.[1];
if (!version) throw new Error("Project version is missing from pyproject.toml");

const problems = validateLocales();
if (problems.length > 0) {
  console.error("i18n validation failed:");
  for (const problem of problems) console.error(` - ${problem}`);
  process.exit(1);
}

function copyTree(source, target) {
  const info = statSync(source);
  if (info.isDirectory()) {
    mkdirSync(target, { recursive: true });
    for (const entry of readdirSync(source)) {
      copyTree(join(source, entry), join(target, entry));
    }
    return;
  }
  copyFileSync(source, target);
}

rmSync(outDir, { recursive: true, force: true });
mkdirSync(join(outDir, "assets"), { recursive: true });
copyFileSync(join(here, "index.html"), join(outDir, "index.html"));
copyTree(srcDir, join(outDir, "assets"));
writeFileSync(
  join(outDir, "build-info.json"),
  JSON.stringify(
    { builtAt: new Date().toISOString(), version, source: "frontend/src", bundler: "none" },
    null,
    2,
  ),
);
const files = readdirSync(join(outDir, "assets"));
if (!existsSync(join(outDir, "index.html")) || !files.includes("app.js")) {
  console.error("build output is incomplete");
  process.exit(1);
}
console.log(`Built Revoice Lite frontend into ${outDir}`);
