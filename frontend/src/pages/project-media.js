import { api } from "../api.js";
import { getLanguage, localizeError, t } from "../i18n.js";
import { alertHtml, badgeHtml, emptyHtml, mediaKindLabel, shortIdentifier } from "../ui.js";
import { esc, formatBytes, formatDate, formatDuration } from "../utils.js";

function mediaCard(media, projectId, language) {
  const preview = media.kind === "video"
    ? `<video class="media-preview" controls preload="metadata" src="${esc(api.mediaSourceUrl(projectId, media.id))}"></video>`
    : `<audio controls preload="none" src="${esc(api.mediaSourceUrl(projectId, media.id))}"></audio>`;
  const sourceUrl = api.mediaSourceUrl(projectId, media.id, true);
  return `
    <article class="report stack" data-media-id="${esc(media.id)}">
      <div class="row row-between">
        <div>
          <div class="title-line">
            <strong>${esc(media.original_name || media.filename || media.id)}</strong>
            ${badgeHtml(mediaKindLabel(media.kind), media.kind === "video" ? "accent" : "info")}
            ${media.has_video ? badgeHtml(t("media.hasVideo"), "neutral") : ""}
            ${media.has_audio ? badgeHtml(t("media.hasAudio"), "neutral") : ""}
            ${media.has_video && !media.has_audio ? badgeHtml(t("media.noAudio"), "warn") : ""}
          </div>
          <div class="meta-row">
            <span>${esc(formatDuration(media.duration_ms))}</span>
            <span>${esc(formatBytes(media.size_bytes))}</span>
            <span>${esc(t("media.createdAt"))}: ${esc(formatDate(media.created_at, language))}</span>
            <span class="mono" title="${esc(media.sha256 || "")}">${esc(shortIdentifier(media.sha256 || ""))}</span>
            ${media.width && media.height ? `<span>${esc(String(media.width))} × ${esc(String(media.height))}</span>` : ""}
            ${media.fps ? `<span>${esc(String(Math.round(Number(media.fps) * 100) / 100))} fps</span>` : ""}
          </div>
        </div>
        <div class="row">
          <button type="button" class="btn btn-primary btn-sm" data-action="transcribe-media"
            data-id="${esc(media.id)}" ${media.has_audio ? "" : "disabled"}>
            ${esc(t("media.transcribe"))}
          </button>
          <a class="btn btn-secondary btn-sm" href="${esc(sourceUrl)}">${esc(t("media.source"))}</a>
          <button type="button" class="btn btn-danger btn-sm" data-action="delete-media" data-id="${esc(media.id)}">
            ${esc(t("media.delete"))}
          </button>
        </div>
      </div>
      ${preview}
    </article>`;
}

