import test from "node:test";
import assert from "node:assert/strict";
import {
  SPEECH_PREVIEW_CHARS,
  speechCharCount,
  speechFormState,
  speechHistoryPreview,
} from "../src/speech-utils.js";
import { LOCALES, SUPPORTED_LOCALES, hasTranslation } from "../src/i18n.js";

test("speechCharCount counts Unicode code points rather than UTF-16 units", () => {
  assert.equal(speechCharCount("😀"), 1);
  assert.equal(speechCharCount("a😀b"), 3);
  assert.equal(speechCharCount("字".repeat(10_001)), 10_001);
  assert.equal(speechCharCount(""), 0);
});

test("speechCharCount safely stringifies non-string input", () => {
  assert.equal(speechCharCount(null), 0);
  assert.equal(speechCharCount(undefined), 0);
  assert.equal(speechCharCount(3.14), 4);
  assert.equal(speechCharCount(123), 3);
});

test("speechFormState requires a voice and non-empty text", () => {
  const noVoice = speechFormState({ voiceId: "", text: "hello" });
  assert.equal(noVoice.chars, 5);
  assert.equal(noVoice.empty, false);
  assert.equal(noVoice.overLimit, false);
  assert.equal(noVoice.canSubmit, false);

  assert.equal(speechFormState({ voiceId: "v1", text: "hello" }).canSubmit, true);
  assert.deepEqual(speechFormState(), {
    chars: 0,
    empty: true,
    overLimit: false,
    canSubmit: false,
  });
});

test("speechFormState treats whitespace-only text as empty", () => {
  for (const text of ["   ", "\t\n", "\u3000\u00a0"]) {
    const state = speechFormState({ voiceId: "v1", text });
    assert.equal(state.empty, true);
    assert.equal(state.canSubmit, false);
  }
  assert.equal(speechFormState({ voiceId: "v1", text: null }).empty, true);
});

test("speechFormState enforces the code-point limit at exactly 10,000", () => {
  const atLimit = speechFormState({ voiceId: "v1", text: "字".repeat(10_000) });
  assert.equal(atLimit.chars, 10_000);
  assert.equal(atLimit.overLimit, false);
  assert.equal(atLimit.canSubmit, true);

  const over = speechFormState({ voiceId: "v1", text: "字".repeat(10_001) });
  assert.equal(over.chars, 10_001);
  assert.equal(over.empty, false);
  assert.equal(over.overLimit, true);
  assert.equal(over.canSubmit, false);

  const emoji = speechFormState({ voiceId: "v1", text: "😀".repeat(10_001) });
  assert.equal(emoji.chars, 10_001);
  assert.equal(emoji.overLimit, true);
  assert.equal(emoji.canSubmit, false);
});

test("speechFormState honors custom maxChars and disables submission while busy", () => {
  const custom = speechFormState({ voiceId: "v1", text: "hello!", maxChars: 5 });
  assert.equal(custom.overLimit, true);
  assert.equal(custom.canSubmit, false);

  const busy = speechFormState({ voiceId: "v1", text: "hello", busy: true });
  assert.equal(busy.empty, false);
  assert.equal(busy.overLimit, false);
  assert.equal(busy.canSubmit, false);
});

test("speechHistoryPreview truncates after 200 code points and appends an ellipsis", () => {
  assert.equal(SPEECH_PREVIEW_CHARS, 200);
  const result = speechHistoryPreview("字".repeat(201));
  assert.equal(result.truncated, true);
  assert.equal(result.preview.endsWith("…"), true);
  assert.equal(Array.from(result.preview).length, 201);
  assert.equal(Array.from(result.preview.slice(0, -1)).length, 200);
  assert.equal(result.preview, `${"字".repeat(200)}…`);
});

test("speechHistoryPreview keeps short text unchanged", () => {
  assert.deepEqual(speechHistoryPreview("short text"), {
    preview: "short text",
    truncated: false,
  });
  const exact = "字".repeat(200);
  assert.deepEqual(speechHistoryPreview(exact), { preview: exact, truncated: false });
  assert.deepEqual(speechHistoryPreview(""), { preview: "", truncated: false });
});

test("speechHistoryPreview slices by code point and handles non-string input", () => {
  assert.deepEqual(speechHistoryPreview("😀😀😀", 2), {
    preview: "😀😀…",
    truncated: true,
  });
  assert.deepEqual(speechHistoryPreview("😀😀", 2), { preview: "😀😀", truncated: false });
  assert.deepEqual(speechHistoryPreview(null), { preview: "", truncated: false });
  assert.deepEqual(speechHistoryPreview(undefined), { preview: "", truncated: false });
  assert.deepEqual(speechHistoryPreview(3.14), { preview: "3.14", truncated: false });
});

test("every new speech locale key exists in all supported locales", () => {
  const keys = [
    "nav.speech",
    "speech.title",
    "speech.desc",
    "speech.voiceLabel",
    "speech.voicePlaceholder",
    "speech.noVoice",
    "speech.addVoice",
    "speech.textLabel",
    "speech.textPlaceholder",
    "speech.textCount",
    "speech.textTooLong",
    "speech.generate",
    "speech.generating",
    "speech.queued",
    "speech.completed",
    "speech.failed",
    "speech.historyTitle",
    "speech.historyEmpty",
    "speech.showFullText",
    "speech.duration",
    "speech.download",
    "speech.audioLabel",
    "tasks.type.speech",
    "errors.SPEECH_TEXT_REQUIRED",
    "errors.SPEECH_TEXT_TOO_LONG",
    "errors.SPEECH_GENERATION_NOT_FOUND",
    "errors.SPEECH_AUDIO_NOT_FOUND",
  ];
  assert.equal(keys.length, 27);
  for (const locale of SUPPORTED_LOCALES) {
    for (const key of keys) {
      assert.ok(hasTranslation(locale, key), `${locale} is missing ${key}`);
      assert.equal(typeof LOCALES[locale][key], "string", `${locale} ${key} must be a string`);
      assert.ok(LOCALES[locale][key].trim().length > 0, `${locale} ${key} must not be empty`);
    }
  }
});
