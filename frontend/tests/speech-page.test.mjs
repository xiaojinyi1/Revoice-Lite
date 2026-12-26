import test from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const speechPath = fileURLToPath(new URL("../src/pages/speech.js", import.meta.url));
const appPath = fileURLToPath(new URL("../src/app.js", import.meta.url));
const source = existsSync(speechPath) ? readFileSync(speechPath, "utf8") : "";
const appSource = readFileSync(appPath, "utf8");

const REQUIRED_IDS = [
  "speech-form",
  "speech-voice",
  "speech-voice-warning",
  "speech-text",
  "speech-char-count",
  "speech-text-limit",
  "speech-submit",
  "speech-status",
  "speech-error",
  "speech-history",
];

test("speech page module exists and exports renderSpeechPage", () => {
  assert.ok(source.length > 0, "frontend/src/pages/speech.js must exist");
  assert.match(source, /export async function renderSpeechPage\b/);
});

test("speech page static markup declares every required DOM contract id", () => {
  for (const id of REQUIRED_IDS) {
    assert.match(source, new RegExp(`id="${id}"`), `speech.js missing id="${id}"`);
  }
  // The shell must be present in the page's static template, not only built ad hoc in a script.
  for (const id of ["speech-form", "speech-voice", "speech-text", "speech-submit", "speech-history"]) {
    assert.ok(source.includes(`id="${id}"`), `speech.js missing static markup for #${id}`);
  }
});

test("speech page calls the standalone speech API helpers and watchTask", () => {
  assert.match(source, /api\.listVoices\(/);
  assert.match(source, /api\.listSpeechGenerations\(/);
  assert.match(source, /api\.createSpeechGeneration\(/);
  assert.match(source, /api\.speechAudioUrl\(/);
  assert.match(source, /watchTask\(/);
});

test("speech page loads voices and history together and uses shared speech helpers", () => {
  assert.match(source, /Promise\.allSettled\(\s*\[\s*api\.listVoices\(false\),\s*api\.listSpeechGenerations\(50\),?\s*\]\s*\)/);
  assert.match(source, /speechFormState\(/);
  assert.match(source, /speechHistoryPreview\(/);
  assert.match(source, /!voice\.deleted\s*&&\s*!voice\.deleted_at/);
  assert.match(source, /speech_max_chars/);
});

test("speech history items render audio and a download anchor via speechAudioUrl", () => {
  assert.match(source, /data-speech-id/);
  assert.match(source, /<audio[^>]*class="tts-audio"[^>]*controls/);
  assert.match(source, /download="\$\{esc\([^}]*download_name[^}]*\)\}"/);
  assert.match(source, /href="\$\{esc\(api\.speechAudioUrl\(/);
});

test("speech page returns a cleanup function that stops the task watcher", () => {
  const cleanupStart = source.lastIndexOf("return () => {");
  assert.notEqual(cleanupStart, -1, "renderSpeechPage must return a cleanup function");
  const cleanup = source.slice(cleanupStart);
  assert.match(cleanup, /if \(stopWatch\) \{\s*stopWatch\(\);\s*stopWatch = null;\s*\}/);
});

test("speech page never references project, dubbing or transcript sources", () => {
  assert.ok(source.length > 0, "frontend/src/pages/speech.js must exist");
  assert.doesNotMatch(source, /api\.dub/);
  assert.doesNotMatch(source, /dub-media/);
  assert.doesNotMatch(source, /projectHash/);
  assert.doesNotMatch(source, /transcript/);
});

test("app.js registers the speech page and the nav item after voices", () => {
  assert.match(appSource, /import \{ renderSpeechPage \} from "\.\/pages\/speech\.js";/);
  assert.match(appSource, /speech:\s*renderSpeechPage/);
  assert.match(appSource, /\{\s*name:\s*"speech",\s*href:\s*"#\/speech",\s*label:\s*"nav\.speech"\s*\}/);
  const pagesBlock = appSource.match(/const PAGES = \{[\s\S]*?\};/);
  assert.ok(pagesBlock, "app.js must define PAGES");
  assert.match(pagesBlock[0], /speech:\s*renderSpeechPage/);
  const navBlock = appSource.match(/const NAV_ITEMS = \[[\s\S]*?\];/);
  assert.ok(navBlock, "app.js must define NAV_ITEMS");
  const voicesIndex = navBlock[0].indexOf('"#/voices"');
  const speechIndex = navBlock[0].indexOf('"#/speech"');
  assert.ok(voicesIndex !== -1, "NAV_ITEMS missing voices");
  assert.ok(speechIndex !== -1, "NAV_ITEMS missing #/speech");
  assert.ok(speechIndex > voicesIndex, "speech nav item must come after voices");
});
