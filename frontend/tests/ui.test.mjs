import test from "node:test";
import assert from "node:assert/strict";
import {
  LOCALES,
  getLanguage,
  setLanguage,
  t,
} from "../src/i18n.js";
import {
  aiStatusLabel,
  alertHtml,
  artifactKindLabel,
  asrStatusLabel,
  badgeHtml,
  degradationHtml,
  degradationMessage,
  evidenceCountsText,
  languageLabel,
  mediaKindLabel,
  normalizeReportEvidence,
  parseTaskPayload,
  parseTaskResult,
  progressHtml,
  qualityIssueHtml,
  qualityIssueMessage,
  reportStatusLabel,
  severityLabel,
  taskErrorText,
  taskStatusLabelFor,
  taskTypeLabelFor,
  verdictLabel,
  verdictTone,
} from "../src/ui.js";

test("badges, alerts, and progress escape dynamic text", () => {
  assert.match(badgeHtml("<x>", "ok"), /badge-ok/);
  assert.match(badgeHtml("<x>", "ok"), /&lt;x&gt;/);
  assert.match(badgeHtml("x", "not-a-tone"), /badge-neutral/);
  assert.match(alertHtml("a & b", "warn"), /alert-warn/);
  assert.match(alertHtml("a & b", "warn"), /a &amp; b/);
  assert.match(progressHtml(150), /aria-valuenow="100"/);
  assert.match(progressHtml(-5), /aria-valuenow="0"/);
});

test("task and artifact labels resolve per locale", () => {
  assert.equal(taskStatusLabelFor("running", "en"), LOCALES.en["tasks.status.running"]);
  assert.equal(taskStatusLabelFor("interrupted", "ja"), LOCALES.ja["tasks.status.interrupted"]);
  assert.equal(taskTypeLabelFor("quality", "zh-CN"), LOCALES["zh-CN"]["tasks.type.quality"]);
  assert.equal(artifactKindLabel("dubbed_video", "en"), LOCALES.en["artifacts.kind.dubbed_video"]);
  assert.equal(artifactKindLabel("custom_kind", "en"), "custom_kind");
  assert.equal(languageLabel("auto", "zh-CN"), LOCALES["zh-CN"]["projects.autoLanguage"]);
  assert.equal(languageLabel("ja", "en"), LOCALES.en["language.ja"]);
  assert.equal(languageLabel("fr", "en"), "fr");
  assert.equal(mediaKindLabel("video", "en"), LOCALES.en["media.video"]);
});

test("quality status labels resolve known keys and preserve unknown values", () => {
  assert.equal(severityLabel("warning", "en"), LOCALES.en["severity.warn"]);
  assert.equal(verdictLabel("pass", "ja"), LOCALES.ja["verdict.pass"]);
  assert.equal(verdictTone("fail"), "danger");
  assert.equal(aiStatusLabel("unconfigured", "en"), LOCALES.en["quality.aiStatus.unconfigured"]);
  assert.equal(reportStatusLabel("degraded", "en"), LOCALES.en["quality.status.degraded"]);
  assert.equal(asrStatusLabel("skipped", "en"), LOCALES.en["quality.asrStatus.skipped"]);
  assert.equal(asrStatusLabel("other", "en"), "other");
});

test("quality issues and degradations localize by code and escape fallback text", () => {
  assert.equal(
    qualityIssueMessage({ code: "EMPTY_TEXT", message: "fallback" }, "ja"),
    LOCALES.ja["quality.rule.EMPTY_TEXT"],
  );
  assert.equal(
    qualityIssueMessage({ message_key: "ASR_MISMATCH", message: "fallback" }, "en"),
    LOCALES.en["quality.rule.ASR_MISMATCH"],
  );
  assert.equal(qualityIssueMessage({ code: "FUTURE_CODE", message: "raw <text>" }, "en"), "raw <text>");
  assert.match(
    qualityIssueHtml({ code: "FUTURE_CODE", severity: "fail", message: "<script>x</script>" }, "en"),
    /&lt;script&gt;x&lt;\/script&gt;/,
  );
  assert.equal(
    degradationMessage({ code: "AI_FAILED", message: "raw" }, "en"),
    LOCALES.en["quality.degrade.AI_FAILED"],
  );
  assert.match(degradationHtml({ code: "AI_FAILED", severity: "error" }, "en"), /issue-danger/);
  assert.equal(degradationMessage({ code: "NEW_CODE", message: "raw" }, "en"), "raw");
});

test("task errors, payloads, and results are parsed safely", () => {
  const previous = getLanguage();
  try {
    setLanguage("en", { persist: false });
    assert.equal(taskErrorText({ error_code: "NO_MEDIA" }), LOCALES.en["errors.NO_MEDIA"]);
    assert.equal(taskErrorText({ error_code: "SOMETHING_NEW", error_message: "raw" }), "raw");
    assert.equal(taskErrorText(null), "");
  } finally {
    setLanguage(previous, { persist: false });
  }
  assert.deepEqual(parseTaskPayload({ payload: '{"a":1}' }), { a: 1 });
  assert.deepEqual(parseTaskPayload({ payload: { a: 2 } }), { a: 2 });
  assert.deepEqual(parseTaskPayload({ payload: "{bad" }), {});
  assert.deepEqual(parseTaskResult({ result: '{"ok":true}' }), { ok: true });
  assert.deepEqual(parseTaskResult({ result: { ok: false } }), { ok: false });
  assert.equal(parseTaskResult({ result: null }), null);
});

test("report evidence normalization provides safe defaults and counts", () => {
  const empty = normalizeReportEvidence(undefined);
  assert.deepEqual(empty.requested, { vision: false, audio: false });
  assert.deepEqual(empty.capabilities, { vision: false, audio: false });
  assert.deepEqual(empty.images, []);
  assert.deepEqual(empty.audioClips, []);
  assert.deepEqual(empty.degradations, []);
  assert.equal(empty.cleared, false);
  const report = {
    evidence: {
      modalities: {
        requested: { vision: true, audio: false },
        capabilities: { vision: true, audio: true },
        counts: { images: 2, audio_clips: 1 },
      },
      images: [{ filename: "a.jpg" }],
      audio_clips: [{ filename: "b.wav" }],
      degradations: [{ code: "AI_FAILED" }],
      cleared: true,
    },
  };
  const normalized = normalizeReportEvidence(report.evidence);
  assert.equal(normalized.images.length, 1);
  assert.equal(normalized.audioClips.length, 1);
  assert.equal(normalized.requested.vision, true);
  assert.equal(normalized.capabilities.audio, true);
  assert.equal(normalized.cleared, true);
  const countsText = evidenceCountsText(report, "en");
  assert.equal(
    countsText,
    t("quality.evidenceSummary", { images: 2, clips: 1 }, "en"),
  );
});
