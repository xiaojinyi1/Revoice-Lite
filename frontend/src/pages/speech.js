import { api } from "../api.js";
import { getLanguage, localizeError, t } from "../i18n.js";
import { alertHtml, badgeHtml, emptyHtml, languageLabel } from "../ui.js";
import { esc, formatBytes, formatDate, formatDuration } from "../utils.js";
import { speechFormState, speechHistoryPreview } from "../speech-utils.js";
import { watchTask } from "../watch.js";

function speechHistoryItemHtml(item) {
  const preview = speechHistoryPreview(item.text);
  return `
    <article class="card stack" data-speech-id="${esc(item.id)}">
      <div class="row-between">
        <h3 class="title-line">${esc(item.voice_name)}</h3>
        ${badgeHtml(languageLabel(item.language), "info")}
      </div>
      <p class="wrap-any">${esc(preview.preview)}</p>
      ${preview.truncated ? `<details><summary>${esc(t("speech.showFullText"))}</summary><p class="wrap-any">${esc(item.text)}</p></details>` : ""}
      <div class="meta-row">
        <span>${esc(formatDate(item.created_at, getLanguage()))}</span>
        <span>${esc(t("speech.duration"))}: ${esc(formatDuration(item.duration_ms))}</span>
        <span>${esc(formatBytes(item.size_bytes))}</span>
      </div>
      <audio class="tts-audio" controls preload="none" aria-label="${esc(t("speech.audioLabel", { voice: item.voice_name }))}" src="${esc(api.speechAudioUrl(item.id))}"></audio>
      <div class="row">
        <a class="btn btn-secondary btn-sm" href="${esc(api.speechAudioUrl(item.id))}" download="${esc(item.download_name)}">${esc(t("speech.download"))}</a>
      </div>
    </article>`;
}