export async function renderMediaTab(host, helpers) {
  const { projectId, ctx } = helpers;
  const language = getLanguage();
  host.innerHTML = `<div class="row"><span class="spinner" aria-hidden="true"></span><span class="muted">${esc(t("common.loading"))}</span></div>`;

  let media = [];
  let loadError = null;
  try {
    const rows = await api.listMedia(projectId);
    media = Array.isArray(rows) ? rows : [];
  } catch (error) {
    loadError = error;
  }

  const uploadCard = `
    <div class="card stack">
      <div>
        <h2 class="card-title">${esc(t("media.title"))}</h2>
        <p class="card-sub">${esc(t("media.hint"))}</p>
      </div>
      <form id="media-upload-form" class="stack" novalidate>
        <div class="form-grid">
          <div class="field span-2">
            <label for="media-file">${esc(t("media.file"))}</label>
            <input id="media-file" name="file" type="file" accept="audio/*,video/*,.mp4,.mov,.webm,.wav,.mp3,.m4a,.flac" required>
          </div>
          <div class="field">
            <label for="media-kind">${esc(t("media.kind"))}</label>
            <select id="media-kind" name="kind">
              <option value="auto">${esc(t("media.auto"))}</option>
              <option value="audio">${esc(t("media.audio"))}</option>
              <option value="video">${esc(t("media.video"))}</option>
            </select>
          </div>
        </div>
        <div class="form-actions">
          <button type="submit" class="btn btn-primary" id="media-upload-submit">${esc(t("media.uploadSubmit"))}</button>
        </div>
        <div id="media-upload-error"></div>
      </form>
    </div>`;

  const listMarkup = loadError
    ? alertHtml(localizeError(loadError), "danger")
    : media.length
      ? media.map((item) => mediaCard(item, projectId, language)).join("")
      : emptyHtml(t("media.noMedia"));

  host.innerHTML = `
    <div class="stack">
      ${uploadCard}
      <div id="media-action-error"></div>
      <div id="media-list" class="stack">${listMarkup}</div>
    </div>`;

  const uploadForm = host.querySelector("#media-upload-form");
  const uploadError = host.querySelector("#media-upload-error");
  const uploadButton = host.querySelector("#media-upload-submit");
  const actionError = host.querySelector("#media-action-error");

  async function onUploadSubmit(event) {
    event.preventDefault();
    uploadError.innerHTML = "";
    const input = uploadForm.querySelector("#media-file");
    const file = input?.files?.[0];
    if (!file) {
      uploadError.innerHTML = alertHtml(t("common.required"), "danger");
      return;
    }
    const kind = uploadForm.querySelector("#media-kind")?.value || "auto";
    const previousText = uploadButton.textContent;
    uploadButton.disabled = true;
    uploadButton.textContent = t("media.uploading");
    try {
      const created = await api.uploadMedia(projectId, file, kind);
      const message = created?.duplicate ? t("media.duplicate") : t("media.uploaded");
      ctx.toast(message, created?.duplicate ? "info" : "success");
      ctx.rerender();
    } catch (error) {
      uploadError.innerHTML = alertHtml(localizeError(error), "danger");
      uploadButton.disabled = false;
      uploadButton.textContent = previousText;
    }
  }

  async function onActionClick(event) {
    const button = event.target.closest("[data-action]");
    if (!button) return;
    const action = button.dataset.action;
    const id = button.dataset.id;
    if (!id) return;
    actionError.innerHTML = "";
    if (action === "transcribe-media") {
      const previousText = button.textContent;
      button.disabled = true;
      button.textContent = t("media.transcribing");
      try {
        const response = await api.createTranscriptionTask(projectId, { media_id: id, language: null });
        const task = response?.task;
        ctx.toast(t("media.transcribeQueued"), "info");
        helpers.refreshTasks();
        helpers.trackTask(task, {
          successMessage: t("common.done"),
          onSuccess: () => ctx.rerender(),
        });
        button.textContent = previousText;
      } catch (error) {
        actionError.innerHTML = alertHtml(localizeError(error), "danger");
        button.disabled = false;
        button.textContent = previousText;
      }
    } else if (action === "delete-media") {
      if (!window.confirm(t("media.deletePrompt"))) return;
      const previousText = button.textContent;
      button.disabled = true;
      try {
        const response = await api.deleteMedia(projectId, id, true);
        const task = response?.task;
        ctx.toast(t("media.deleteQueued"), "info");
        helpers.refreshTasks();
        helpers.trackTask(task, {
          successMessage: t("media.deleted"),
          onSuccess: () => ctx.rerender(),
        });
        button.textContent = previousText;
      } catch (error) {
        actionError.innerHTML = alertHtml(localizeError(error), "danger");
        button.disabled = false;
        button.textContent = previousText;
      }
    }
  }

  uploadForm?.addEventListener("submit", onUploadSubmit);
  host.addEventListener("click", onActionClick);

  return () => {
    uploadForm?.removeEventListener("submit", onUploadSubmit);
    host.removeEventListener("click", onActionClick);
  };
}
