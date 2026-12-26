import { api } from "../api.js";
import { localizeError, t } from "../i18n.js";
import { alertHtml, badgeHtml } from "../ui.js";
import { esc, formatBytes, formatDate } from "../utils.js";

function languageOptions(ctx, selected = "zh-CN") {
  const codes = (ctx.state.meta?.languages || []).map((item) => item.code);
  const values = codes.length ? codes : ["zh-CN", "en", "ja"];
  return values
    .map(
      (code) =>
        `<option value="${esc(code)}"${code === selected ? " selected" : ""}>${esc(t(`language.${code}`))}</option>`,
    )
    .join("");
}

function voiceCard(voice, ctx) {
  const deleted = Boolean(voice.deleted_at);
  return `
    <article class="card stack voice-card" data-voice-id="${esc(voice.id)}">
      <div class="row-between">
        <h3 class="title-line">${esc(voice.name)} ${deleted ? badgeHtml(t("voices.deletedBadge"), "danger") : ""}</h3>
        ${badgeHtml(t(`language.${voice.language}`), "info")}
      </div>
      <p class="muted">${esc(voice.description || t("common.noData"))}</p>
      <div>
        <div class="field-label">${esc(t("voices.referenceText"))}</div>
        <p class="small wrap-any">${esc(voice.reference_text || "")}</p>
      </div>
      <div>
        <div class="field-label">${esc(t("voices.referenceClips"))}</div>
        <audio controls preload="none" src="${esc(api.voicePreviewUrl(voice.id))}"></audio>
      </div>
      <div class="meta-row">
        <span>${esc(t("common.createdAt"))}: ${esc(formatDate(voice.created_at, ctx.state.settings?.ui_language))}</span>
        <span>${esc(t("common.size"))}: ${esc(formatBytes(voice.size_bytes))}</span>
        <span>${esc(t("common.duration"))}: ${esc(String(Math.round(Number(voice.duration_ms || 0) / 100) / 10))}s</span>
      </div>
      ${voice.consent_version ? `<div class="muted small">${esc(t("voices.consentVersionLabel"))}: ${esc(voice.consent_version)} · ${esc(voice.consented_at || voice.created_at || "")}</div>` : ""}
      <div class="row">
        <button type="button" class="btn btn-secondary btn-sm" data-action="edit-voice" data-id="${esc(voice.id)}"${deleted ? " disabled" : ""}>${esc(t("voices.edit"))}</button>
        <button type="button" class="btn btn-danger btn-sm" data-action="delete-voice" data-id="${esc(voice.id)}"${deleted ? " disabled" : ""}>${esc(t("voices.delete"))}</button>
      </div>
    </article>`;
}

