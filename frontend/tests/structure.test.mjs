import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const frontendRoot = fileURLToPath(new URL("../", import.meta.url));

const pageRenderers = {
  "projects.js": "renderProjectsPage",
  "project.js": "renderProjectPage",
  "voices.js": "renderVoicesPage",
  "speech.js": "renderSpeechPage",
  "providers.js": "renderProvidersPage",
  "tasks.js": "renderTasksPage",
  "settings.js": "renderSettingsPage",
  "data.js": "renderDataPage",
  "notFound.js": "renderNotFoundPage",
};

const tabRenderers = {
  "project-media.js": "renderMediaTab",
  "project-transcript.js": "renderTranscriptTab",
  "project-translate.js": "renderTranslateTab",
  "project-dub.js": "renderDubTab",
  "project-quality.js": "renderQualityTab",
  "project-match.js": "renderMatchTab",
  "project-artifacts.js": "renderArtifactsTab",
};

test("every page and project tab module exports its renderer", () => {
  for (const [file, fn] of Object.entries({ ...pageRenderers, ...tabRenderers })) {
    const source = readFileSync(join(frontendRoot, "src", "pages", file), "utf8");
    assert.match(source, new RegExp(`export async function ${fn}\\b`), `${file} missing ${fn}`);
  }
  assert.equal(readdirSync(join(frontendRoot, "src", "pages")).filter((n) => n.endsWith(".js")).length, 16);
});

test("the app route table references every page module", () => {
  const source = readFileSync(join(frontendRoot, "src", "app.js"), "utf8");
  for (const fn of Object.values(pageRenderers)) {
    assert.match(source, new RegExp(`\\b${fn}\\b`), `app.js does not use ${fn}`);
  }
});

test("the HTML shell loads only local module assets", () => {
  const html = readFileSync(join(frontendRoot, "index.html"), "utf8");
  assert.match(html, /src="\/assets\/app\.js"/);
  assert.match(html, /href="\/assets\/styles\.css"/);
  assert.doesNotMatch(html, /https?:\/\//);
  assert.doesNotMatch(html, /VoiceStudio/i);
});

test("every frontend module parses as valid JavaScript", () => {
  const files = [];
  const walk = (dir) => {
    for (const name of readdirSync(dir, { withFileTypes: true })) {
      const full = join(dir, name.name);
      if (name.isDirectory()) walk(full);
      else if (full.endsWith(".js")) files.push(full);
    }
  };
  walk(join(frontendRoot, "src"));
  assert.ok(files.length > 20);
  for (const file of files) {
    assert.doesNotThrow(
      () => execFileSync(process.execPath, ["--check", file], { stdio: "pipe" }),
      `${file} has a JavaScript syntax error`,
    );
  }
});

function listModules(dir) {
  const files = [];
  for (const name of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, name.name);
    if (name.isDirectory()) files.push(...listModules(full));
    else if (full.endsWith(".js")) files.push(full);
  }
  return files;
}

function moduleExports(source) {
  const named = new Set();
  for (const match of source.matchAll(/export\s+(?:async\s+)?(?:function|class|const|let|var)\s+([A-Za-z_$][\w$]*)/g)) {
    named.add(match[1]);
  }
  for (const match of source.matchAll(/export\s*\{([^}]*)\}/g)) {
    for (const part of match[1].split(",")) {
      const pieces = part.trim().split(/\s+as\s+/);
      if (pieces[0]) named.add((pieces[1] || pieces[0]).trim());
    }
  }
  return { named, hasDefault: /export\s+default\b/.test(source) };
}

test("all relative ES module imports resolve to existing exports", () => {
  const imports = [];
  for (const file of listModules(join(frontendRoot, "src"))) {
    const source = readFileSync(file, "utf8");
    const pattern = /import\s+([\s\S]*?)\s+from\s+["'](\.[^"']+)["']/g;
    for (const match of source.matchAll(pattern)) {
      const clause = match[1].trim();
      const target = resolve(dirname(file), match[2]);
      assert.ok(existsSync(target), `${file} imports missing module ${match[2]}`);
      const exports = moduleExports(readFileSync(target, "utf8"));
      const braceMatch = clause.match(/\{([\s\S]*?)\}/);
      if (braceMatch) {
        for (const part of braceMatch[1].split(",")) {
          const original = part.trim().split(/\s+as\s+/)[0].trim();
          if (original) {
            assert.ok(exports.named.has(original), `${file} imports missing export ${original} from ${match[2]}`);
          }
        }
      }
      if (!clause.startsWith("{") && !clause.startsWith("*")) {
        const defaultName = clause.replace(/\{[\s\S]*\}/, "").replace(",", "").trim();
        if (defaultName) {
          assert.ok(exports.hasDefault, `${file} default-imports ${defaultName} but ${match[2]} has no default export`);
        }
      }
      imports.push({ file, target });
    }
  }
  assert.ok(imports.length > 40);
});

test("the frontend contains no CDN or forbidden third-party branding", () => {
  const files = [];
  const walk = (dir) => {
    for (const name of readdirSync(dir, { withFileTypes: true })) {
      const full = join(dir, name.name);
      if (name.isDirectory()) walk(full);
      else if (full.endsWith(".js") || full.endsWith(".css") || full.endsWith(".html")) files.push(full);
    }
  };
  walk(join(frontendRoot, "src"));
  for (const file of files) {
    const source = readFileSync(file, "utf8");
    assert.doesNotMatch(source, /VoiceStudio/i, `${file} contains forbidden branding`);
    assert.doesNotMatch(source, /cdn\.|unpkg\.com|jsdelivr|googleapis\.com/i, `${file} references a CDN`);
  }
});
