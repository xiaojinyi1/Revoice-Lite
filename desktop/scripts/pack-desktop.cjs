"use strict";

// Build the native desktop shell only. The self-contained Python runtime,
// FFmpeg and offline models are added by stage-runtime.py.
const path = require("node:path");
const fs = require("node:fs");
const { packager } = require("@electron/packager");

async function main() {
  const desktopRoot = path.resolve(__dirname, "..");
  const repoRoot = path.resolve(desktopRoot, "..");
  const out = path.join(repoRoot, ".runtime", "desktop-stage");
  const manifest = JSON.parse(fs.readFileSync(path.join(desktopRoot, "package.json"), "utf8"));
  fs.mkdirSync(out, { recursive: true });
  const started = Date.now();
  const appPaths = await packager({
    dir: desktopRoot,
    out,
    name: "RevoiceLite",
    executableName: "RevoiceLite",
    appVersion: manifest.version,
    platform: "win32",
    arch: "x64",
    electronVersion: manifest.devDependencies.electron.replace(/^[^0-9]*/, ""),
    icon: path.join(desktopRoot, "src", "assets", "icon.ico"),
    asar: true,
    prune: true,
    overwrite: true,
    ignore: [/^\/node_modules(\/|$)/, /^\/test(\/|$)/, /^\/scripts(\/|$)/, /^\/package-lock\.json$/],
    win32metadata: {
      CompanyName: "Revoice Lite",
      FileDescription: "Revoice Lite 本地视频配音工作台",
      InternalName: "RevoiceLite",
      OriginalFilename: "RevoiceLite.exe",
      ProductName: "Revoice Lite",
    },
  });
  const executable = path.join(appPaths[0], "RevoiceLite.exe");
  if (!fs.existsSync(executable)) throw new Error(`Packaged executable missing: ${executable}`);
  console.log(`PACKAGED ${appPaths[0]} in ${((Date.now() - started) / 1000).toFixed(1)}s`);
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