export async function renderVoicesPage(container, ctx) {
  const meta = ctx.state.meta || {};
  const constraints = meta.voice_constraints || {};
  const maxVoiceBytes = Number(meta.max_voice_audio_bytes || 50 * 1024 * 1024);
  const allowed = constraints.allowed_extensions || [];
  const accept = allowed.map((ext) => `.${ext}`).join(",");

  container.innerHTML = `
    <div class="page-head">
      <div>
        <h1>${esc(t("voices.title"))}</h1>
        <p>${esc(t("voices.desc"))}</p>
      </div>
      <div class="head-actions">
        <button type="button" class="btn btn-primary" data-action="new-voice">${esc(t("voices.new"))}</button>
        <button type="button" class="btn btn-ghost" data-action="refresh-voices">${esc(t("common.refreshData"))}</button>
      </div>
    </div>

    <div class="card stack">
      <div class="row-between">
        <div>
          <div class="field-label">${esc(t("voices.constraints"))}</div>
          <div class="field-hint">${esc(t("voices.sampleHint"))}</div>
        </div>
        <label class="checkbox">
          <input type="checkbox" id="voice-include-deleted" />
          <span>${esc(t("voices.includeDeleted"))}</span>
        </label>
      </div>
    </div>

    <form class="card stack" id="voice-form" hidden novalidate>
      <h2 id="voice-form-title">${esc(t("voices.new"))}</h2>
      <div class="form-grid">
        <div class="field">
          <label for="voice-name">${esc(t("common.name"))} *</label>
          <input id="voice-name" name="name" type="text" maxlength="120" placeholder="${esc(t("voices.namePlaceholder"))}" />
        </div>
        <div class="field">
          <label for="voice-language">${esc(t("voices.language"))}</label>
          <select id="voice-language" name="language">${languageOptions(ctx)}</select>
        </div>
        <div class="field span-2">
          <label for="voice-description">${esc(t("common.description"))} (${esc(t("common.optional"))})</label>
          <textarea id="voice-description" name="description" rows="2" maxlength="2000" placeholder="${esc(t("voices.descriptionPlaceholder"))}"></textarea>
        </div>
        <div class="field span-2 js-create-only">
          <label for="voice-reference">${esc(t("voices.referenceText"))} *</label>
          <textarea id="voice-reference" name="reference_text" rows="3" maxlength="1000" placeholder="${esc(t("voices.referenceTextPlaceholder"))}"></textarea>
          <span class="field-hint">${esc(t("voices.referenceTextHint"))}</span>
        </div>
        <div class="field span-2 js-create-only">
          <label for="voice-file">${esc(t("voices.audioFile"))} *</label>
          <input id="voice-file" name="file" type="file" accept="${esc(accept)}" />
          <span class="field-hint">${esc(t("voices.sizeLimit"))} · ${esc(formatBytes(maxVoiceBytes))} · ${esc(t("voices.constraints"))}</span>
        </div>
        <div class="field span-2 js-create-only">
          <label class="checkbox">
            <input id="voice-consent" name="consent_confirmed" type="checkbox" />
            <span>${esc(t("voices.consent"))}</span>
          </label>
          <span class="field-hint">${esc(t("voices.consentHint"))} ${esc(t("voices.consentVersionLabel"))}: ${esc(constraints.consent_version || "v1")}</span>
        </div>
      </div>
      <div class="js-voice-error"></div>
      <div class="form-actions">
        <button type="submit" class="btn btn-primary" id="voice-submit">${esc(t("voices.create"))}</button>
        <button type="button" class="btn btn-secondary" data-action="cancel-voice">${esc(t("common.cancel"))}</button>
      </div>
    </form>

    <div id="voice-list" class="grid grid-2"></div>`;

  const form = container.querySelector("#voice-form");
  const listEl = container.querySelector("#voice-list");
  const includeDeleted = container.querySelector("#voice-include-deleted");
  const errorEl = form.querySelector(".js-voice-error");
  const createOnly = form.querySelectorAll(".js-create-only");
  const formTitle = form.querySelector("#voice-form-title");
  const submit = form.querySelector("#voice-submit");
  let voices = [];
  let editingId = null;

  const nameInput = form.querySelector("#voice-name");
  const langInput = form.querySelector("#voice-language");
  const descInput = form.querySelector("#voice-description");
  const referenceInput = form.querySelector("#voice-reference");
  const fileInput = form.querySelector("#voice-file");
  const consentInput = form.querySelector("#voice-consent");

  function renderList() {
    if (!voices.length) {
      listEl.innerHTML = `<div class="empty"><strong>${esc(t("voices.empty"))}</strong></div>`;
      return;
    }
    listEl.innerHTML = voices.map((voice) => voiceCard(voice, ctx)).join("");
  }

  async function loadVoices() {
    listEl.innerHTML = `<div class="muted">${esc(t("common.loading"))}</div>`;
    try {
      voices = await api.listVoices(includeDeleted.checked);
      if (!container.isConnected) return;
      renderList();
    } catch (error) {
      listEl.innerHTML = alertHtml(localizeError(error), "danger");
    }
  }

  function showCreate() {
    editingId = null;
    form.hidden = false;
    formTitle.textContent = t("voices.new");
    submit.textContent = t("voices.create");
    for (const node of createOnly) node.hidden = false;
    form.reset();
    errorEl.innerHTML = "";
    nameInput.focus();
    form.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function showEdit(voice) {
    editingId = voice.id;
    form.hidden = false;
    formTitle.textContent = t("voices.editTitle");
    submit.textContent = t("common.save");
    for (const node of createOnly) node.hidden = true;
    errorEl.innerHTML = "";
    nameInput.value = voice.name || "";
    langInput.value = voice.language || "zh-CN";
    descInput.value = voice.description || "";
    nameInput.focus();
    form.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function hideForm() {
    editingId = null;
    form.hidden = true;
    form.reset();
    errorEl.innerHTML = "";
  }

  async function handleSubmit(event) {
    event.preventDefault();
    errorEl.innerHTML = "";
    const name = nameInput.value.trim();
    const description = descInput.value.trim();
    const language = langInput.value;
    if (!name) {
      errorEl.innerHTML = alertHtml(t("voices.nameRequired"), "danger");
      nameInput.focus();
      return;
    }
    if (!editingId) {
      const referenceText = referenceInput.value.trim();
      const file = fileInput.files?.[0];
      if (!referenceText) {
        errorEl.innerHTML = alertHtml(t("voices.referenceRequired"), "danger");
        referenceInput.focus();
        return;
      }
      if (!file) {
        errorEl.innerHTML = alertHtml(t("voices.audioRequired"), "danger");
        fileInput.focus();
        return;
      }
      if (file.size > maxVoiceBytes) {
        errorEl.innerHTML = alertHtml(localizeError({ code: "MEDIA_TOO_LARGE" }), "danger");
        return;
      }
      if (!consentInput.checked) {
        errorEl.innerHTML = alertHtml(t("voices.consentRequired"), "danger");
        consentInput.focus();
        return;
      }
    }
    submit.disabled = true;
    const original = submit.textContent;
    submit.textContent = editingId ? t("voices.saving") : t("common.working");
    try {
      if (editingId) {
        await api.updateVoice(editingId, { name, description, language });
        ctx.toast(t("voices.saved"));
      } else {
        await api.createVoice({
          name,
          language,
          reference_text: referenceInput.value.trim(),
          description,
          consent_confirmed: true,
          consent_version: constraints.consent_version || "v1",
          file: fileInput.files?.[0],
        });
        ctx.toast(t("voices.added"));
      }
      hideForm();
      await loadVoices();
    } catch (error) {
      errorEl.innerHTML = alertHtml(localizeError(error), "danger");
    } finally {
      submit.disabled = false;
      submit.textContent = original;
    }
  }

  async function handleDelete(voice) {
    if (!window.confirm(t("voices.deletePrompt"))) return;
    try {
      await api.deleteVoice(voice.id);
      ctx.toast(t("voices.deleted"));
      hideForm();
      await loadVoices();
    } catch (error) {
      ctx.toast(localizeError(error), "error");
    }
  }

  const onClick = (event) => {
    const target = event.target.closest("[data-action]");
    if (!target) return;
    const action = target.getAttribute("data-action");
    if (action === "new-voice") {
      showCreate();
    } else if (action === "cancel-voice") {
      hideForm();
    } else if (action === "refresh-voices") {
      void loadVoices();
    } else if (action === "edit-voice") {
      const voice = voices.find((item) => item.id === target.getAttribute("data-id"));
      if (voice) showEdit(voice);
    } else if (action === "delete-voice") {
      const voice = voices.find((item) => item.id === target.getAttribute("data-id"));
      if (voice) void handleDelete(voice);
    }
  };

  const onChange = (event) => {
    if (event.target === includeDeleted) void loadVoices();
  };

  container.addEventListener("click", onClick);
  container.addEventListener("submit", handleSubmit);
  container.addEventListener("change", onChange);
  await loadVoices();

  return () => {
    container.removeEventListener("click", onClick);
    container.removeEventListener("submit", handleSubmit);
    container.removeEventListener("change", onChange);
  };
}
