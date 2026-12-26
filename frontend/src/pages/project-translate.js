import { api } from "../api.js";
import { projectHash } from "../core.js";
import { getLanguage, hasTranslation, localizeError, t } from "../i18n.js";
import { alertHtml, badgeHtml, emptyHtml } from "../ui.js";
import { esc, formatDate } from "../utils.js";
import {
  applyBindingSelection,
  bindingOptionsHtml,
  bindingSelectorState,
  isBindingValid,
} from "../binding-selector.js";

function protocolLabel(protocol) {
  const key = `providers.protocol.${protocol}`;
  return hasTranslation(getLanguage(), key) ? t(key) : String(protocol || "");
}

export async function renderTranslateTab(host, helpers) {
  const { projectId, ctx } = helpers;
  host.innerHTML = `<div class="row"><span class="spinner" aria-hidden="true"></span><span class="muted">${esc(t("common.loading"))}</span></div>`;

  const [transcriptionRes, bindingsRes, providersRes] = await Promise.allSettled([
    api.getCurrentTranscription(projectId),
    api.getBindings(),
    api.listProviders(false),
  ]);

  let version = null;
  let noTranscript = false;
  let loadError = null;
  if (transcriptionRes.status === "fulfilled") {
    version = transcriptionRes.value;
  } else if (["TRANSCRIPTION_NOT_FOUND", "NO_MEDIA"].includes(transcriptionRes.reason?.code)) {
    noTranscript = true;
  } else {
    loadError = transcriptionRes.reason;
  }

  let bindings = bindingsRes.status === "fulfilled" ? bindingsRes.value : null;
  const bindingsError = bindingsRes.status === "rejected" ? bindingsRes.reason : null;
  const providers =
    providersRes.status === "fulfilled" && Array.isArray(providersRes.value) ? providersRes.value : [];
  const providersError = providersRes.status === "rejected" ? providersRes.reason : null;
  let bindingBusy = false;
  let translationBusy = false;
  const currentBinding = () => bindings?.translation || null;
  const segments = Array.isArray(version?.segments) ? version.segments : [];
  const total = segments.length;
  const missing = segments.filter((segment) => !String(segment.translated_text || "").trim()).length;

  const transcriptHtml = loadError
    ? alertHtml(localizeError(loadError), "danger")
    : noTranscript || !version
      ? `
        <div class="stack">
          ${emptyHtml(t("transcript.empty"))}
          <div class="row"><a class="btn btn-secondary btn-sm" href="${esc(projectHash(projectId, "transcript"))}">${esc(t("project.tabs.transcript"))}</a></div>
        </div>`
      : `
        <div class="card stack">
          <div class="row row-between wrap">
            <div>
              <h2 class="card-title">${esc(t("transcript.title"))}</h2>
              <p class="card-sub">${esc(t("translation.desc"))}</p>
            </div>
            <div class="row wrap">
              ${badgeHtml(t("translation.currentTranscript"), "ok")}
              ${badgeHtml(`v${esc(String(version.version_no ?? ""))}`, "neutral")}
            </div>
          </div>
          <div class="meta-row">
            <span>${esc(t("translation.segments"))}: ${esc(String(total))}</span>
            <span>${esc(t("translation.missingCount"))}: ${esc(String(missing))}</span>
            ${version.media ? `<span>${esc(version.media.original_name || version.media.id)}</span>` : ""}
            <span>${esc(formatDate(version.created_at, getLanguage()))}</span>
          </div>
          <form id="translation-form" class="stack" novalidate>
            <label class="checkbox">
              <input type="checkbox" id="translation-override">
              <span>${esc(t("translation.override"))}</span>
            </label>
            <p class="field-hint">${esc(t("translation.overrideHint"))}</p>
            <div class="row wrap">
              <span class="muted small">${esc(t("translation.toTranslate"))}: <strong id="translation-to-count">${esc(String(missing))}</strong></span>
            </div>
            <div class="form-actions">
              <button type="submit" class="btn btn-primary" id="translation-submit"${isBindingValid(currentBinding()) && total > 0 ? "" : " disabled"}>${esc(t("translation.start"))}</button>
              <span class="muted small">${esc(t("translation.missingOnly"))}</span>
            </div>
            <div id="translation-binding-warning"></div>
            <div id="translation-error"></div>
          </form>
          ${alertHtml(t("translation.translateHint"), "info")}
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>${esc(t("quality.segment"))}</th>
                  <th>${esc(t("transcript.originalText"))}</th>
                  <th>${esc(t("transcript.translatedText"))}</th>
                </tr>
              </thead>
              <tbody>
                ${segments.length
                  ? segments.map((segment) => `
                    <tr>
                      <td>${esc(String(Number(segment.idx) + 1))}</td>
                      <td class="wrap-any">${esc(segment.text || "")}</td>
                      <td class="wrap-any">${segment.translated_text ? esc(segment.translated_text) : `<span class="muted">${esc(t("common.none"))}</span>`}</td>
                    </tr>`).join("")
                  : `<tr><td colspan="3"><div class="empty"><strong>${esc(t("transcript.noSegments"))}</strong></div></td></tr>`}
              </tbody>
            </table>
          </div>
        </div>`;

  host.innerHTML = `
    <div class="stack">
      <div class="card stack">
        <div>
          <h2 class="card-title">${esc(t("translation.title"))}</h2>
          <p class="card-sub">${esc(t("translation.desc"))}</p>
        </div>
        <div id="translate-binding" class="stack"></div>
      </div>
      ${transcriptHtml}
    </div>`;

  const form = host.querySelector("#translation-form");
  const override = host.querySelector("#translation-override");
  const count = host.querySelector("#translation-to-count");
  const submit = host.querySelector("#translation-submit");
  const errorBox = host.querySelector("#translation-error");
  const bindingWarning = host.querySelector("#translation-binding-warning");
  const bindingArea = host.querySelector("#translate-binding");

  function renderBindingCard() {
    if (!bindingArea) return;
    if (bindingsError) {
      bindingArea.innerHTML = alertHtml(localizeError(bindingsError), "danger");
      return;
    }
    const binding = currentBinding();
    const selectorState = bindingSelectorState("translation", providers, binding);
    const disabled = Boolean(providersError) || selectorState.disabled || bindingBusy;
    const labels = {
      placeholder: t("providers.selectProvider"),
      invalid: t("providers.invalid"),
    };
    const details =
      selectorState.bindingValid && binding?.provider
        ? `<div class="row row-between wrap">
            <div>
              <div class="field-label">${esc(t("translation.boundProvider"))}</div>
              <strong>${esc(binding.provider.name || binding.provider.id)}</strong>
            </div>
            <div class="row wrap">
              ${badgeHtml(protocolLabel(binding.provider.protocol), "info")}
              ${binding.provider.model ? badgeHtml(binding.provider.model, "neutral") : ""}
            </div>
          </div>`
        : "";
    const addProvider =
      !providersError && !selectorState.bindingValid && selectorState.eligible.length === 0
        ? `<div class="row wrap">
            <span class="muted small">${esc(t("providers.noEligibleProviders"))}</span>
            <a class="btn btn-secondary btn-sm" href="#/providers">${esc(t("providers.addProviderLink"))}</a>
          </div>`
        : "";
    bindingArea.innerHTML = `
      <div class="stack">
        <div class="field">
          <label for="translate-binding-select">${esc(t("providers.currentProvider"))}</label>
          <select id="translate-binding-select" data-binding-role="translation"${disabled ? " disabled" : ""}>
            ${bindingOptionsHtml(selectorState, labels)}
          </select>
        </div>
        <p class="field-hint">${esc(t("providers.globalBindingHint"))}</p>
        ${providersError ? alertHtml(localizeError(providersError), "danger") : ""}
        ${selectorState.invalid ? alertHtml(t("providers.invalidBinding"), "danger") : ""}
        ${details}
        ${addProvider}
      </div>`;
  }

  function syncTranslationControls() {
    const valid = isBindingValid(currentBinding());
    if (bindingWarning) {
      bindingWarning.innerHTML = valid ? "" : alertHtml(t("translation.providerMissingHint"), "warn");
    }
    if (submit && !translationBusy) {
      submit.disabled = !(valid && total > 0);
    }
  }

  async function onBindingChange(event) {
    const select = event.target?.closest?.('select[data-binding-role="translation"]');
    if (!select || bindingBusy) return;
    bindingBusy = true;
    select.disabled = true;
    try {
      const updated = await applyBindingSelection(api, "translation", select.value, currentBinding());
      if (updated) {
        bindings = updated;
        ctx.toast(t("providers.bindingSaved"));
      }
    } catch (error) {
      ctx.toast(localizeError(error), "error");
    } finally {
      bindingBusy = false;
      renderBindingCard();
      syncTranslationControls();
    }
  }

  function updateCount() {
    if (!count) return;
    count.textContent = String(override?.checked ? total : missing);
  }

  async function onSubmit(event) {
    event.preventDefault();
    if (!isBindingValid(currentBinding())) {
      ctx.toast(t("translation.noProvider"), "warn");
      return;
    }
    errorBox.innerHTML = "";
    const previousText = submit.textContent;
    translationBusy = true;
    submit.disabled = true;
    submit.textContent = t("translation.translateInProgress");
    try {
      const response = await api.translate(projectId, { override: Boolean(override?.checked) });
      const task = response?.task;
      ctx.toast(t("translation.queued"), "info");
      helpers.refreshTasks();
      helpers.trackTask(task, {
        successMessage: t("common.done"),
        onSuccess: () => ctx.rerender(),
      });
      submit.textContent = previousText;
    } catch (error) {
      errorBox.innerHTML = alertHtml(localizeError(error), "danger");
      translationBusy = false;
      submit.textContent = previousText;
      syncTranslationControls();
    }
  }

  renderBindingCard();
  syncTranslationControls();

  bindingArea?.addEventListener("change", onBindingChange);
  override?.addEventListener("change", updateCount);
  form?.addEventListener("submit", onSubmit);

  return () => {
    bindingArea?.removeEventListener("change", onBindingChange);
    override?.removeEventListener("change", updateCount);
    form?.removeEventListener("submit", onSubmit);
  };
}
