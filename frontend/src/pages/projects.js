import { api } from "../api.js";
import { localizeError, t } from "../i18n.js";
import { alertHtml, badgeHtml, statusTone, taskStatusLabel } from "../ui.js";
import { esc, formatDate, formatBytes } from "../utils.js";
import { languageLabel } from "../ui.js";

function languageOptions(ctx, { includeAuto = false, selected = "" } = {}) {
  const codes = (ctx.state.meta?.languages || []).map((item) => item.code);
  const values = includeAuto ? ["auto", ...codes] : codes;
  return values
    .map((code) => {
      const label = languageLabel(code);
      return `<option value="${esc(code)}"${code === selected ? " selected" : ""}>${esc(label)}</option>`;
    })
    .join("");
}

const PROJECT_MARK = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M4 10.5v3M8 7.5v9M12 4.5v15M16 8.5v7M20 10.5v3"/></svg>`;

function cardMarkup(project, ctx) {
  const latest = project.latest_task_status
    ? badgeHtml(taskStatusLabel(project.latest_task_status), statusTone(project.latest_task_status))
    : badgeHtml(t("common.none"), "neutral");
  const href = `#/projects/${encodeURIComponent(project.id)}`;
  const description = project.description
    ? esc(project.description)
    : esc(t("common.noData"));
  return `
    <article class="card project-card" data-project-id="${esc(project.id)}">
      <div class="project-card-top">
        <span class="project-emblem" aria-hidden="true">${PROJECT_MARK}</span>
        <div class="project-heading">
          <h3 class="title-line"><a class="project-title" href="${href}">${esc(project.name)}</a></h3>
          <p class="project-desc${project.description ? "" : " is-placeholder"}">${description}</p>
        </div>
        <div class="project-status">${latest}</div>
      </div>
      <dl class="project-facts">
        <div><dt>${esc(t("projects.media"))}</dt><dd>${esc(String(project.media_count ?? 0))}</dd></div>
        <div><dt>${esc(t("projects.versions"))}</dt><dd>${esc(String(project.transcription_version_count ?? 0))}</dd></div>
        <div><dt>${esc(t("projects.artifacts"))}</dt><dd>${esc(String(project.artifact_count ?? 0))}</dd></div>
      </dl>
      <div class="project-footer">
        <div class="project-meta">
          <span class="badge badge-accent project-lang">${esc(languageLabel(project.source_language))} <span aria-hidden="true">→</span> ${esc(languageLabel(project.target_language))}</span>
          <span class="project-date">${esc(t("common.createdAt"))} · ${esc(formatDate(project.created_at, ctx.state.settings?.ui_language))}</span>
        </div>
        <div class="project-actions">
          <a class="btn btn-primary btn-sm" href="${href}">${esc(t("projects.open"))}</a>
          <button type="button" class="btn btn-danger btn-sm project-delete-button" data-action="toggle-delete" data-id="${esc(project.id)}">${esc(t("projects.delete"))}</button>
        </div>
      </div>
      <div class="delete-panel" data-delete-panel="${esc(project.id)}" hidden>
        ${alertHtml(t("projects.deleteHint"), "warn")}
        <p>${esc(t("projects.deletePrompt", { name: project.name }))}</p>
        <div class="field">
          <label for="delete-confirm-${esc(project.id)}">${esc(t("projects.name"))}</label>
          <input id="delete-confirm-${esc(project.id)}" type="text" autocomplete="off" data-delete-input="${esc(project.id)}" />
        </div>
        <div class="row">
          <button type="button" class="btn btn-danger btn-sm" data-action="confirm-delete" data-id="${esc(project.id)}">${esc(t("common.delete"))}</button>
          <button type="button" class="btn btn-secondary btn-sm" data-action="cancel-delete">${esc(t("common.cancel"))}</button>
        </div>
        <div class="js-delete-error" data-delete-error="${esc(project.id)}"></div>
      </div>
    </article>`;
}

