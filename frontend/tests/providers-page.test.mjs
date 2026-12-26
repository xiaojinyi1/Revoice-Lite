import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";

const source = await readFile(new URL("../src/pages/providers.js", import.meta.url), "utf8");

test("provider page uses a two-step picker instead of preset grids and role bindings", () => {
  assert.match(source, /id="provider-picker"/);
  assert.match(source, /data-action="pick-preset"/);
  assert.match(source, /data-action="pick-custom"/);
  assert.doesNotMatch(source, /data-role-toggle/);
  assert.doesNotMatch(source, /id="bindings-area"/);
  assert.doesNotMatch(source, /id="provider-presets"/);
  assert.doesNotMatch(source, /id="preset-list"/);
});

test("provider deletion fetches bindings before confirming", () => {
  const start = source.indexOf("async function deleteProvider");
  assert.notEqual(start, -1);
  const nextFunction = source.indexOf("\n  async function ", start + 1);
  const body = source.slice(start, nextFunction === -1 ? undefined : nextFunction);
  assert.match(body, /await api\.getBindings\(\)/);
  assert.match(body, /rolesForProvider\(/);
});
