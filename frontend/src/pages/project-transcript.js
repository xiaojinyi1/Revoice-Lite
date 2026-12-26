import { api } from "../api.js";
import { projectHash } from "../core.js";
import { getLanguage, localizeError, t } from "../i18n.js";
import {
  alertHtml,
  badgeHtml,
  emptyHtml,
  languageLabel,
  taskErrorText,
} from "../ui.js";
import { esc, formatDate, formatDuration, formatTime } from "../utils.js";

function versionLabel(version) {
  const parts = [String(version.version_no ?? "")];
  if (version.is_current) parts.push(t("transcript.current"));
  else parts.push(t("transcript.history"));
  return `${t("transcript.version")} ${parts.join(" · ")}`;
}

function languageOptions(meta, selected, includeAuto = true) {
  const languages = Array.isArray(meta?.languages) ? meta.languages : [];
  const codes = languages.map((item) => (typeof item === "string" ? item : item.code)).filter(Boolean);
  const fallback = ["zh-CN", "en", "ja"];
  const list = codes.length ? codes : fallback;
  const options = [];
  if (includeAuto) {
    options.push(`<option value="auto"${selected === "auto" || !selected ? " selected" : ""}>${esc(t("transcript.auto"))}</option>`);
  }
  for (const code of list) {
    options.push(`<option value="${esc(code)}"${code === selected ? " selected" : ""}>${esc(languageLabel(code))}</option>`);
  }
  return options.join("");
}