export async function renderSpeechPage(container, ctx) {
  const maxChars = Number(ctx.state.meta?.speech_max_chars) || 10000;

  container.innerHTML = `
    <div class="page-head"><div><h1>${esc(t("speech.title"))}</h1><p>${esc(t("speech.desc"))}</p></div></div>
    <div class="stack">
      <form id="speech-form" class="card stack speech-composer" novalidate>
        <div class="speech-top">
          <div class="field speech-voice-field">
            <label for="speech-voice">${esc(t("speech.voiceLabel"))}</label>
            <select id="speech-voice"></select>
          </div>
          <div class="speech-wave" aria-hidden="true">
            <span></span><span></span><span></span><span></span><span></span><span></span><span></span>
          </div>
        </div>
        <div id="speech-voice-warning" class="alert alert-warn" hidden>
          ${esc(t("speech.noVoice"))} <a href="#/voices">${esc(t("speech.addVoice"))}</a>
        </div>
        <div class="field speech-text-field">
          <label for="speech-text">${esc(t("speech.textLabel"))}</label>
          <textarea id="speech-text" rows="8" placeholder="${esc(t("speech.textPlaceholder"))}"></textarea>
        </div>
        <div id="speech-text-limit" class="alert alert-warn" hidden>${esc(t("speech.textTooLong", { max: maxChars }))}</div>
        <div class="composer-footer">
          <span id="speech-char-count" class="field-hint composer-count"></span>
          <div class="composer-actions">
            <span id="speech-status" class="row small muted" hidden><span class="spinner" aria-hidden="true"></span><span>${esc(t("speech.generating"))}</span></span>
            <button id="speech-submit" class="btn btn-primary" type="submit" disabled>${esc(t("speech.generate"))}</button>
          </div>
        </div>
        <div id="speech-error"></div>
      </form>
      <section class="stack speech-history">
        <h2>${esc(t("speech.historyTitle"))}</h2>
        <div id="speech-history" class="stack"></div>
      </section>
    </div>`;

  const form = container.querySelector("#speech-form");
  const voiceSelect = container.querySelector("#speech-voice");
  const voiceWarning = container.querySelector("#speech-voice-warning");
  const textInput = container.querySelector("#speech-text");
  const charCount = container.querySelector("#speech-char-count");
  const textLimit = container.querySelector("#speech-text-limit");
  const submit = container.querySelector("#speech-submit");
  const statusEl = container.querySelector("#speech-status");
  const errorEl = container.querySelector("#speech-error");
  const historyEl = container.querySelector("#speech-history");

  let busy = false;
  let stopWatch = null;
  let history = [];
  let activeVoices = [];
  let disposed = false;

  function syncForm() {
    const state = speechFormState({
      voiceId: voiceSelect.value,
      text: textInput.value,
      maxChars,
      busy,
    });
    charCount.textContent = t("speech.textCount", { count: state.chars, max: maxChars });
    textLimit.hidden = !state.overLimit;
    submit.disabled = !state.canSubmit;
    submit.textContent = t(busy ? "speech.generating" : "speech.generate");
    voiceSelect.disabled = busy || activeVoices.length === 0;
    textInput.disabled = busy;
  }

  function populateVoices() {
    if (activeVoices.length === 0) {
      voiceSelect.innerHTML = `<option value="">${esc(t("speech.voicePlaceholder"))}</option>`;
      voiceWarning.hidden = false;
    } else {
      voiceSelect.innerHTML = activeVoices
        .map((voice) => `<option value="${esc(voice.id)}">${esc(voice.name)}</option>`)
        .join("");
      voiceSelect.value = activeVoices[0].id;
      voiceWarning.hidden = true;
    }
    syncForm();
  }

  function renderHistory() {
    if (history.length === 0) {
      historyEl.innerHTML = emptyHtml(t("speech.historyEmpty"));
      return;
    }
    historyEl.innerHTML = history.map(speechHistoryItemHtml).join("");
  }

  async function refreshHistory() {
    try {
      const items = await api.listSpeechGenerations(50);
      history = Array.isArray(items) ? items : [];
      if (!disposed) renderHistory();
    } catch (error) {
      if (disposed) return;
      historyEl.innerHTML = alertHtml(localizeError(error), "danger");
    }
  }

  function finishRun() {
    busy = false;
    statusEl.hidden = true;
    syncForm();
  }

  async function handleSubmit(event) {
    event.preventDefault();
    if (busy) return;
    const state = speechFormState({
      voiceId: voiceSelect.value,
      text: textInput.value,
      maxChars,
      busy,
    });
    if (!state.canSubmit) return;
    errorEl.innerHTML = "";
    busy = true;
    statusEl.hidden = false;
    syncForm();
    try {
      const response = await api.createSpeechGeneration({
        voice_id: voiceSelect.value,
        text: textInput.value,
      });
      if (disposed) return;
      const task = response?.task;
      if (!task || !task.id) {
        throw { code: "", message: t("speech.failed") };
      }
      ctx.toast(t("speech.queued"), "info");
      stopWatch = watchTask(task.id, {
        onDone: async (finished) => {
          stopWatch = null;
          if (disposed) return;
          try {
            if (finished && finished.status === "succeeded") {
              ctx.toast(t("speech.completed"), "success");
              await refreshHistory();
            } else {
              errorEl.innerHTML = alertHtml(
                localizeError({
                  code: finished?.error_code || "",
                  message: finished?.error_message || t("speech.failed"),
                }),
                "danger",
              );
            }
          } finally {
            finishRun();
          }
        },
        onError: (error) => {
          stopWatch = null;
          if (disposed) return;
          errorEl.innerHTML = alertHtml(localizeError(error), "danger");
          finishRun();
        },
      });
    } catch (error) {
      if (disposed) return;
      errorEl.innerHTML = alertHtml(localizeError(error), "danger");
      finishRun();
    }
  }

  form.addEventListener("submit", handleSubmit);
  textInput.addEventListener("input", syncForm);
  voiceSelect.addEventListener("change", syncForm);
  syncForm();

  const [voicesResult, historyResult] = await Promise.allSettled([
    api.listVoices(false),
    api.listSpeechGenerations(50),
  ]);

  if (voicesResult.status === "fulfilled") {
    const voices = Array.isArray(voicesResult.value) ? voicesResult.value : [];
    activeVoices = voices.filter((voice) => !voice.deleted && !voice.deleted_at);
    populateVoices();
  } else {
    activeVoices = [];
    populateVoices();
    errorEl.innerHTML = alertHtml(localizeError(voicesResult.reason), "danger");
  }

  if (historyResult.status === "fulfilled") {
    history = Array.isArray(historyResult.value) ? historyResult.value : [];
    renderHistory();
  } else {
    historyEl.innerHTML = alertHtml(localizeError(historyResult.reason), "danger");
  }

  return () => {
    disposed = true;
    form.removeEventListener("submit", handleSubmit);
    textInput.removeEventListener("input", syncForm);
    voiceSelect.removeEventListener("change", syncForm);
    if (stopWatch) {
      stopWatch();
      stopWatch = null;
    }
  };
}
