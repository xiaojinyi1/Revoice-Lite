import { api } from "../api.js";
import { getLanguage, hasTranslation, localizeError, t } from "../i18n.js";
import { alertHtml, badgeHtml } from "../ui.js";
import { esc, formatDate } from "../utils.js";
import {
  baseUrlForProtocol,
  capabilitiesForModel,
  modelsForProtocol,
  resolveModelSelection,
  rolesForProvider,
} from "../provider-presets.js";

const PROTOCOLS = ["openai_responses", "openai_chat", "custom_http"];

function protocolLabel(protocol) {
  const key = `providers.protocol.${protocol}`;
  return hasTranslation(getLanguage(), key) ? t(key) : String(protocol || "");
}

function protocolShortLabel(protocol) {
  const key = `providers.protocolShort.${protocol}`;
  return hasTranslation(getLanguage(), key) ? t(key) : protocolLabel(protocol);
}

function roleLabel(role) {
  return t(`providers.role.${role}`);
}

function capabilityBadges(caps) {
  const capabilities = caps || {};
  return `
    ${badgeHtml(`${t("providers.vision")}: ${capabilities.vision ? t("providers.capabilityOn") : t("providers.capabilityOff")}`, capabilities.vision ? "warn" : "neutral")}
    ${badgeHtml(`${t("providers.audio")}: ${capabilities.audio ? t("providers.capabilityOn") : t("providers.capabilityOff")}`, capabilities.audio ? "warn" : "neutral")}`;
}

function presetChoice(preset) {
  const protocols = (preset.protocols || [])
    .map((protocol) => badgeHtml(protocolShortLabel(protocol.id), "info"))
    .join(" ");
  return `
    <button type="button" class="choice-card" data-action="pick-preset" data-preset-id="${esc(preset.id)}">
      <span class="title-line">${esc(preset.name)}</span>
      <span class="tag-list">${protocols}</span>
      <span class="mono">${esc(preset.default_model || "—")}</span>
    </button>`;
}

function customChoice() {
  return `
    <button type="button" class="choice-card" data-action="pick-custom">
      <span class="title-line">${esc(t("providers.customProvider"))}</span>
      <span class="small muted">${esc(t("providers.customProviderDesc"))}</span>
    </button>`;
}

const PROVIDER_MARK = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M11 3.5l1.8 5.2 5.2 1.8-5.2 1.8L11 17.5l-1.8-5.2L4 10.5l5.2-1.8L11 3.5Z"/><path d="M19 14.5l.7 2.3 2.3.7-2.3.7-.7 2.3-.7-2.3-2.3-.7 2.3-.7.7-2.3Z"/></svg>`;

const PRIVACY_ICON = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3l7 3v5.5c0 4.4-2.9 7.9-7 9.5-4.1-1.6-7-5.1-7-9.5V6l7-3Z"/><path d="M8.8 12l2.2 2.2 4.3-4.4"/></svg>`;

