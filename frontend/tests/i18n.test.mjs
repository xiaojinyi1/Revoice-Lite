import test from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import {
  DEFAULT_LOCALE,
  FALLBACK_LOCALE,
  LANGUAGE_STORAGE_KEY,
  LOCALES,
  SUPPORTED_LOCALES,
  getLanguage,
  hasTranslation,
  initI18n,
  localizeError,
  setLanguage,
  t,
  validateLocales,
} from "../src/i18n.js";

const frontendRoot = fileURLToPath(new URL("../", import.meta.url));

function walk(dir) {
  const files = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) files.push(...walk(full));
    else if (full.endsWith(".js")) files.push(full);
  }
  return files;
}

const dynamicGroups = {
  "tasks.status.": ["queued", "running", "cancelling", "succeeded", "failed", "cancelled", "interrupted"],
  "tasks.type.": [
    "project_import",
    "transcribe",
    "translate",
    "dub",
    "quality",
    "match",
    "subtitle_export",
    "backup",
    "media_delete",
  ],
  "project.tabs.": ["media", "transcript", "translate", "dub", "quality", "match", "artifacts"],
  "providers.protocol.": ["openai_responses", "openai_chat", "custom_http"],
  "providers.protocolShort.": ["openai_chat", "openai_responses", "custom_http"],
  "providers.role.": ["translation", "quality", "match"],
  "providers.presetNote.": ["qwen", "gemini", "zhipu", "ollama"],
  "data.backupKind.": ["database", "full"],
  "data.engineMode.": ["fake", "real"],
  "data.workerMode.": ["inline", "external", "disabled"],
  "language.": ["zh-CN", "en", "ja"],
  "artifacts.kind.": [
    "subtitle_source_srt",
    "subtitle_source_vtt",
    "subtitle_source_txt",
    "subtitle_translation_srt",
    "subtitle_translation_vtt",
    "subtitle_translation_txt",
    "dubbed_video",
    "dub_subtitles",
    "dub_track",
    "tts_track",
    "quality_report_json",
    "quality_report_md",
    "match_report_json",
    "match_report_md",
  ],
  "quality.rule.": [
    "SEGMENT_RANGE_INVALID",
    "SEGMENT_OVERLAP",
    "EMPTY_TEXT",
    "UNTRANSLATED_SEGMENT",
    "SEGMENT_NOT_RENDERED",
    "AUDIO_MISSING",
    "AUDIO_INVALID",
    "DURATION_TRUNCATED",
    "DURATION_OVERFLOW",
    "ASR_MISMATCH",
  ],
  "quality.degrade.": [
    "ASR_FAILED",
    "NO_QUALITY_PROVIDER",
    "CAPABILITY_DISABLED",
    "NO_EVIDENCE_SAMPLED",
    "EVIDENCE_EXTRACTION_FAILED",
    "AI_FAILED",
  ],
  "quality.status.": ["complete", "degraded"],
  "quality.aiStatus.": ["succeeded", "failed", "skipped", "unconfigured"],
  "quality.asrStatus.": ["ok", "degraded", "skipped"],
  "quality.source.": ["rule", "asr", "ai"],
  "match.status.": ["complete", "degraded"],
  "match.aiStatus.": ["succeeded", "failed", "unconfigured"],
  "match.verdict.": ["match", "partial", "mismatch"],
  "match.category.": ["none", "content", "timing", "visual", "audio"],
  "match.severity.": ["info", "warn", "fail"],
  "match.check.": [
    "EMPTY_TEXT",
    "SEGMENT_OUTSIDE_VIDEO",
    "SEGMENT_ENDS_AFTER_VIDEO",
    "SPEECH_ENDS_EARLY",
    "TIMELINE_ESTIMATED",
  ],
  "match.degrade.": [
    "NO_MATCH_PROVIDER",
    "CAPABILITY_DISABLED",
    "VISION_DISABLED",
    "AUDIO_DISABLED",
    "NO_EVIDENCE_SAMPLED",
    "EVIDENCE_EXTRACTION_FAILED",
    "AI_FAILED",
  ],
  "match.timeline.": ["transcription", "estimated", "tts"],
  "match.sourceValue.": ["transcription", "text"],
  "match.dimension.": ["semantic", "timing", "visual", "audio"],
};

