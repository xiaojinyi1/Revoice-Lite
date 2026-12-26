import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { SUPPORTED_LOCALES, hasTranslation } from "../src/i18n.js";

const translateSource = await readFile(
  new URL("../src/pages/project-translate.js", import.meta.url),
  "utf8",
);
const dubSource = await readFile(new URL("../src/pages/project-dub.js", import.meta.url), "utf8");
const qualitySource = await readFile(
  new URL("../src/pages/project-quality.js", import.meta.url),
  "utf8",
);
const matchSource = await readFile(
  new URL("../src/pages/project-match.js", import.meta.url),
  "utf8",
);

function count(haystack, needle) {
  return haystack.split(needle).length - 1;
}

test("translation page renders its own binding selector with a single conditional provider link", () => {
  const importMatch = translateSource.match(
    /import\s*\{([\s\S]*?)\}\s*from\s*["']\.\.\/binding-selector\.js["']/,
  );
  assert.ok(importMatch, "translation page should import the shared binding selector helpers");
  for (const name of [
    "applyBindingSelection",
    "bindingOptionsHtml",
    "bindingSelectorState",
    "isBindingValid",
  ]) {
    assert.match(importMatch[1], new RegExp(`\\b${name}\\b`));
  }
  assert.match(translateSource, /Promise\.allSettled\(/);
  assert.match(translateSource, /api\.listProviders\(false\)/);
  assert.match(translateSource, /id="translate-binding"/);
  assert.match(translateSource, /data-binding-role="translation"/);
  assert.match(translateSource, /bindingOptionsHtml\(/);
  assert.match(translateSource, /bindingSelectorState\(/);
  assert.match(translateSource, /applyBindingSelection\(/);
  assert.match(translateSource, /providers\.addProviderLink/);
  assert.equal(count(translateSource, "#/providers"), 1);
  assert.match(translateSource, /bindingArea\.innerHTML =/);
});

test("dubbing warning points only at this project's translation tab", () => {
  assert.doesNotMatch(dubSource, /#\/providers/);
  assert.doesNotMatch(dubSource, /api\.listProviders/);
  assert.doesNotMatch(dubSource, /data-binding-role/);
  assert.match(dubSource, /projectHash\(projectId, "translate"\)/);
});

test("shared selector copy exists in all three locales", () => {
  const keys = [
    "providers.currentProvider",
    "providers.globalBindingHint",
    "providers.noAiOption",
    "providers.noEligibleProviders",
    "providers.addProviderLink",
  ];
  for (const key of keys) {
    for (const locale of SUPPORTED_LOCALES) {
      assert.ok(hasTranslation(locale, key), `${locale} is missing ${key}`);
    }
  }
});

test("quality and match pages render their own binding selectors", () => {
  for (const [role, source] of [["quality", qualitySource], ["match", matchSource]]) {
    const importMatch = source.match(
      /import\s*\{([\s\S]*?)\}\s*from\s*["']\.\.\/binding-selector\.js["']/,
    );
    assert.ok(importMatch, `${role} page should import the shared binding selector helpers`);
    for (const name of [
      "applyBindingSelection",
      "bindingOptionsHtml",
      "bindingSelectorState",
      "isBindingValid",
    ]) {
      assert.match(importMatch[1], new RegExp(`\\b${name}\\b`));
    }
    assert.match(source, /Promise\.allSettled\(/);
    assert.match(source, /api\.listProviders\(false\)/);
    assert.match(source, new RegExp(`id="${role}-binding"`));
    assert.match(source, new RegExp(`data-binding-role="${role}"`));
    assert.match(source, /bindingOptionsHtml\(/);
    assert.match(source, /bindingSelectorState\(/);
    assert.match(source, /applyBindingSelection\(/);
    assert.match(source, /providers\.noAiOption/);
    assert.match(source, /providers\.addProviderLink/);
    assert.equal(count(source, "#/providers"), 1);
    assert.match(source, /bindingArea\.innerHTML =/);
  }
  assert.match(qualitySource, /quality\.rulesOnly/);
  assert.match(matchSource, /match\.capabilityHint/);
  assert.match(matchSource, /match\.invalidBinding/);
});
