import { api } from "../api.js";
import { setState } from "../core.js";
import { getLanguage, localizeError, t } from "../i18n.js";
import { alertHtml } from "../ui.js";
import { esc } from "../utils.js";

export async function renderSettingsPage(container, ctx) {
  let settings = ctx.state.settings;
  try {
    settings = await api.getSettings();
    setState({ settings });
  } catch {
    // Fall back to the settings loaded at boot.
  }
  const meta = ctx.state.meta || {};
  const health = ctx.state.health || {};
  const language = settings?.ui_language || getLanguage();
  const languages = meta.languages?.length ? meta.languages : [
    { code: "zh-CN", name: "简体中文" },
    { code: "en", name: "English" },
    { code: "ja", name: "日本語" },
  ];

  container.innerHTML = `
    <div class="page-head">
      <div>
        <h1>${esc(t("settings.title"))}</h1>
        <p>${esc(t("settings.desc"))}</p>
      </div>
    </div>

    <div class="settings-layout">
    <form class="card stack settings-panel" id="settings-form" novalidate>
      <div class="panel-heading">
        <h2 class="card-title">${esc(t("nav.settings"))}</h2>
      </div>
      <div class="form-grid">
        <div class="field">
          <label for="settings-language">${esc(t("settings.uiLanguage"))}</label>
          <select id="settings-language" name="ui_language">
            ${languages
              .map(
                (item) =>
                  `<option value="${esc(item.code)}"${item.code === language ? " selected" : ""}>${esc(t(`language.${item.code}`, undefined, item.code))}</option>`,
              )
              .join("")}
          </select>
          <span class="field-hint">${esc(t("settings.uiLanguageHint"))}</span>
        </div>
        <div class="field">
          <label class="checkbox">
            <input id="settings-auto-quality" name="auto_quality" type="checkbox"${settings?.auto_quality ? " checked" : ""} />
            <span>${esc(t("settings.autoQuality"))}</span>
          </label>
        </div>
        <div class="field">
          <label class="checkbox">
            <input id="settings-use-vision" name="use_vision" type="checkbox"${settings?.use_vision ? " checked" : ""} />
            <span>${esc(t("settings.useVision"))}</span>
          </label>
        </div>
        <div class="field">
          <label class="checkbox">
            <input id="settings-use-audio" name="use_audio" type="checkbox"${settings?.use_audio ? " checked" : ""} />
            <span>${esc(t("settings.useAudio"))}</span>
          </label>
        </div>
        <div class="field span-2">
          <label for="settings-qa-focus">${esc(t("settings.qaFocus"))}</label>
          <textarea id="settings-qa-focus" name="qa_focus" rows="3" maxlength="2000" placeholder="${esc(t("settings.qaFocusPlaceholder"))}">${esc(settings?.qa_focus || "")}</textarea>
        </div>
      </div>
      <div class="js-settings-error"></div>
      <div class="form-actions">
        <button type="submit" class="btn btn-primary" id="settings-submit">${esc(t("settings.save"))}</button>
      </div>
    </form>

    <aside class="settings-side stack">
      <div class="card stack system-card">
        <div>
          <h2 class="card-title">${esc(t("settings.system"))}</h2>
          <p class="card-sub">${esc(t("settings.systemDesc"))}</p>
        </div>
        <dl class="kv">
          <dt>${esc(t("settings.engineMode"))}</dt><dd><span class="mono">${esc(health.engine_mode || meta.engine_mode || "")}</span></dd>
          <dt>${esc(t("settings.workerMode"))}</dt><dd><span class="mono">${esc(health.worker_mode || "")}</span></dd>
          <dt>${esc(t("settings.version"))}</dt><dd><span class="mono">${esc(health.version || meta.version || "")}</span></dd>
          <dt>${esc(t("settings.health"))}</dt><dd>${esc(health.status || "")}</dd>
          <dt>${esc(t("settings.frontendBuilt"))}</dt><dd>${esc(health.frontend_built ? t("common.yes") : t("settings.frontendMissing"))}</dd>
        </dl>
      </div>
      <div class="privacy-note">
        <span class="notice-icon" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l7 3v5.5c0 4.4-2.9 7.9-7 9.5-4.1-1.6-7-5.1-7-9.5V6l7-3Z"/><path d="M8.8 12l2.2 2.2 4.3-4.4"/></svg>
        </span>
        <div class="privacy-copy">
          <strong>${esc(t("settings.privacyTitle"))}</strong>
          <p>${esc(t("settings.privacyBody"))}</p>
          <p>${esc(t("settings.privacyFlagsHint"))}</p>
        </div>
      </div>
    </aside>
    </div>`;

  const form = container.querySelector("#settings-form");
  const errorEl = form.querySelector(".js-settings-error");
  const submit = container.querySelector("#settings-submit");

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    errorEl.innerHTML = "";
    submit.disabled = true;
    const original = submit.textContent;
    submit.textContent = t("common.saving");
    const payload = {
      ui_language: container.querySelector("#settings-language").value,
      auto_quality: container.querySelector("#settings-auto-quality").checked,
      use_vision: container.querySelector("#settings-use-vision").checked,
      use_audio: container.querySelector("#settings-use-audio").checked,
      qa_focus: container.querySelector("#settings-qa-focus").value.trim(),
    };
    try {
      const saved = await api.updateSettings(payload);
      setState({ settings: saved });
      const localeChanged = saved.ui_language !== getLanguage();
      if (localeChanged) {
        ctx.applyLanguage(saved.ui_language);
        ctx.toast(t("settings.saved"));
      } else {
        ctx.toast(t("settings.saved"));
        settings = saved;
      }
    } catch (error) {
      errorEl.innerHTML = alertHtml(localizeError(error), "danger");
    } finally {
      submit.disabled = false;
      submit.textContent = original;
    }
  });
}