test("all three locales have identical, non-empty keys", () => {
  assert.deepEqual(validateLocales(), []);
  for (const locale of SUPPORTED_LOCALES) {
    assert.ok(Object.keys(LOCALES[locale]).length > 700, `${locale} has a full table`);
  }
});

test("dynamic key groups used by the UI are complete", () => {
  for (const [prefix, suffixes] of Object.entries(dynamicGroups)) {
    for (const suffix of suffixes) {
      for (const locale of SUPPORTED_LOCALES) {
        assert.ok(
          hasTranslation(locale, `${prefix}${suffix}`),
          `${locale} is missing ${prefix}${suffix}`,
        );
      }
    }
  }
});

test("every literal t() key in source exists in all locales", () => {
  const used = new Set();
  for (const file of walk(join(frontendRoot, "src"))) {
    const source = readFileSync(file, "utf8");
    for (const match of source.matchAll(/\bt\(\s*["'`]([A-Za-z0-9_.-]+)["'`]/g)) {
      used.add(match[1]);
    }
  }
  assert.ok(used.size > 300, "expected a substantial set of literal keys");
  for (const key of used) {
    if (key.endsWith(".")) continue;
    for (const locale of SUPPORTED_LOCALES) {
      assert.ok(hasTranslation(locale, key), `${locale} is missing literal key ${key}`);
    }
  }
});

test("interpolation substitutes values and leaves unknown placeholders intact", () => {
  const full = t("quality.evidenceSummary", { images: 2, clips: 3 }, "en");
  assert.match(full, /2/);
  assert.match(full, /3/);
  const partial = t("quality.evidenceSummary", { images: 2 }, "en");
  assert.match(partial, /\{clips\}/);
  assert.equal(t("missing.key.for.test", {}, "en"), "missing.key.for.test");
});

test("unknown locales normalize to the default locale and missing keys stay raw", () => {
  assert.equal(t("common.save", undefined, "ja"), LOCALES.ja["common.save"]);
  assert.equal(hasTranslation("ja", "errors.NO_MEDIA"), true);
  assert.equal(t("common.save", undefined, "xx"), LOCALES[DEFAULT_LOCALE]["common.save"]);
  assert.equal(t("missing.key.for.test", undefined, "xx"), "missing.key.for.test");
});

test("language selection reads localStorage and setLanguage persists to it", () => {
  const storage = new Map();
  globalThis.localStorage = {
    getItem: (key) => (storage.has(key) ? storage.get(key) : null),
    setItem: (key, value) => storage.set(key, String(value)),
  };
  try {
    storage.set(LANGUAGE_STORAGE_KEY, "ja");
    initI18n();
    assert.equal(getLanguage(), "ja");
    setLanguage("en");
    assert.equal(getLanguage(), "en");
    assert.equal(storage.get(LANGUAGE_STORAGE_KEY), "en");
    setLanguage("zh-CN", { persist: false });
    assert.equal(storage.get(LANGUAGE_STORAGE_KEY), "en");
    assert.throws(() => setLanguage("fr"));
  } finally {
    setLanguage(DEFAULT_LOCALE, { persist: false });
    delete globalThis.localStorage;
  }
});

test("localizeError prefers known error codes then falls back to the message", () => {
  assert.equal(
    localizeError({ code: "NO_MEDIA", message: "backend text" }, "en"),
    LOCALES.en["errors.NO_MEDIA"],
  );
  assert.equal(localizeError({ code: "UNKNOWN_TEST_CODE", message: "backend text" }, "en"), "backend text");
  assert.equal(localizeError({}, "en"), LOCALES[FALLBACK_LOCALE]["errors.UNKNOWN"]);
  assert.equal(localizeError("plain error", "en"), "plain error");
});
