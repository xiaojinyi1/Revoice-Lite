import { getLanguage, hasTranslation, t } from "./i18n.js";
import { esc, formatTime, shortId } from "./utils.js";

export function badgeHtml(label, tone = "neutral") {
  const safeTone = ["neutral", "ok", "warn", "danger", "info", "accent"].includes(tone) ? tone : "neutral";
  return `<span class="badge badge-${safeTone}">${esc(label)}</span>`;
}

export function progressHtml(progress, label = undefined) {
  const value = Math.max(0, Math.min(100, Number(progress) || 0));
  const aria = label ? ` aria-label="${esc(label)}"` : "";
  return `<div class="progress" role="progressbar" aria-valuenow="${value}" aria-valuemin="0" aria-valuemax="100"${aria}><span style="width:${value}%"></span></div>`;
}

export function alertHtml(message, tone = "danger") {
  const safeTone = ["info", "warn", "danger", "ok"].includes(tone) ? tone : "info";
  return `<div class="alert alert-${safeTone}" role="${safeTone === "danger" ? "alert" : "status"}">${esc(message)}</div>`;
}

export function emptyHtml(title, body = "") {
  return `<div class="empty"><strong>${esc(title)}</strong>${body ? `<p class="muted">${esc(body)}</p>` : ""}</div>`;
}

export function statusTone(status) {
  switch (status) {
    case "succeeded":
    case "complete":
    case "ok":
    case "pass":
      return "ok";
    case "running":
    case "queued":
    case "cancelling":
      return "info";
    case "warn":
    case "degraded":
    case "interrupted":
      return "warn";
    case "failed":
    case "fail":
    case "cancelled":
      return "danger";
    default:
      return "neutral";
  }
}

export function taskStatusLabel(status) {
  const key = `tasks.status.${status}`;
  return hasTranslation(getLanguage(), key) ? t(key) : String(status || "");
}

export function taskTypeLabel(type) {
  const key = `tasks.type.${type}`;
  return hasTranslation(getLanguage(), key) ? t(key) : String(type || "");
}

export function taskStatusLabelFor(status, lang = getLanguage()) {
  const key = `tasks.status.${status}`;
  return hasTranslation(lang, key) ? t(key, undefined, lang) : String(status || "");
}

export function taskTypeLabelFor(type, lang = getLanguage()) {
  const key = `tasks.type.${type}`;
  return hasTranslation(lang, key) ? t(key, undefined, lang) : String(type || "");
}

export function artifactKindLabel(kind, lang = getLanguage()) {
  const key = `artifacts.kind.${kind}`;
  return hasTranslation(lang, key) ? t(key, undefined, lang) : String(kind || "");
}

export function voiceLanguageLabel(language, lang = getLanguage()) {
  return languageLabel(language, lang);
}

export function languageLabel(language, lang = getLanguage()) {
  if (!language || language === "auto") {
    return hasTranslation(lang, "projects.autoLanguage")
      ? t("projects.autoLanguage", undefined, lang)
      : String(language || "");
  }
  const key = `language.${language}`;
  return hasTranslation(lang, key) ? t(key, undefined, lang) : String(language);
}

export function mediaKindLabel(kind, lang = getLanguage()) {
  const key = `media.${kind}`;
  return hasTranslation(lang, key) ? t(key, undefined, lang) : String(kind || "");
}

export function backendKindLabel(kind, lang = getLanguage()) {
  const key = `data.kind.${kind}`;
  return hasTranslation(lang, key) ? t(key, undefined, lang) : String(kind || "");
}

export function severityTone(severity) {
  switch (String(severity || "").toLowerCase()) {
    case "fail":
    case "error":
      return "danger";
    case "warn":
    case "warning":
      return "warn";
    case "info":
      return "info";
    default:
      return "neutral";
  }
}

export function severityLabel(severity, lang = getLanguage()) {
  const raw = String(severity || "").toLowerCase();
  const key = `severity.${raw}`;
  if (hasTranslation(lang, key)) return t(key, undefined, lang);
  const key2 = `severity.${raw === "warning" ? "warn" : raw === "error" ? "fail" : raw}`;
  return hasTranslation(lang, key2) ? t(key2, undefined, lang) : raw;
}

export function verdictTone(verdict) {
  switch (verdict) {
    case "pass":
      return "ok";
    case "warn":
      return "warn";
    case "fail":
      return "danger";
    default:
      return "neutral";
  }
}

export function verdictLabel(verdict, lang = getLanguage()) {
  const key = `verdict.${verdict}`;
  return hasTranslation(lang, key) ? t(key, undefined, lang) : String(verdict || "");
}