function providerCard(provider, ctx) {
  const deleted = Boolean(provider.deleted);
  const caps = provider.capabilities || {};
  return `
    <article class="card stack provider-card" data-provider-id="${esc(provider.id)}">
      <div class="row-between provider-head">
        <div class="provider-identity">
          <span class="provider-emblem" aria-hidden="true">${PROVIDER_MARK}</span>
          <h3 class="title-line">${esc(provider.name)} ${deleted ? badgeHtml(t("providers.deletedBadge"), "danger") : ""}</h3>
        </div>
        ${badgeHtml(protocolLabel(provider.protocol), "info")}
      </div>
      <dl class="kv">
        <dt>${esc(t("providers.baseUrl"))}</dt><dd class="mono wrap-any">${esc(provider.base_url || "")}</dd>
        <dt>${esc(t("providers.model"))}</dt><dd class="mono">${esc(provider.model || "—")}</dd>
        <dt>${esc(t("providers.timeout"))}</dt><dd>${esc(String(provider.timeout_s ?? ""))}s · ${esc(t("providers.retries"))}: ${esc(String(provider.max_retries ?? 0))}</dd>
        <dt>${esc(t("providers.apiKey"))}</dt><dd>${esc(provider.has_api_key ? t("providers.hasKey") : t("providers.noKey"))}</dd>
        <dt>${esc(t("providers.extraHeaders"))}</dt><dd>${esc(provider.has_extra_headers ? t("providers.hasHeaders") : t("common.none"))}${provider.has_extra_headers && provider.extra_header_names?.length ? ` <span class="muted small">(${esc(provider.extra_header_names.join(", "))})</span>` : ""}</dd>
        <dt>${esc(t("providers.capabilities"))}</dt><dd class="tag-list">${capabilityBadges(caps)}</dd>
        <dt>${esc(t("common.createdAt"))}</dt><dd>${esc(formatDate(provider.created_at, ctx.state.settings?.ui_language))}</dd>
      </dl>
      ${provider.protocol === "custom_http" ? `<p class="small muted">${esc(t("providers.customHint"))}</p>` : ""}
      <div class="row provider-actions">
        <button type="button" class="btn btn-secondary btn-sm" data-action="edit-provider" data-id="${esc(provider.id)}"${deleted ? " disabled" : ""}>${esc(t("providers.edit"))}</button>
        <button type="button" class="btn btn-secondary btn-sm" data-action="test-provider" data-id="${esc(provider.id)}"${deleted ? " disabled" : ""}>${esc(t("providers.test"))}</button>
        <button type="button" class="btn btn-danger btn-sm" data-action="delete-provider" data-id="${esc(provider.id)}"${deleted ? " disabled" : ""}>${esc(t("providers.delete"))}</button>
      </div>
    </article>`;
}