export async function renderTranscriptTab(host, helpers) {
  const { projectId, project, ctx } = helpers;
  const query = ctx.route?.query || {};
  host.innerHTML = `<div class="row"><span class="spinner" aria-hidden="true"></span><span class="muted">${esc(t("common.loading"))}</span></div>`;

  let versions = [];
  let media = [];
  let voices = [];
  let loadError = null;

  try {
    const rows = await api.listTranscriptions(projectId);
    versions = Array.isArray(rows) ? rows : [];
  } catch (error) {
    loadError = error;
  }
  try {
    const rows = await api.listMedia(projectId);
    media = Array.isArray(rows) ? rows : [];
  } catch {
    media = [];
  }
  try {
    const rows = await api.listVoices(false);
    voices = Array.isArray(rows) ? rows : [];
  } catch {
    voices = [];
  }

  const activeVoices = voices.filter((voice) => !voice.deleted && !voice.deleted_at);
  const currentSummary = versions.find((item) => item.is_current) || null;
  let selected = versions.find((item) => item.id === query.version) || currentSummary || versions[0] || null;
  let version = null;
  if (selected) {
    try {
      version = await api.getTranscription(projectId, selected.id);
    } catch (error) {
      loadError = error;
    }
  }
  const isCurrent = Boolean(version?.is_current ?? selected?.is_current);

  let ttsVoiceId = query.voice && activeVoices.some((voice) => voice.id === query.voice)
    ? query.voice
    : (activeVoices[0]?.id || "");
  let ttsUseTranslation = query.use_translation !== "0";
  let ttsUseReferenceText = query.use_reference !== "0";
  let ttsHistory = [];
  let ttsHistoryError = null;

  function ttsLanguage() {
    const voice = activeVoices.find((item) => item.id === ttsVoiceId);
    if (ttsUseTranslation) {
      return project.target_language && project.target_language !== "auto"
        ? project.target_language
        : (voice?.language || "zh-CN");
    }
    return voice?.language || "zh-CN";
  }

  function resolvedText(segment) {
    if (ttsUseTranslation) {
      const translated = typeof segment.translated_text === "string" ? segment.translated_text.trim() : "";
      if (translated) return translated;
    }
    return typeof segment.text === "string" ? segment.text.trim() : "";
  }

  function parametersUseReference(generation) {
    if (generation?.parameters && typeof generation.parameters === "object") {
      return Boolean(generation.parameters.use_reference_text);
    }
    try {
      const parsed = JSON.parse(generation?.parameters_json || "{}");
      return Boolean(parsed.use_reference_text);
    } catch {
      return false;
    }
  }

  function matchingGeneration(segment) {
    if (!version?.id || !ttsVoiceId) return null;
    const expected = resolvedText(segment);
    if (!expected) return null;
    const language = ttsLanguage();
    return ttsHistory.find((generation) => {
      if (!generation) return false;
      if (generation.voice_id !== ttsVoiceId) return false;
      if (generation.segment_id !== segment.id) return false;
      if (generation.transcription_version_id && generation.transcription_version_id !== version.id) return false;
      if (generation.text_snapshot !== expected) return false;
      if (generation.text_language !== language) return false;
      return parametersUseReference(generation) === Boolean(ttsUseReferenceText);
    }) || null;
  }

  async function loadTtsHistory() {
    ttsHistory = [];
    ttsHistoryError = null;
    if (!isCurrent || !version || !ttsVoiceId) return;
    try {
      const rows = await api.listTtsHistory(projectId, { voice_id: ttsVoiceId, limit: 2000 });
      ttsHistory = Array.isArray(rows) ? rows : [];
    } catch (error) {
      ttsHistory = [];
      ttsHistoryError = error;
    }
  }

  await loadTtsHistory();

  function ttsSlotMarkup(segment) {
    if (!isCurrent) return "";
    const generation = matchingGeneration(segment);
    const audio = generation
      ? `<audio class="tts-audio" controls preload="none" src="${esc(api.segmentAudioUrl(projectId, segment.id, { generation_id: generation.id }))}"></audio>`
      : `<span class="muted small">${esc(t("tts.noAudio"))}</span>`;
    const generatedAt = generation
      ? `<span>${esc(t("common.createdAt"))}: ${esc(formatDate(generation.created_at, getLanguage()))}</span>`
      : "";
    return `
      <div class="tts-slot-inner stack">
        <div class="row row-between wrap">
          <div class="row wrap">${audio}</div>
          <div class="row wrap">
            <button type="button" class="btn btn-primary btn-sm" data-action="synthesize-segment"
              data-id="${esc(segment.id)}" ${ttsVoiceId ? "" : "disabled"}>
              ${esc(generation ? t("tts.regenerate") : t("tts.synthesize"))}
            </button>
            <button type="button" class="btn btn-ghost btn-sm" data-action="toggle-tts-history"
              data-id="${esc(segment.id)}" ${ttsVoiceId ? "" : "disabled"}>
              ${esc(t("tts.history"))}
            </button>
          </div>
        </div>
        ${generation ? `<div class="row wrap small muted">
          ${badgeHtml(generation.cache_hit ? t("tts.cacheHit") : generation.force ? t("tts.regenerated") : t("tts.generated"), generation.cache_hit ? "info" : generation.force ? "warn" : "neutral")}
          ${generation.force ? badgeHtml(t("tts.force"), "warn") : ""}
          <span>${esc(formatDuration(generation.duration_ms))}</span>
          ${generatedAt}
        </div>` : ""}
        <details class="tts-history" data-role="tts-history" hidden>
          <summary>${esc(t("tts.historyTitle"))}</summary>
          <div class="details-body" data-role="tts-history-body"></div>
        </details>
      </div>`;
  }

  function ttsPanelMarkup() {
    if (!isCurrent) {
      return `
        <div class="card stack" id="tts-panel">
          <h2 class="card-title">${esc(t("tts.title"))}</h2>
          <p class="card-sub">${esc(t("tts.desc"))}</p>
          ${alertHtml(t("tts.currentOnly"), "info")}
        </div>`;
    }
    if (!activeVoices.length) {
      return `
        <div class="card stack" id="tts-panel">
          <h2 class="card-title">${esc(t("tts.title"))}</h2>
          <p class="card-sub">${esc(t("tts.desc"))}</p>
          ${alertHtml(t("tts.noVoice"), "warn")}
          <div class="row"><a class="btn btn-secondary btn-sm" href="#/voices">${esc(t("nav.voices"))}</a></div>
        </div>`;
    }
    const language = ttsLanguage();
    return `
      <div class="card stack" id="tts-panel">
        <div>
          <h2 class="card-title">${esc(t("tts.title"))}</h2>
          <p class="card-sub">${esc(t("tts.desc"))}</p>
        </div>
        <div class="form-grid">
          <div class="field">
            <label for="tts-voice">${esc(t("tts.voice"))}</label>
            <select id="tts-voice">
              ${activeVoices.map((voice) => `<option value="${esc(voice.id)}"${voice.id === ttsVoiceId ? " selected" : ""}>${esc(voice.name)}</option>`).join("")}
            </select>
          </div>
          <div class="field">
            <span class="field-label">${esc(t("dubbing.language"))}</span>
            <span id="tts-language-label" class="small">${esc(languageLabel(language))}</span>
            <span class="field-hint">${esc(t("tts.languageHint"))}</span>
          </div>
        </div>
        <div class="row wrap">
          <label class="checkbox">
            <input type="checkbox" id="tts-use-translation"${ttsUseTranslation ? " checked" : ""}>
            <span>${esc(t("tts.useTranslation"))}</span>
          </label>
          <label class="checkbox">
            <input type="checkbox" id="tts-use-reference"${ttsUseReferenceText ? " checked" : ""}>
            <span>${esc(t("tts.useReferenceText"))}</span>
          </label>
        </div>
        <div class="form-actions">
          <button type="button" class="btn btn-primary" id="tts-assemble">${esc(t("tts.assemble"))}</button>
        </div>
        <div id="tts-assemble-result"></div>
      </div>`;
  }

  function revisionsListMarkup(revisions) {
    if (!Array.isArray(revisions) || !revisions.length) {
      return `<div class="muted small">${esc(t("transcript.noRevisions"))}</div>`;
    }
    return revisions.map((revision) => {
      const sourceKey = `transcript.revisionSource.${revision.source || "manual"}`;
      const sourceLabel = sourceKey && revision.source ? t(sourceKey) : String(revision.source || "");
      return `
        <div class="report stack">
          <div class="row wrap">
            ${badgeHtml(t("transcript.revision", { n: revision.revision_no }), "neutral")}
            <span class="muted small">${esc(sourceLabel)}</span>
            <span class="muted small">${esc(formatDate(revision.created_at, getLanguage()))}</span>
          </div>
          <div class="grid grid-2">
            <div><div class="field-label">${esc(t("transcript.oldText"))}</div><div class="wrap-any">${esc(revision.old_text || "—")}</div></div>
            <div><div class="field-label">${esc(t("transcript.newText"))}</div><div class="wrap-any">${esc(revision.new_text || "—")}</div></div>
            <div><div class="field-label">${esc(t("transcript.oldTranslation"))}</div><div class="wrap-any">${esc(revision.old_translated_text || "—")}</div></div>
            <div><div class="field-label">${esc(t("transcript.newTranslation"))}</div><div class="wrap-any">${esc(revision.new_translated_text || "—")}</div></div>
          </div>
        </div>`;
    }).join("");
  }

  function segmentMarkup(segment) {
    const readOnly = !isCurrent || Boolean(segment.readonly);
    const revisionBadge = badgeHtml(t("transcript.revision", { n: segment.revision ?? 0 }), "neutral");
    const updated = segment.updated_at
      ? `<span class="muted small">${esc(t("transcript.updatedAt"))}: ${esc(formatDate(segment.updated_at, getLanguage()))}</span>`
      : "";
    return `
      <article class="segment" data-segment-id="${esc(segment.id)}">
        <div class="segment-head">
          <strong>${esc(t("transcript.segment", { n: Number(segment.idx) + 1 }))}</strong>
          <span class="segment-time">${esc(formatTime(segment.start_ms))} – ${esc(formatTime(segment.end_ms))}</span>
          <span data-role="revision-badge">${revisionBadge}</span>
          ${readOnly ? badgeHtml(t("transcript.readonly"), "warn") : ""}
        </div>
        <div class="segment-fields">
          <div class="field">
            <label for="segment-${esc(segment.id)}-source">${esc(t("transcript.originalText"))}</label>
            <textarea id="segment-${esc(segment.id)}-source" data-role="source" rows="3"${readOnly ? " readonly" : ""}>${esc(segment.text || "")}</textarea>
          </div>
          <div class="field">
            <label for="segment-${esc(segment.id)}-translation">${esc(t("transcript.translatedText"))}</label>
            <textarea id="segment-${esc(segment.id)}-translation" data-role="translation" rows="3"${readOnly ? " readonly" : ""}>${esc(segment.translated_text || "")}</textarea>
          </div>
        </div>
        <div class="row wrap">
          ${readOnly ? "" : `<button type="button" class="btn btn-primary btn-sm" data-action="save-segment" data-id="${esc(segment.id)}">${esc(t("transcript.save"))}</button>`}
          <button type="button" class="btn btn-ghost btn-sm" data-action="toggle-revisions" data-id="${esc(segment.id)}">${esc(t("transcript.revisions"))}</button>
          ${updated}
        </div>
        <div data-role="segment-error"></div>
        ${isCurrent ? `<div class="tts-slot">${ttsSlotMarkup(segment)}</div>` : ""}
        <details class="segment-revisions" data-role="revisions" hidden>
          <summary>${esc(t("transcript.revisionsTitle"))}</summary>
          <div class="details-body" data-role="revisions-body"></div>
        </details>
      </article>`;
  }

  function versionSelectMarkup() {
    if (!versions.length) return "";
    return `
      <div class="field">
        <label for="transcript-version-select">${esc(t("transcript.version"))}</label>
        <select id="transcript-version-select">
          ${versions.map((item) => `<option value="${esc(item.id)}"${item.id === selected?.id ? " selected" : ""}>${esc(versionLabel(item))}</option>`).join("")}
        </select>
      </div>`;
  }

  function mediaOptions(selectedId) {
    if (!media.length) return "";
    return media.map((item) => {
      const label = `${item.original_name || item.id}${item.has_audio ? "" : ` (${t("media.noAudio")})`}`;
      const selected = item.id === selectedId ? " selected" : "";
      return `<option value="${esc(item.id)}"${selected}${item.has_audio ? "" : " disabled"}>${esc(label)}</option>`;
    }).join("");
  }

  const defaultMediaId = media.find((item) => item.id === (version?.media_id || currentSummary?.media_id))?.id
    || media.find((item) => item.has_audio)?.id
    || "";
  const retranscribeLanguage = project.source_language && project.source_language !== "auto"
    ? project.source_language
    : "auto";

  const retranscribeCard = `
    <div class="card stack">
      <div>
        <h2 class="card-title">${esc(t("transcript.retranscribe"))}</h2>
        <p class="card-sub">${esc(t("transcript.howTo"))}</p>
      </div>
      <form id="transcript-retranscribe-form" class="stack" novalidate>
        <div class="form-grid">
          <div class="field">
            <label for="transcript-media">${esc(t("transcript.media"))}</label>
            <select id="transcript-media" ${media.length ? "" : "disabled"}>
              ${mediaOptions(defaultMediaId) || `<option value="">${esc(t("transcript.missingMedia"))}</option>`}
            </select>
          </div>
          <div class="field">
            <label for="transcript-language">${esc(t("transcript.language"))}</label>
            <select id="transcript-language">${languageOptions(ctx.state.meta, retranscribeLanguage)}</select>
          </div>
        </div>
        <div class="form-actions">
          <button type="submit" class="btn btn-secondary" id="transcript-retranscribe-submit" ${media.some((item) => item.has_audio) ? "" : "disabled"}>${esc(t("transcript.transcribeQueued"))}</button>
        </div>
        <div id="transcript-error"></div>
      </form>
    </div>`;

  const versionCard = version
    ? `
      <div class="card stack">
        <div class="row row-between wrap">
          <div>
            <h2 class="card-title">${esc(t("transcript.title"))}</h2>
            <p class="card-sub">${esc(t("transcript.desc"))}</p>
          </div>
          <div class="row wrap">${versionSelectMarkup()}</div>
        </div>
        <div class="row wrap">
          ${badgeHtml(isCurrent ? t("transcript.current") : t("transcript.history"), isCurrent ? "ok" : "warn")}
          ${!isCurrent ? badgeHtml(t("transcript.readonly"), "warn") : ""}
          <span class="muted small">${esc(formatDate(version.created_at, getLanguage()))}</span>
          ${version.media ? `<span class="muted small">${esc(version.media.original_name || version.media.id)}</span>` : ""}
        </div>
        ${!isCurrent ? alertHtml(t("transcript.readonlyHint"), "info") : ""}
        ${isCurrent ? `<p class="small muted">${esc(t("transcript.howTo"))}</p>` : ""}
        ${isCurrent ? ttsPanelMarkup() : ""}
        ${loadError ? alertHtml(localizeError(loadError), "danger") : ""}
        <div class="stack" id="transcript-segments">
          ${Array.isArray(version.segments) && version.segments.length
            ? version.segments.map(segmentMarkup).join("")
            : emptyHtml(t("transcript.noSegments"))}
        </div>
      </div>`
    : emptyHtml(t("transcript.empty"));

  host.innerHTML = `
    <div class="stack">
      ${retranscribeCard}
      ${versionCard}
    </div>`;

  const form = host.querySelector("#transcript-retranscribe-form");
  const submitButton = host.querySelector("#transcript-retranscribe-submit");
  const errorBox = host.querySelector("#transcript-error");
  const versionSelect = host.querySelector("#transcript-version-select");
  const ttsPanel = host.querySelector("#tts-panel");

  function ttsQuery(extra = {}) {
    return {
      voice: ttsVoiceId || undefined,
      use_translation: ttsUseTranslation ? "1" : "0",
      use_reference: ttsUseReferenceText ? "1" : "0",
      ...extra,
    };
  }

  function refreshTtsLanguageLabel() {
    const label = host.querySelector("#tts-language-label");
    if (label) label.textContent = languageLabel(isCurrent ? ttsLanguage() : "");
  }

  function refreshAllTtsSlots() {
    if (!version?.segments) return;
    for (const segment of version.segments) {
      const card = host.querySelector(`[data-segment-id="${segment.id}"]`);
      const slot = card?.querySelector(".tts-slot");
      if (slot) slot.innerHTML = ttsSlotMarkup(segment);
    }
  }

  async function refreshHistory() {
    await loadTtsHistory();
    refreshAllTtsSlots();
  }

  async function onSubmit(event) {
    event.preventDefault();
    errorBox.innerHTML = "";
    const mediaSelect = host.querySelector("#transcript-media");
    const langSelect = host.querySelector("#transcript-language");
    const mediaId = mediaSelect?.value;
    if (!mediaId) {
      errorBox.innerHTML = alertHtml(t("transcript.missingMedia"), "danger");
      return;
    }
    const rawLanguage = langSelect?.value || "auto";
    const language = rawLanguage === "auto" ? null : rawLanguage;
    submitButton.disabled = true;
    submitButton.textContent = t("media.transcribing");
    try {
      const response = await api.createTranscriptionTask(projectId, { media_id: mediaId, language });
      const task = response?.task;
      ctx.toast(t("transcript.transcribeQueued"), "info");
      helpers.refreshTasks();
      helpers.trackTask(task, {
        successMessage: t("common.done"),
        onSuccess: () => ctx.navigate(projectHash(projectId, "transcript", ttsQuery())),
      });
    } catch (error) {
      errorBox.innerHTML = alertHtml(localizeError(error), "danger");
      submitButton.disabled = false;
      submitButton.textContent = t("transcript.transcribeQueued");
    }
  }

  async function onVersionChange(event) {
    if (event.target.id !== "transcript-version-select") return;
    ctx.navigate(projectHash(projectId, "transcript", ttsQuery({ version: event.target.value })));
  }

  function showSegmentError(card, message) {
    const box = card?.querySelector('[data-role="segment-error"]');
    if (box) box.innerHTML = alertHtml(message, "danger");
  }

  async function loadRevisions(card, segment) {
    const details = card.querySelector('[data-role="revisions"]');
    const body = card.querySelector('[data-role="revisions-body"]');
    if (!details || !body || details.dataset.loaded === "1") return;
    details.dataset.loaded = "1";
    body.innerHTML = `<div class="row"><span class="spinner" aria-hidden="true"></span><span class="muted small">${esc(t("common.loading"))}</span></div>`;
    try {
      const rows = await api.listSegmentRevisions(projectId, segment.id);
      body.innerHTML = revisionsListMarkup(rows);
    } catch (error) {
      details.dataset.loaded = "";
      body.innerHTML = alertHtml(localizeError(error), "danger");
    }
  }

  async function showTtsHistory(card, segment) {
    const details = card.querySelector('[data-role="tts-history"]');
    const body = card.querySelector('[data-role="tts-history-body"]');
    if (!details || !body) return;
    const rows = ttsHistory
      .filter((generation) => generation.segment_id === segment.id && generation.voice_id === ttsVoiceId)
      .slice(0, 50);
    if (!rows.length) {
      body.innerHTML = `<div class="muted small">${esc(t("tts.historyEmpty"))}</div>`;
      return;
    }
    body.innerHTML = `<div class="stack">
      ${rows.map((generation) => `
        <div class="report stack">
          <div class="row wrap">
            ${badgeHtml(generation.cache_hit ? t("tts.cacheHit") : generation.force ? t("tts.regenerated") : t("tts.generated"), generation.cache_hit ? "info" : generation.force ? "warn" : "neutral")}
            ${generation.force ? badgeHtml(t("tts.force"), "warn") : ""}
            <span class="muted small">${esc(formatDate(generation.created_at, getLanguage()))}</span>
            <span class="muted small">${esc(languageLabel(generation.text_language))}</span>
            <span class="muted small">${esc(formatDuration(generation.duration_ms))}</span>
          </div>
          <div class="small wrap-any">${esc(generation.text_snapshot || "")}</div>
          <audio class="tts-audio" controls preload="none" src="${esc(api.segmentAudioUrl(projectId, segment.id, { generation_id: generation.id }))}"></audio>
        </div>`).join("")}
    </div>`;
  }

  async function onClick(event) {
    const button = event.target.closest("[data-action]");
    if (!button) return;
    const action = button.dataset.action;
    const segmentId = button.dataset.id;
    if (action === "toggle-revisions") {
      const card = button.closest("[data-segment-id]");
      const segment = version?.segments?.find((item) => item.id === segmentId);
      const details = card?.querySelector('[data-role="revisions"]');
      if (!card || !segment || !details) return;
      if (details.hidden) {
        details.hidden = false;
        await loadRevisions(card, segment);
      } else {
        details.hidden = true;
      }
      return;
    }
    if (action === "toggle-tts-history") {
      const card = button.closest("[data-segment-id]");
      const segment = version?.segments?.find((item) => item.id === segmentId);
      const details = card?.querySelector('[data-role="tts-history"]');
      if (!card || !segment || !details) return;
      if (details.hidden) {
        details.hidden = false;
        await showTtsHistory(card, segment);
      } else {
        details.hidden = true;
      }
      return;
    }
    if (action === "save-segment") {
      const card = button.closest("[data-segment-id]");
      const segment = version?.segments?.find((item) => item.id === segmentId);
      if (!card || !segment) return;
      card.querySelector('[data-role="segment-error"]').innerHTML = "";
      const sourceEl = card.querySelector('[data-role="source"]');
      const translationEl = card.querySelector('[data-role="translation"]');
      const nextText = (sourceEl?.value || "").trim();
      const nextTranslation = (translationEl?.value || "").trim();
      if (!nextText) {
        showSegmentError(card, t("transcript.emptyTextWarning"));
        return;
      }
      const patch = {};
      if (nextText !== String(segment.text || "").trim()) patch.text = nextText;
      if (nextTranslation !== String(segment.translated_text || "").trim()) patch.translated_text = nextTranslation;
      if (!Object.keys(patch).length) {
        ctx.toast(t("transcript.noChanges"), "info");
        return;
      }
      patch.expected_revision = segment.revision ?? 0;
      patch.source = "manual";
      button.disabled = true;
      button.textContent = t("common.saving");
      try {
        const updated = await api.updateSegment(projectId, segment.id, patch);
        Object.assign(segment, updated || {});
        if (sourceEl) sourceEl.value = segment.text || "";
        if (translationEl) translationEl.value = segment.translated_text || "";
        const badge = card.querySelector('[data-role="revision-badge"]');
        if (badge) badge.innerHTML = badgeHtml(t("transcript.revision", { n: segment.revision ?? 0 }), "neutral");
        const revisions = card.querySelector('[data-role="revisions"]');
        if (revisions) revisions.dataset.loaded = "";
        const slot = card.querySelector(".tts-slot");
        if (slot) slot.innerHTML = ttsSlotMarkup(segment);
        ctx.toast(t("transcript.saved"), "success");
        button.disabled = false;
        button.textContent = t("transcript.save");
      } catch (error) {
        showSegmentError(card, localizeError(error));
        button.disabled = false;
        button.textContent = t("transcript.save");
      }
      return;
    }
    if (action === "synthesize-segment") {
      const card = button.closest("[data-segment-id]");
      const segment = version?.segments?.find((item) => item.id === segmentId);
      if (!card || !segment) return;
      if (!ttsVoiceId) {
        showSegmentError(card, t("tts.noVoice"));
        return;
      }
      const text = resolvedText(segment);
      if (!text) {
        showSegmentError(card, t("errors.TTS_TEXT_EMPTY"));
        return;
      }
      const existing = matchingGeneration(segment);
      const force = Boolean(existing);
      const previousText = button.textContent;
      button.disabled = true;
      button.textContent = t("tts.synthesizing");
      try {
        const generation = await api.synthesizeSegment(projectId, segment.id, {
          voice_id: ttsVoiceId,
          language: ttsLanguage(),
          use_translation: ttsUseTranslation,
          use_reference_text: ttsUseReferenceText,
          force,
        });
        if (generation) {
          ttsHistory = [generation, ...ttsHistory.filter((item) => item.id !== generation.id)];
        }
        const slot = card.querySelector(".tts-slot");
        if (slot) slot.innerHTML = ttsSlotMarkup(segment);
        if (force) ctx.toast(t("tts.regenerated"), "success");
        else if (generation?.cache_hit) ctx.toast(t("tts.cacheHit"), "info");
        else ctx.toast(t("tts.generated"), "success");
      } catch (error) {
        showSegmentError(card, localizeError(error));
        button.disabled = false;
        button.textContent = previousText;
      }
      return;
    }
  }

  async function onTtsOptionChange(event) {
    if (!["tts-voice", "tts-use-translation", "tts-use-reference"].includes(event.target.id)) return;
    const previousVoice = ttsVoiceId;
    ttsVoiceId = host.querySelector("#tts-voice")?.value || "";
    ttsUseTranslation = Boolean(host.querySelector("#tts-use-translation")?.checked);
    ttsUseReferenceText = Boolean(host.querySelector("#tts-use-reference")?.checked);
    refreshTtsLanguageLabel();
    const result = host.querySelector("#tts-assemble-result");
    if (result) result.innerHTML = "";
    if (ttsVoiceId !== previousVoice) {
      await refreshHistory();
    } else {
      refreshAllTtsSlots();
    }
  }

  async function onAssemble() {
    if (!ttsVoiceId) {
      ctx.toast(t("tts.noVoice"), "warn");
      return;
    }
    const button = host.querySelector("#tts-assemble");
    const resultBox = host.querySelector("#tts-assemble-result");
    if (!button || !resultBox) return;
    const previousText = button.textContent;
    button.disabled = true;
    button.textContent = t("tts.assembling");
    resultBox.innerHTML = "";
    try {
      const result = await api.assembleTts(projectId, {
        voice_id: ttsVoiceId,
        language: ttsLanguage(),
        use_translation: ttsUseTranslation,
        use_reference_text: ttsUseReferenceText,
      });
      const artifact = result?.artifact;
      const url = artifact?.id ? api.artifactDownloadUrl(projectId, artifact.id) : "";
      resultBox.innerHTML = `
        <div class="stack">
          ${alertHtml(t("tts.assembled"), "ok")}
          ${url ? `<div class="row wrap"><a class="btn btn-secondary btn-sm" href="${esc(url)}" download>${esc(t("common.download"))}</a></div>
            <audio class="tts-audio" controls preload="none" src="${esc(url)}"></audio>` : ""}
        </div>`;
      ctx.toast(t("tts.assembled"), "success");
      button.disabled = false;
      button.textContent = previousText;
    } catch (error) {
      let message = localizeError(error);
      const missing = error?.details?.missing_segment_indices;
      if (error?.code === "TTS_NOT_GENERATED" && Array.isArray(missing) && missing.length) {
        message = `${message} ${t("tts.missingSegments", { indices: missing.map((index) => Number(index) + 1).join(", ") })}`;
      }
      resultBox.innerHTML = alertHtml(message, "danger");
      ctx.toast(message, "error");
      button.disabled = false;
      button.textContent = previousText;
    }
  }

  form?.addEventListener("submit", onSubmit);
  versionSelect?.addEventListener("change", onVersionChange);
  host.addEventListener("click", onClick);
  ttsPanel?.addEventListener("change", onTtsOptionChange);
  const assembleButton = host.querySelector("#tts-assemble");
  if (assembleButton) assembleButton.addEventListener("click", onAssemble);

  return () => {
    form?.removeEventListener("submit", onSubmit);
    versionSelect?.removeEventListener("change", onVersionChange);
    host.removeEventListener("click", onClick);
    ttsPanel?.removeEventListener("change", onTtsOptionChange);
    if (assembleButton) assembleButton.removeEventListener("click", onAssemble);
  };
}