export function aiStatusLabel(status, lang = getLanguage()) {
  const key = `quality.aiStatus.${status}`;
  return hasTranslation(lang, key) ? t(key, undefined, lang) : String(status || "");
}

export function reportStatusLabel(status, lang = getLanguage()) {
  const key = `quality.status.${status}`;
  return hasTranslation(lang, key) ? t(key, undefined, lang) : String(status || "");
}

export function asrStatusLabel(status, lang = getLanguage()) {
  const key = `quality.asrStatus.${status}`;
  return hasTranslation(lang, key) ? t(key, undefined, lang) : String(status || "");
}

export function issueSourceLabel(source, lang = getLanguage()) {
  const key = `quality.source.${source}`;
  return hasTranslation(lang, key) ? t(key, undefined, lang) : String(source || "");
}

export function qualityIssueMessage(issue, lang = getLanguage()) {
  if (!issue || typeof issue !== "object") return "";
  const code = issue.message_key || issue.code;
  if (code) {
    const key = `quality.rule.${code}`;
    if (hasTranslation(lang, key)) return t(key, issue.params || undefined, lang);
  }
  return issue.message || issue.code || "";
}

export function degradationMessage(item, lang = getLanguage()) {
  if (!item || typeof item !== "object") return "";
  if (item.code) {
    const key = `quality.degrade.${item.code}`;
    if (hasTranslation(lang, key)) return t(key, item.params || undefined, lang);
  }
  return item.message || item.code || "";
}

export function qualityIssueHtml(issue, lang = getLanguage()) {
  const sev = String(issue.severity || "info");
  const parts = [];
  parts.push(badgeHtml(severityLabel(sev, lang), severityTone(sev)));
  if (issue.source) parts.push(badgeHtml(issueSourceLabel(issue.source, lang), "neutral"));
  if (issue.idx !== undefined && issue.idx !== null) {
    parts.push(`<span class="muted small">${esc(t("quality.segment", { n: Number(issue.idx) + 1 }, lang))}</span>`);
  }
  return `
    <li class="issue issue-${severityTone(sev)}">
      <div class="row wrap">${parts.join("")}</div>
      <p>${esc(qualityIssueMessage(issue, lang))}</p>
    </li>`;
}

export function degradationHtml(item, lang = getLanguage()) {
  const sev = String(item.severity || "warning");
  return `
    <li class="issue issue-${severityTone(sev)}">
      <div class="row wrap">
        ${badgeHtml(severityLabel(sev, lang), severityTone(sev))}
        ${item.modality ? `<span class="muted small">${esc(item.modality)}</span>` : ""}
      </div>
      <p>${esc(degradationMessage(item, lang))}</p>
    </li>`;
}

export function taskErrorText(task) {
  if (!task) return "";
  const code = task.error_code || task.errorCode;
  const message = task.error_message || task.errorMessage;
  if (code && hasTranslation(getLanguage(), `errors.${code}`)) return t(`errors.${code}`);
  return message || code || "";
}

export function compactTimestamp(ms) {
  return formatTime(ms);
}

export function shortIdentifier(identifier) {
  return shortId(identifier, 8);
}

export function parseTaskPayload(task) {
  if (!task) return {};
  if (typeof task.payload === "string") {
    try {
      return JSON.parse(task.payload);
    } catch {
      return {};
    }
  }
  return task.payload || {};
}

export function parseTaskResult(task) {
  if (!task) return null;
  if (typeof task.result === "string") {
    try {
      return JSON.parse(task.result);
    } catch {
      return task.result;
    }
  }
  return task.result ?? null;
}

export function normalizeReportEvidence(evidence) {
  const value = evidence && typeof evidence === "object" ? evidence : {};
  const modalities = value.modalities && typeof value.modalities === "object" ? value.modalities : {};
  const counts = modalities.counts && typeof modalities.counts === "object" ? modalities.counts : {};
  return {
    value,
    modalities,
    counts,
    requested: modalities.requested || { vision: false, audio: false },
    capabilities: modalities.capabilities || { vision: false, audio: false },
    images: Array.isArray(value.images) ? value.images : [],
    audioClips: Array.isArray(value.audio_clips) ? value.audio_clips : [],
    degradations: Array.isArray(value.degradations) ? value.degradations : [],
    cleared: Boolean(value.cleared),
  };
}

export function evidenceCountsText(report, lang = getLanguage()) {
  const { counts } = normalizeReportEvidence(report?.evidence);
  return t("quality.evidenceSummary", {
    images: counts.images ?? 0,
    clips: counts.audio_clips ?? 0,
  }, lang);
}