export async function renderProvidersPage(container, ctx) {
  container.innerHTML = `
    <div class="page-head">
      <div>
        <h1>${esc(t("providers.title"))}</h1>
        <p>${esc(t("providers.desc"))}</p>
      </div>
      <div class="head-actions">
        <button type="button" class="btn btn-primary" data-action="new-provider">${esc(t("providers.new"))}</button>
        <button type="button" class="btn btn-ghost" data-action="refresh-providers">${esc(t("common.refreshData"))}</button>
        <label class="checkbox">
          <input type="checkbox" id="provider-include-deleted" />
          <span>${esc(t("providers.includeDeleted"))}</span>
        </label>
      </div>
    </div>

    <div class="privacy-note">
      <span class="notice-icon" aria-hidden="true">${PRIVACY_ICON}</span>
      <div class="privacy-copy">
        <strong>${esc(t("providers.privacyTitle"))}</strong>
        <p>${esc(t("providers.privacyBody"))}</p>
        <p>${esc(t("providers.extraHeadersWarning"))}</p>
      </div>
    </div>

    <section class="card stack" id="provider-picker" hidden>
      <div>
        <h2 class="card-title">${esc(t("providers.chooseProviderTitle"))}</h2>
        <p class="card-sub">${esc(t("providers.chooseProviderDesc"))}</p>
      </div>
      <div id="provider-picker-error"></div>
      <div id="provider-picker-list" class="grid grid-2"></div>
      <div class="form-actions">
        <button type="button" class="btn btn-secondary" data-action="cancel-picker">${esc(t("common.cancel"))}</button>
      </div>
    </section>

    <form class="card stack" id="provider-form" hidden novalidate>
      <h2 id="provider-form-title">${esc(t("providers.createTitle"))}</h2>
      <div class="privacy-note privacy-inline">
        <span class="notice-icon" aria-hidden="true">${PRIVACY_ICON}</span>
        <p><strong>${esc(t("providers.privacyTitle"))}</strong> · ${esc(t("providers.privacyBody"))}</p>
      </div>
      <p id="preset-note" class="small muted" hidden></p>
      <p id="preset-filled" class="small muted" hidden></p>
      <p id="preset-base-url-summary" class="small mono wrap-any" hidden></p>
      <div class="form-grid">
        <div class="field">
          <label for="provider-name">${esc(t("common.name"))} *</label>
          <input id="provider-name" name="name" type="text" maxlength="100" />
        </div>
        <div class="field">
          <label for="provider-protocol">${esc(t("providers.protocol"))}</label>
          <select id="provider-protocol" name="protocol">
            ${PROTOCOLS.map((item) => `<option value="${esc(item)}">${esc(protocolLabel(item))}</option>`).join("")}
          </select>
          <span class="field-hint js-protocol-hint">${esc(t("providers.customHint"))}</span>
        </div>
        <div class="field" id="provider-model-select-field" hidden>
          <label for="provider-model-select">${esc(t("providers.model"))}</label>
          <select id="provider-model-select"></select>
        </div>
        <div class="field" id="provider-model-field">
          <label for="provider-model">${esc(t("providers.model"))}</label>
          <input id="provider-model" name="model" type="text" maxlength="200" />
        </div>
        <div class="field">
          <label for="provider-api-key">${esc(t("providers.apiKey"))}</label>
          <input id="provider-api-key" name="api_key" type="password" autocomplete="new-password" maxlength="4096" />
          <span class="field-hint js-key-hint">${esc(t("providers.apiKeyHint"))}</span>
        </div>
      </div>
      <details id="provider-advanced">
        <summary>${esc(t("providers.advanced"))}</summary>
        <div class="form-grid">
          <div class="field span-2">
            <label for="provider-base-url">${esc(t("providers.baseUrl"))} *</label>
            <input id="provider-base-url" name="base_url" type="url" placeholder="https://api.example.com/v1" />
            <span class="field-hint">${esc(t("providers.baseUrlHint"))}</span>
          </div>
          <div class="field">
            <label for="provider-timeout">${esc(t("providers.timeout"))}</label>
            <input id="provider-timeout" name="timeout_s" type="number" min="0.1" max="600" step="0.1" value="30" />
          </div>
          <div class="field">
            <label for="provider-retries">${esc(t("providers.retries"))}</label>
            <input id="provider-retries" name="max_retries" type="number" min="0" max="5" step="1" value="2" />
          </div>
          <div class="field span-2">
            <label for="provider-extra-headers">${esc(t("providers.extraHeaders"))}</label>
            <textarea id="provider-extra-headers" name="extra_headers" rows="3" placeholder="${esc(t("providers.extraHeadersPlaceholder"))}"></textarea>
            <span class="field-hint js-header-hint">${esc(t("providers.extraHeadersHint"))}</span>
          </div>
          <div class="field span-2 js-clear-key" hidden>
            <label class="checkbox">
              <input id="provider-clear-key" type="checkbox" />
              <span>${esc(t("providers.clearKey"))}</span>
            </label>
          </div>
          <div class="field span-2">
            <div class="field-label">${esc(t("providers.capabilities"))}</div>
            <div class="row">
              <label class="checkbox">
                <input id="provider-vision" type="checkbox" />
                <span>${esc(t("providers.vision"))}</span>
              </label>
              <label class="checkbox">
                <input id="provider-audio" type="checkbox" />
                <span>${esc(t("providers.audio"))}</span>
              </label>
            </div>
          </div>
        </div>
      </details>
      <div class="js-provider-error"></div>
      <div class="form-actions">
        <button type="submit" class="btn btn-primary" id="provider-submit">${esc(t("providers.save"))}</button>
        <button type="button" class="btn btn-secondary" data-action="cancel-provider">${esc(t("common.cancel"))}</button>
      </div>
    </form>

    <div id="provider-list" class="grid grid-2"></div>`;

  const form = container.querySelector("#provider-form");
  const listEl = container.querySelector("#provider-list");
  const picker = container.querySelector("#provider-picker");
  const pickerError = container.querySelector("#provider-picker-error");
  const pickerList = container.querySelector("#provider-picker-list");
  const includeDeleted = container.querySelector("#provider-include-deleted");
  const errorEl = form.querySelector(".js-provider-error");
  const titleEl = form.querySelector("#provider-form-title");
  const submit = form.querySelector("#provider-submit");
  const keyHint = form.querySelector(".js-key-hint");
  const headerHint = form.querySelector(".js-header-hint");
  const protocolHint = form.querySelector(".js-protocol-hint");
  const presetNote = form.querySelector("#preset-note");
  const presetFilled = form.querySelector("#preset-filled");
  const presetBaseUrlSummary = form.querySelector("#preset-base-url-summary");
  const advanced = form.querySelector("#provider-advanced");
  const clearKeyWrap = form.querySelector(".js-clear-key");
  const modelSelect = form.querySelector("#provider-model-select");
  const modelSelectField = form.querySelector("#provider-model-select-field");
  const modelField = form.querySelector("#provider-model-field");
  const inputs = {
    name: form.querySelector("#provider-name"),
    protocol: form.querySelector("#provider-protocol"),
    baseUrl: form.querySelector("#provider-base-url"),
    model: form.querySelector("#provider-model"),
    apiKey: form.querySelector("#provider-api-key"),
    timeout: form.querySelector("#provider-timeout"),
    retries: form.querySelector("#provider-retries"),
    headers: form.querySelector("#provider-extra-headers"),
    clearKey: form.querySelector("#provider-clear-key"),
    vision: form.querySelector("#provider-vision"),
    audio: form.querySelector("#provider-audio"),
  };
  let providers = [];
  let providersError = null;
  let presets = [];
  let presetsError = null;
  let presetsReady = false;
  let editingId = null;
  let activePreset = null;

  function renderPicker() {
    pickerError.innerHTML = presetsError ? alertHtml(presetsError, "danger") : "";
    if (!presetsReady) {
      pickerList.innerHTML = `<div class="muted">${esc(t("common.loading"))}</div>${customChoice()}`;
      return;
    }
    if (!presets.length) {
      pickerList.innerHTML = `<div class="empty">${esc(t("common.none"))}</div>${customChoice()}`;
      return;
    }
    pickerList.innerHTML = presets.map((preset) => presetChoice(preset)).join("") + customChoice();
  }

  async function loadPresets() {
    try {
      presets = await api.listProviderPresets();
      if (!container.isConnected) return;
      presetsError = null;
    } catch (error) {
      if (!container.isConnected) return;
      presets = [];
      presetsError = localizeError(error);
    }
    presetsReady = true;
    renderPicker();
  }

  function renderProviders() {
    if (providersError) {
      listEl.innerHTML = alertHtml(providersError, "danger");
      return;
    }
    if (!providers.length) {
      listEl.innerHTML = `<div class="empty"><strong>${esc(t("providers.empty"))}</strong></div>`;
      return;
    }
    listEl.innerHTML = providers.map((provider) => providerCard(provider, ctx)).join("");
  }

  async function loadProviders() {
    listEl.innerHTML = `<div class="muted">${esc(t("common.loading"))}</div>`;
    try {
      providers = await api.listProviders(includeDeleted.checked);
      if (!container.isConnected) return;
      providersError = null;
    } catch (error) {
      providers = [];
      providersError = localizeError(error);
    }
    renderProviders();
  }

  async function loadAll() {
    await Promise.all([loadProviders(), loadPresets()]);
  }

  function setProtocolOptions(preset) {
    const protocols = preset
      ? (preset.protocols || []).map((protocol) => protocol.id)
      : PROTOCOLS;
    inputs.protocol.innerHTML = protocols
      .map((protocol) => `<option value="${esc(protocol)}">${esc(protocolLabel(protocol))}</option>`)
      .join("");
  }

  function renderModelOptions(preset, protocolId, currentModelId) {
    const models = modelsForProtocol(preset, protocolId);
    const selected = resolveModelSelection(preset, protocolId, currentModelId);
    modelSelect.innerHTML = [
      ...models.map((model) => {
        const label = model.name && model.name !== model.id ? `${model.name} (${model.id})` : model.id;
        const suffix = model.recommended ? ` · ${t("providers.recommended")}` : "";
        return `<option value="${esc(model.id)}">${esc(label + suffix)}</option>`;
      }),
      `<option value="__custom__">${esc(t("providers.customModel"))}</option>`,
    ].join("");
    modelSelect.value = selected || "__custom__";
    return selected;
  }

  function applyModelCapabilities(preset, modelId) {
    const caps = capabilitiesForModel(preset, modelId);
    inputs.vision.checked = caps.vision;
    inputs.audio.checked = caps.audio;
  }

  function updatePresetSummary() {
    if (!activePreset) {
      presetBaseUrlSummary.hidden = true;
      presetBaseUrlSummary.textContent = "";
      return;
    }
    const baseUrl = baseUrlForProtocol(activePreset, inputs.protocol.value);
    presetBaseUrlSummary.hidden = !baseUrl;
    presetBaseUrlSummary.textContent = baseUrl ? `${t("providers.baseUrl")}: ${baseUrl}` : "";
  }

  function syncPresetProtocol() {
    if (!activePreset) return;
    const selected = renderModelOptions(activePreset, inputs.protocol.value, inputs.model.value.trim());
    inputs.model.value = selected;
    modelField.hidden = modelSelect.value !== "__custom__";
    inputs.baseUrl.value = baseUrlForProtocol(activePreset, inputs.protocol.value);
    applyModelCapabilities(activePreset, selected);
    updatePresetSummary();
  }

  function hideForm() {
    activePreset = null;
    editingId = null;
    form.hidden = true;
    picker.hidden = true;
    form.reset();
    errorEl.innerHTML = "";
    titleEl.textContent = t("providers.createTitle");
    presetFilled.hidden = true;
    presetNote.hidden = true;
    presetBaseUrlSummary.hidden = true;
    modelSelectField.hidden = true;
    modelField.hidden = false;
    protocolHint.hidden = false;
  }

  function openPicker() {
    hideForm();
    picker.hidden = false;
    renderPicker();
    picker.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function openCreate(preset = null) {
    editingId = null;
    activePreset = preset;
    picker.hidden = true;
    form.reset();
    form.hidden = false;
    errorEl.innerHTML = "";
    titleEl.textContent = t("providers.createTitle");
    keyHint.textContent = t("providers.apiKeyHint");
    headerHint.textContent = t("providers.extraHeadersHint");
    clearKeyWrap.hidden = true;
    inputs.clearKey.checked = false;
    if (preset) {
      setProtocolOptions(preset);
      inputs.name.value = preset.name || "";
      const protocolIds = (preset.protocols || []).map((protocol) => protocol.id);
      const protocol = protocolIds.includes(preset.default_protocol)
        ? preset.default_protocol
        : (protocolIds[0] || "");
      inputs.protocol.value = protocol;
      const selected = renderModelOptions(preset, protocol, preset.default_model);
      inputs.model.value = selected;
      modelSelectField.hidden = false;
      modelField.hidden = modelSelect.value !== "__custom__";
      inputs.baseUrl.value = baseUrlForProtocol(preset, protocol);
      inputs.timeout.value = String(preset.timeout_s ?? 30);
      inputs.retries.value = String(preset.max_retries ?? 2);
      applyModelCapabilities(preset, selected);
      presetFilled.textContent = t("providers.presetFilled", { name: preset.name });
      presetFilled.hidden = false;
      const note = preset.note_key ? t(preset.note_key) : "";
      presetNote.textContent = note;
      presetNote.hidden = !note;
      updatePresetSummary();
      protocolHint.hidden = true;
      advanced.open = false;
      if (preset.requires_api_key) keyHint.textContent = t("providers.presetKeyRequired");
      inputs.apiKey.focus();
    } else {
      setProtocolOptions(null);
      inputs.protocol.value = "openai_chat";
      inputs.model.value = "";
      modelSelect.innerHTML = "";
      modelSelectField.hidden = true;
      modelField.hidden = false;
      presetFilled.hidden = true;
      presetFilled.textContent = "";
      presetNote.hidden = true;
      presetNote.textContent = "";
      presetBaseUrlSummary.hidden = true;
      presetBaseUrlSummary.textContent = "";
      protocolHint.hidden = false;
      advanced.open = true;
      inputs.name.focus();
    }
    form.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function openEdit(provider) {
    activePreset = null;
    editingId = provider.id;
    picker.hidden = true;
    form.reset();
    form.hidden = false;
    titleEl.textContent = t("providers.editTitle");
    errorEl.innerHTML = "";
    setProtocolOptions(null);
    inputs.name.value = provider.name || "";
    inputs.protocol.value = provider.protocol || "openai_chat";
    inputs.baseUrl.value = provider.base_url || "";
    inputs.model.value = provider.model || "";
    inputs.apiKey.value = "";
    inputs.timeout.value = String(provider.timeout_s ?? 30);
    inputs.retries.value = String(provider.max_retries ?? 2);
    inputs.headers.value = "";
    inputs.clearKey.checked = false;
    clearKeyWrap.hidden = !provider.has_api_key;
    inputs.vision.checked = Boolean(provider.capabilities?.vision);
    inputs.audio.checked = Boolean(provider.capabilities?.audio);
    modelSelect.innerHTML = "";
    modelSelectField.hidden = true;
    modelField.hidden = false;
    presetFilled.hidden = true;
    presetNote.hidden = true;
    presetBaseUrlSummary.hidden = true;
    protocolHint.hidden = false;
    advanced.open = true;
    keyHint.textContent = provider.has_api_key ? t("providers.apiKeyStoredHint") : t("providers.apiKeyHint");
    headerHint.textContent = provider.has_extra_headers
      ? t("providers.extraHeadersKeep")
      : t("providers.extraHeadersHint");
    inputs.name.focus();
    form.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function handleModelSelectChange() {
    if (!activePreset) return;
    if (modelSelect.value === "__custom__") {
      modelField.hidden = false;
      inputs.model.value = "";
      inputs.model.focus();
      return;
    }
    const model = (activePreset.models || []).find((item) => item.id === modelSelect.value);
    if (!model) return;
    modelField.hidden = true;
    inputs.model.value = model.id;
    applyModelCapabilities(activePreset, model.id);
  }

  function readProviderForm() {
    const timeoutText = inputs.timeout.value.trim();
    const retriesText = inputs.retries.value.trim();
    const timeout = Number(timeoutText);
    const retries = Number(retriesText);
    if (!timeoutText || !Number.isFinite(timeout) || timeout <= 0 || timeout > 600) {
      throw { code: "VALIDATION_ERROR" };
    }
    if (!Number.isInteger(retries) || retries < 0 || retries > 5) {
      throw { code: "VALIDATION_ERROR" };
    }
    let extraHeaders;
    const headerText = inputs.headers.value.trim();
    if (headerText) {
      let parsed;
      try {
        parsed = JSON.parse(headerText);
      } catch {
        throw { code: "PROVIDER_INVALID", message: t("providers.extraHeadersInvalid") };
      }
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        throw { code: "PROVIDER_INVALID", message: t("providers.extraHeadersInvalid") };
      }
      for (const value of Object.values(parsed)) {
        if (typeof value !== "string") {
          throw { code: "PROVIDER_INVALID", message: t("providers.extraHeadersInvalid") };
        }
      }
      extraHeaders = parsed;
    }
    const name = inputs.name.value.trim();
    const apiKey = inputs.apiKey.value.trim();
    if (!name) throw { code: "VALIDATION_ERROR" };
    if (activePreset?.requires_api_key && !apiKey && !editingId) {
      throw { code: "VALIDATION_ERROR", message: t("providers.presetKeyRequired") };
    }
    const payload = {
      name,
      protocol: inputs.protocol.value,
      base_url: inputs.baseUrl.value.trim(),
      model: inputs.model.value.trim(),
      timeout_s: timeout,
      max_retries: retries,
      capabilities: {
        vision: inputs.vision.checked,
        audio: inputs.audio.checked,
      },
    };
    if (extraHeaders !== undefined) payload.extra_headers = extraHeaders;
    if (apiKey) payload.api_key = apiKey;
    if (editingId && inputs.clearKey.checked) payload.clear_api_key = true;
    return payload;
  }

  async function handleSubmit(event) {
    event.preventDefault();
    errorEl.innerHTML = "";
    let payload;
    try {
      payload = readProviderForm();
    } catch (error) {
      const message = error && typeof error === "object" && typeof error.message === "string" && error.message.trim()
        ? error.message
        : (localizeError(error, undefined) || t("errors.VALIDATION_ERROR"));
      errorEl.innerHTML = alertHtml(message, "danger");
      return;
    }
    submit.disabled = true;
    const original = submit.textContent;
    submit.textContent = t("providers.saving");
    try {
      if (editingId) {
        await api.updateProvider(editingId, payload);
        ctx.toast(t("providers.updated"));
      } else {
        await api.createProvider(payload);
        ctx.toast(t("providers.created"));
      }
      hideForm();
      await loadAll();
    } catch (error) {
      errorEl.innerHTML = alertHtml(localizeError(error), "danger");
    } finally {
      submit.disabled = false;
      submit.textContent = original;
    }
  }

  async function testProvider(provider, button) {
    button.disabled = true;
    const original = button.textContent;
    button.textContent = t("providers.testing");
    try {
      await api.testProvider(provider.id);
      ctx.toast(t("providers.testOk"));
    } catch (error) {
      ctx.toast(`${t("providers.testFailed")}: ${localizeError(error)}`, "error");
    } finally {
      button.disabled = false;
      button.textContent = original;
    }
  }

  async function deleteProvider(provider) {
    let currentBindings;
    try {
      currentBindings = await api.getBindings();
    } catch (error) {
      ctx.toast(localizeError(error), "error");
      return;
    }
    const roles = rolesForProvider(currentBindings, provider.id);
    const message = roles.length
      ? t("providers.deleteBoundPrompt", { roles: roles.map(roleLabel).join(", ") })
      : t("providers.deletePrompt");
    if (!window.confirm(message)) return;
    try {
      await api.deleteProvider(provider.id);
      ctx.toast(t("providers.deleted"));
      hideForm();
      await loadAll();
    } catch (error) {
      ctx.toast(localizeError(error), "error");
    }
  }

  const onClick = (event) => {
    const target = event.target.closest("[data-action]");
    if (!target) return;
    const action = target.getAttribute("data-action");
    if (action === "new-provider") {
      openPicker();
    } else if (action === "cancel-picker") {
      picker.hidden = true;
    } else if (action === "pick-preset") {
      const preset = presets.find((item) => item.id === target.getAttribute("data-preset-id"));
      if (preset) openCreate(preset);
    } else if (action === "pick-custom") {
      openCreate();
    } else if (action === "cancel-provider") {
      hideForm();
    } else if (action === "refresh-providers") {
      void loadAll();
    } else if (action === "edit-provider") {
      const provider = providers.find((item) => item.id === target.getAttribute("data-id"));
      if (provider) openEdit(provider);
    } else if (action === "test-provider") {
      const provider = providers.find((item) => item.id === target.getAttribute("data-id"));
      if (provider) void testProvider(provider, target);
    } else if (action === "delete-provider") {
      const provider = providers.find((item) => item.id === target.getAttribute("data-id"));
      if (provider) void deleteProvider(provider);
    }
  };

  const onChange = (event) => {
    if (event.target === includeDeleted) {
      void loadAll();
      return;
    }
    if (event.target === modelSelect) {
      handleModelSelectChange();
      return;
    }
    if (event.target === inputs.protocol && activePreset) {
      syncPresetProtocol();
      return;
    }
  };

  container.addEventListener("click", onClick);
  container.addEventListener("submit", handleSubmit);
  container.addEventListener("change", onChange);
  await loadAll();

  return () => {
    container.removeEventListener("click", onClick);
    container.removeEventListener("submit", handleSubmit);
    container.removeEventListener("change", onChange);
  };
}