export async function renderProjectsPage(container, ctx) {
  const languages = languageOptions(ctx, { includeAuto: true, selected: "auto" });
  const targetLanguages = languageOptions(ctx, { selected: "zh-CN" });
  container.innerHTML = `
    <div class="page-head">
      <div>
        <h1>${esc(t("projects.title"))}</h1>
        <p class="muted">${esc(t("projects.subtitle"))}</p>
      </div>
      <div class="head-actions">
        <button type="button" class="btn btn-primary" data-action="toggle-create">${esc(t("projects.new"))}</button>
        <button type="button" class="btn btn-secondary" data-action="toggle-import">${esc(t("projects.import"))}</button>
        <button type="button" class="btn btn-ghost" data-action="refresh">${esc(t("common.refreshData"))}</button>
      </div>
    </div>

    <form class="card stack" id="create-project-form" hidden novalidate>
      <h2>${esc(t("projects.createTitle"))}</h2>
      <div class="form-grid">
        <div class="field">
          <label for="project-name">${esc(t("common.name"))} *</label>
          <input id="project-name" name="name" type="text" maxlength="120" placeholder="${esc(t("projects.namePlaceholder"))}" required />
        </div>
        <div class="field">
          <label for="project-source">${esc(t("projects.sourceLanguage"))}</label>
          <select id="project-source" name="source_language">${languages}</select>
        </div>
        <div class="field">
          <label for="project-target">${esc(t("projects.targetLanguage"))}</label>
          <select id="project-target" name="target_language">${targetLanguages}</select>
        </div>
        <div class="field">
          <label for="project-description">${esc(t("common.description"))} (${esc(t("common.optional"))})</label>
          <textarea id="project-description" name="description" rows="2" maxlength="2000" placeholder="${esc(t("projects.descPlaceholder"))}"></textarea>
        </div>
      </div>
      <div class="js-create-error"></div>
      <div class="row">
        <button type="submit" class="btn btn-primary">${esc(t("common.create"))}</button>
        <button type="button" class="btn btn-secondary" data-action="cancel-create">${esc(t("common.cancel"))}</button>
      </div>
    </form>

    <form class="card stack" id="import-project-form" hidden novalidate>
      <h2>${esc(t("projects.importTitle"))}</h2>
      <p class="muted">${esc(t("projects.importDesc"))}</p>
      <div class="form-grid">
        <div class="field">
          <label for="import-name">${esc(t("common.name"))} *</label>
          <input id="import-name" name="name" type="text" maxlength="120" placeholder="${esc(t("projects.namePlaceholder"))}" required />
        </div>
        <div class="field">
          <label for="import-file">${esc(t("projects.importFile"))} *</label>
          <input id="import-file" name="file" type="file" required />
          <span class="field-hint">${esc(t("projects.importHint"))}</span>
        </div>
        <div class="field">
          <label for="import-source">${esc(t("projects.sourceLanguage"))}</label>
          <select id="import-source" name="source_language">${languages}</select>
        </div>
        <div class="field">
          <label for="import-target">${esc(t("projects.targetLanguage"))}</label>
          <select id="import-target" name="target_language">${targetLanguages}</select>
        </div>
        <div class="field">
          <label for="import-description">${esc(t("common.description"))} (${esc(t("common.optional"))})</label>
          <textarea id="import-description" name="description" rows="2" maxlength="2000" placeholder="${esc(t("projects.descPlaceholder"))}"></textarea>
        </div>
      </div>
      <div class="js-import-error"></div>
      <div class="row">
        <button type="submit" class="btn btn-primary">${esc(t("projects.importSubmit"))}</button>
        <button type="button" class="btn btn-secondary" data-action="cancel-import">${esc(t("common.cancel"))}</button>
      </div>
    </form>

    <div id="projects-list" class="grid"></div>`;

  const listEl = container.querySelector("#projects-list");
  const createForm = container.querySelector("#create-project-form");
  const importForm = container.querySelector("#import-project-form");
  let projects = [];

  function renderList() {
    if (!projects.length) {
      listEl.innerHTML = `
        <div class="empty">
          <strong>${esc(t("projects.emptyTitle"))}</strong>
          <p class="muted">${esc(t("projects.emptyBody"))}</p>
        </div>`;
      return;
    }
    listEl.innerHTML = projects.map((project) => cardMarkup(project, ctx)).join("");
  }

  async function loadProjects() {
    listEl.innerHTML = `<div class="muted">${esc(t("common.loading"))}</div>`;
    try {
      projects = await api.listProjects();
      if (!container.isConnected) return;
      renderList();
    } catch (error) {
      listEl.innerHTML = alertHtml(localizeError(error), "danger");
    }
  }

  function showForm(form) {
    createForm.hidden = form !== createForm;
    importForm.hidden = form !== importForm;
    if (form === createForm) createForm.querySelector("input")?.focus();
    if (form === importForm) importForm.querySelector("input")?.focus();
  }

  async function handleCreate(event) {
    event.preventDefault();
    const errorEl = createForm.querySelector(".js-create-error");
    errorEl.innerHTML = "";
    const data = new FormData(createForm);
    const payload = {
      name: String(data.get("name") || "").trim(),
      description: String(data.get("description") || "").trim(),
      source_language: String(data.get("source_language") || "auto"),
      target_language: String(data.get("target_language") || "zh-CN"),
    };
    if (!payload.name) {
      errorEl.innerHTML = alertHtml(localizeError({ code: "VALIDATION_ERROR" }), "danger");
      createForm.querySelector("#project-name")?.focus();
      return;
    }
    const submit = createForm.querySelector('button[type="submit"]');
    submit.disabled = true;
    const originalLabel = submit.textContent;
    submit.textContent = t("projects.creating");
    try {
      const project = await api.createProject(payload);
      ctx.toast(t("projects.created"));
      createForm.reset();
      showForm(null);
      await loadProjects();
      if (project?.id) {
        ctx.navigate(`#/projects/${encodeURIComponent(project.id)}`);
      }
    } catch (error) {
      errorEl.innerHTML = alertHtml(localizeError(error), "danger");
    } finally {
      submit.disabled = false;
      submit.textContent = originalLabel;
    }
  }

  async function handleImport(event) {
    event.preventDefault();
    const errorEl = importForm.querySelector(".js-import-error");
    errorEl.innerHTML = "";
    const data = new FormData(importForm);
    const name = String(data.get("name") || "").trim();
    const file = data.get("file");
    if (!name || !(file instanceof File) || !file.name) {
      errorEl.innerHTML = alertHtml(localizeError({ code: "VALIDATION_ERROR" }), "danger");
      return;
    }
    const submit = importForm.querySelector('button[type="submit"]');
    submit.disabled = true;
    const originalLabel = submit.textContent;
    submit.textContent = t("projects.importing");
    try {
      const result = await api.importProject({
        name,
        file,
        description: String(data.get("description") || "").trim(),
        source_language: String(data.get("source_language") || "auto"),
        target_language: String(data.get("target_language") || "zh-CN"),
      });
      ctx.toast(t("projects.imported"), "info");
      importForm.reset();
      showForm(null);
      if (result?.project?.id) {
        ctx.navigate(`#/projects/${encodeURIComponent(result.project.id)}`);
      } else {
        await loadProjects();
      }
    } catch (error) {
      errorEl.innerHTML = alertHtml(localizeError(error), "danger");
    } finally {
      submit.disabled = false;
      submit.textContent = originalLabel;
    }
  }

  const onClick = async (event) => {
    const target = event.target.closest("[data-action]");
    if (!target) return;
    const action = target.getAttribute("data-action");
    if (action === "toggle-create") {
      showForm(createForm.hidden ? createForm : null);
    } else if (action === "toggle-import") {
      showForm(importForm.hidden ? importForm : null);
    } else if (action === "cancel-create") {
      createForm.reset();
      showForm(null);
    } else if (action === "cancel-import") {
      importForm.reset();
      showForm(null);
    } else if (action === "refresh") {
      void loadProjects();
    } else if (action === "toggle-delete") {
      const id = target.getAttribute("data-id");
      const panels = container.querySelectorAll("[data-delete-panel]");
      for (const panel of panels) {
        const own = panel.getAttribute("data-delete-panel") === id;
        panel.hidden = own ? !panel.hidden : true;
        if (own && !panel.hidden) panel.querySelector("input")?.focus();
      }
    } else if (action === "cancel-delete") {
      const panel = target.closest("[data-delete-panel]");
      if (panel) {
        panel.hidden = true;
        const input = panel.querySelector("input");
        if (input) input.value = "";
        const errorEl = panel.querySelector(".js-delete-error");
        if (errorEl) errorEl.innerHTML = "";
      }
    } else if (action === "confirm-delete") {
      const id = target.getAttribute("data-id");
      const panel = container.querySelector(`[data-delete-panel="${CSS.escape(id)}"]`);
      if (!panel) return;
      const project = projects.find((item) => item.id === id);
      const input = panel.querySelector("input");
      const errorEl = panel.querySelector(".js-delete-error");
      errorEl.innerHTML = "";
      if (!project) return;
      if ((input?.value || "").trim() !== project.name) {
        errorEl.innerHTML = alertHtml(localizeError({ code: "CONFIRMATION_REQUIRED" }), "danger");
        input?.focus();
        return;
      }
      target.disabled = true;
      const originalLabel = target.textContent;
      target.textContent = t("common.working");
      try {
        await api.deleteProject(id, input.value.trim());
        ctx.toast(t("projects.deleted"));
        await loadProjects();
        if (!ctx.state || projects.length === 0) {
          // Keep the current page: the empty state explains what to do next.
        }
      } catch (error) {
        errorEl.innerHTML = alertHtml(localizeError(error), "danger");
      } finally {
        target.disabled = false;
        target.textContent = originalLabel;
      }
    }
  };

  const onSubmit = (event) => {
    if (event.target === createForm) void handleCreate(event);
    else if (event.target === importForm) void handleImport(event);
  };

  container.addEventListener("click", onClick);
  container.addEventListener("submit", onSubmit);
  await loadProjects();

  return () => {
    container.removeEventListener("click", onClick);
    container.removeEventListener("submit", onSubmit);
  };
}
