#!/usr/bin/env node
/**
 * Development helper: list literal i18n keys referenced by the frontend that
 * are missing from the English (base) locale. Static analysis only; dynamic
 * keys are checked by the page-level tests and manual review.
 */
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { LOCALES, validateLocales } from "../src/i18n.js";

const here = path.dirname(fileURLToPath(import.meta.url));
const sourceRoot = path.resolve(here, "../src");

function walk(dir, files = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) walk(full, files);
    else if (entry.name.endsWith(".js")) files.push(full);
  }
  return files;
}

const used = new Map();
for (const file of walk(sourceRoot)) {
  const text = fs.readFileSync(file, "utf8");
  const patterns = [
    /\bt\(\s*"([^"\n$]+)"/g,
    /\bt\(\s*'([^'\n$]+)'/g,
    /\bt\(\s*`([^`\n$]+)`/g,
    /hasTranslation\([^,]+,\s*"([^"\n$]+)"/g,
    /hasTranslation\([^,]+,\s*'([^'\n$]+)'/g,
  ];
  for (const pattern of patterns) {
    for (const match of text.matchAll(pattern)) {
      const key = match[1];
      if (!used.has(key)) used.set(key, []);
      const relative = path.relative(sourceRoot, file).replace(/\\/g, "/");
      used.get(key).push(relative);
    }
  }
}

const enKeys = new Set(Object.keys(LOCALES.en));
const missing = [...used.keys()]
  .filter((key) => !key.endsWith(".") && !enKeys.has(key))
  .sort();
const localeIssues = validateLocales();

if (localeIssues.length) {
  console.error("Locale parity problems:");
  for (const issue of localeIssues) console.error(`  - ${issue}`);
}
if (missing.length) {
  console.error(`Missing keys in en.js (${missing.length}):`);
  for (const key of missing) {
    console.error(`  - ${key} (used in ${used.get(key).join(", ")})`);
  }
}
if (!localeIssues.length && !missing.length) {
  console.log(`i18n usage OK: ${used.size} literal keys checked, ${enKeys.size} English keys available.`);
}
process.exitCode = localeIssues.length || missing.length ? 1 : 0;
