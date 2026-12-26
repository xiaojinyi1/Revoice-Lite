import { api } from "../api.js";
import { projectHash } from "../core.js";
import { getLanguage, localizeError, t } from "../i18n.js";
import {
  alertHtml,
  badgeHtml,
  emptyHtml,
  languageLabel,
  progressHtml,
  shortIdentifier,
  statusTone,
  taskErrorText,
  taskStatusLabel,
  taskTypeLabel,
} from "../ui.js";
import { esc, formatDate, formatPercent, shortId } from "../utils.js";
import { isTerminalTask, watchTask } from "../watch.js";
import { renderMediaTab } from "./project-media.js";
import { renderTranscriptTab } from "./project-transcript.js";
import { renderTranslateTab } from "./project-translate.js";
import { renderDubTab } from "./project-dub.js";
import { renderQualityTab } from "./project-quality.js";
import { renderMatchTab } from "./project-match.js";
import { renderArtifactsTab } from "./project-artifacts.js";

const TABS = ["media", "transcript", "translate", "dub", "quality", "match", "artifacts"];
const TAB_RENDERERS = {
  media: renderMediaTab,
  transcript: renderTranscriptTab,
  translate: renderTranslateTab,
  dub: renderDubTab,
  quality: renderQualityTab,
  match: renderMatchTab,
  artifacts: renderArtifactsTab,
};

function languageCodes(meta) {
  const rows = Array.isArray(meta?.languages) ? meta.languages : [];
  const codes = rows.map((item) => (typeof item === "string" ? item : item.code)).filter(Boolean);
  return codes.length ? codes : ["zh-CN", "en", "ja"];
}

function languageOptions(meta, selected, includeAuto = false) {
  const codes = languageCodes(meta);
  const values = includeAuto ? ["auto", ...codes.filter((code) => code !== "auto")] : codes;
  return values
    .map((code) => `<option value="${esc(code)}"${code === selected ? " selected" : ""}>${esc(languageLabel(code))}</option>`)
    .join("");
}

function taskRowsMarkup(tasks) {
  if (!tasks.length) {
    return `<tr><td colspan="5"><div class="empty"><strong>${esc(t("project.tasksEmpty"))}</strong></div></td></tr>`;
  }
  const language = getLanguage();
  return tasks.map((task) => {
    const canCancel = Boolean(task.can_cancel) || ["queued", "running"].includes(task.status);
    const canRetry = Boolean(task.can_retry) || ["failed", "cancelled", "interrupted"].includes(task.status);
    const errorText = task.error_code || task.error_message ? taskErrorText(task) : "";
    return `
      <tr class="task-row" data-task-id="${esc(task.id)}">
        <td>
          <strong>${esc(taskTypeLabel(task.type))}</strong>
          <div class="mono small muted">${esc(shortIdentifier(task.id))}</div>
        </td>
        <td>${badgeHtml(taskStatusLabel(task.status), statusTone(task.status))}</td>
        <td>${progressHtml(task.progress ?? 0, t("common.progress"))}<span class="small muted">${esc(formatPercent(task.progress ?? 0))}</span></td>
        <td class="small muted">${esc(formatDate(task.created_at, language))}</td>
        <td>
          <div class="row wrap">
            ${canCancel ? `<button type="button" class="btn btn-secondary btn-sm" data-page-action="cancel-task" data-task-id="${esc(task.id)}">${esc(t("tasks.cancel"))}</button>` : ""}
            ${canRetry ? `<button type="button" class="btn btn-secondary btn-sm" data-page-action="retry-task" data-task-id="${esc(task.id)}">${esc(t("tasks.retry"))}</button>` : ""}
          </div>
          ${errorText ? `<div class="task-error">${esc(errorText)}</div>` : ""}
        </td>
      </tr>`;
  }).join("");
}

export async function renderProjectPage(container, ctx) {
  const projectId = ctx.route?.projectId;
  const language = getLanguage();
  container.innerHTML = `
    <div class="row"><span class="spinner" aria-hidden="true"></span><span class="muted">${esc(t("common.loading"))}</span></div>`;

  let project;
  try {
    project = await api.getProject(projectId);
  } catch (error) {
    if (error?.status === 404 || error?.code === "PROJECT_NOT_FOUND") {
      container.innerHTML = `
        <div class="stack">
          <a class="back-link" href="#/projects">${esc(t("project.back"))}</a>
          ${emptyHtml(t("project.notFound"))}
        </div>`;
      return undefined;
    }
    container.innerHTML = `
      <div class="stack">
        <a class="back-link" href="#/projects">${esc(t("project.back"))}</a>
        ${alertHtml(localizeError(error), "danger")}
        <div><button type="button" class="btn btn-primary" id="project-load-retry">${esc(t("common.refreshData"))}</button></div>
      </div>`;
    container.querySelector("#project-load-retry")?.addEventListener("click", () => ctx.rerender());
    return undefined;
  }

  ctx.setTitle(project.name);
  let versions = [];
  let tasks = [];
  let tasksError = null;
  const settled = await Promise.allSettled([
    api.listTranscriptions(projectId),
    api.listTasks({ project_id: projectId, limit: 10 }),
  ]);
  if (settled[0].status === "fulfilled" && Array.isArray(settled[0].value)) versions = settled[0].value;
  if (settled[1].status === "fulfilled" && Array.isArray(settled[1].value)) tasks = settled[1].value;
  else if (settled[1].status === "rejected") tasksError = settled[1].reason;

  let activeTab = ctx.route?.query?.tab || "media";
  if (!TABS.includes(activeTab)) activeTab = "media";
  const currentVersion = versions.find((version) => version.is_current) || null;

  const tabsMarkup = TABS.map((tab) => {
    const href = projectHash(projectId, tab);
    return `<a class="tab${tab === activeTab ? " active" : ""}" href="${esc(href)}"${tab === activeTab ? ' aria-current="page"' : ""}>${esc(t(`project.tabs.${tab}`))}</a>`;
  }).join("");

  const statsMarkup = `
    <div class="meta-row" id="project-stats">
      <span class="badge badge-neutral" id="project-language-pair">${esc(t("project.sourceToTarget", {
        source: languageLabel(project.source_language),
        target: languageLabel(project.target_language),
      }))}</span>
      <span class="badge badge-neutral">${esc(t("projects.media"))}: <strong id="project-media-count">${esc(String(project.media_count ?? 0))}</strong></span>
      <span class="badge badge-neutral">${esc(t("projects.versions"))}: <strong id="project-version-count">${esc(String(project.transcription_version_count ?? 0))}</strong></span>
      <span class="badge badge-neutral">${esc(t("projects.artifacts"))}: <strong id="project-artifact-count">${esc(String(project.artifact_count ?? 0))}</strong></span>
      ${currentVersion ? `<span class="badge badge-info" id="project-current-version">${esc(t("project.currentVersion", { version: currentVersion.version_no ?? "" }))}</span>` : ""}
      ${project.latest_snapshot_id ? `<span class="badge badge-neutral" id="project-latest-snapshot">${esc(t("project.snapshot"))}: ${esc(shortId(project.latest_snapshot_id, 8))}</span>` : ""}
    </div>`;

  const latestStatus = tasks[0]?.status || project.latest_task_status || null;

  container.innerHTML = `
    <div class="stack">
      <a class="back-link" href="#/projects">${esc(t("project.back"))}</a>
      <div class="page-head">
        <div>
          <h1 class="title-line">
            <span id="project-name">${esc(project.name)}</span>
            <span id="project-latest-task">${latestStatus ? badgeHtml(taskStatusLabel(latestStatus), statusTone(latestStatus)) : ""}</span>
          </h1>
          <p class="muted" id="project-description">${esc(project.description || t("common.noData"))}</p>
          ${statsMarkup}
        </div>
        <div class="head-actions">
          <button type="button" class="btn btn-secondary" data-page-action="toggle-edit">${esc(t("common.edit"))}</button>
          <button type="button" class="btn btn-secondary" data-page-action="reload">${esc(t("common.refreshData"))}</button>
          <button type="button" class="btn btn-danger" data-page-action="toggle-delete">${esc(t("project.delete"))}</button>
        </div>
      </div>

      <form class="card stack" id="project-edit-form" hidden novalidate>
        <h2 class="card-title">${esc(t("common.edit"))}</h2>
        <div class="form-grid">
          <div class="field">
            <label for="project-edit-name">${esc(t("common.name"))} *</label>
            <input id="project-edit-name" name="name" type="text" maxlength="120" value="${esc(project.name)}" required>
          </div>
          <div class="field">
            <label for="project-edit-description">${esc(t("common.description"))} (${esc(t("common.optional"))})</label>
            <textarea id="project-edit-description" name="description" rows="2" maxlength="2000">${esc(project.description || "")}</textarea>
          </div>
          <div class="field">
            <label for="project-edit-source">${esc(t("projects.sourceLanguage"))}</label>
            <select id="project-edit-source" name="source_language">${languageOptions(ctx.state.meta, project.source_language, true)}</select>
          </div>
          <div class="field">
            <label for="project-edit-target">${esc(t("projects.targetLanguage"))}</label>
            <select id="project-edit-target" name="target_language">${languageOptions(ctx.state.meta, project.target_language)}</select>
          </div>
        </div>
        <div class="form-actions">
          <button type="submit" class="btn btn-primary">${esc(t("common.save"))}</button>
          <button type="button" class="btn btn-secondary" data-page-action="cancel-edit">${esc(t("common.cancel"))}</button>
        </div>
        <div class="js-edit-error"></div>
      </form>

      <div class="card stack" id="project-delete-panel" hidden>
        ${alertHtml(t("project.deleteHint"), "warn")}
        <p>${esc(t("project.deletePrompt", { name: project.name }))}</p>
        <div class="field">
          <label for="project-delete-confirm">${esc(t("common.name"))}</label>
          <input id="project-delete-confirm" type="text" autocomplete="off" placeholder="${esc(project.name)}">
        </div>
        <div class="form-actions">
          <button type="button" class="btn btn-danger" data-page-action="confirm-delete">${esc(t("project.delete"))}</button>
          <button type="button" class="btn btn-secondary" data-page-action="cancel-delete">${esc(t("common.cancel"))}</button>
        </div>
        <div id="project-delete-error"></div>
      </div>

      <div class="alert alert-info" id="project-refresh-hint" hidden>
        <div class="row row-between wrap">
          <span>${esc(t("project.refreshNeeded"))}</span>
          <button type="button" class="btn btn-secondary btn-sm" data-page-action="reload">${esc(t("common.refreshData"))}</button>
        </div>
      </div>

      <div class="tabs">${tabsMarkup}</div>
      <div id="project-tab" class="stack"></div>

      <div class="card stack">
        <div class="row row-between wrap">
          <div>
            <h2 class="card-title">${esc(t("project.tasks"))}</h2>
            <p class="card-sub">${esc(t("tasks.oneAtATime"))}</p>
          </div>
          <div class="row wrap">
            <a class="btn btn-secondary btn-sm" href="#/tasks">${esc(t("nav.tasks"))}</a>
            <button type="button" class="btn btn-ghost btn-sm" data-page-action="tasks-refresh">${esc(t("tasks.refresh"))}</button>
          </div>
        </div>
        <div id="project-tasks-error"></div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>${esc(t("tasks.typeLabel"))}</th>
                <th>${esc(t("common.status"))}</th>
                <th>${esc(t("common.progress"))}</th>
                <th>${esc(t("tasks.createdAt"))}</th>
                <th>${esc(t("common.actions"))}</th>
              </tr>
            </thead>
            <tbody id="project-tasks-body"></tbody>
          </table>
        </div>
      </div>
    </div>`;

  const tabHost = container.querySelector("#project-tab");
  const tasksBody = container.querySelector("#project-tasks-body");
  const tasksErrorBox = container.querySelector("#project-tasks-error");
  const refreshHint = container.querySelector("#project-refresh-hint");
  const editForm = container.querySelector("#project-edit-form");
  const deletePanel = container.querySelector("#project-delete-panel");
  const deleteInput = container.querySelector("#project-delete-confirm");
  const deleteError = container.querySelector("#project-delete-error");
  const editError = editForm?.querySelector(".js-edit-error");
  const latestTaskEl = container.querySelector("#project-latest-task");

  let disposed = false;
  let tabCleanup = null;
  let pollTimer = null;
  let tabRender = null;

  const watchers = new Map();
  const watchedTaskIds = new Set();
  const knownStatuses = new Map(tasks.map((task) => [task.id, task.status]));
  const knownTaskIds = new Set(tasks.map((task) => task.id));
  let taskNotificationInFlight = false;

  function showRefreshHint() {
    if (refreshHint) refreshHint.hidden = false;
  }

  function renderTasks() {
    if (!tasksBody) return;
    tasksBody.innerHTML = taskRowsMarkup(tasks);
  }

  function updateLatestTaskBadge(status) {
    if (!latestTaskEl) return;
    latestTaskEl.innerHTML = status
      ? badgeHtml(taskStatusLabel(status), statusTone(status))
      : "";
  }

  async function refreshHeaderData() {
    try {
      const fresh = await api.getProject(projectId);
      if (!fresh || disposed) return;
      project = fresh;
      const mediaCount = container.querySelector("#project-media-count");
      const versionCount = container.querySelector("#project-version-count");
      const artifactCount = container.querySelector("#project-artifact-count");
      if (mediaCount) mediaCount.textContent = String(fresh.media_count ?? 0);
      if (versionCount) versionCount.textContent = String(fresh.transcription_version_count ?? 0);
      if (artifactCount) artifactCount.textContent = String(fresh.artifact_count ?? 0);
      const snapshotBadge = container.querySelector("#project-latest-snapshot");
      if (snapshotBadge) {
        snapshotBadge.textContent = `${t("project.snapshot")}: ${shortIdentifier(fresh.latest_snapshot_id || "")}`;
        snapshotBadge.hidden = !fresh.latest_snapshot_id;
      }
    } catch {
      // Header refresh is best-effort; the page remains usable from existing data.
    }
  }

  function observeTasks(nextTasks, { notify = true } = {}) {
    if (notify) {
      const transitions = [];
      for (const task of nextTasks) {
        const previous = knownStatuses.get(task.id);
        const isNew = !knownTaskIds.has(task.id);
        const nowTerminal = isTerminalTask(task);
        if (!watchedTaskIds.has(task.id) && nowTerminal && (previous !== undefined ? !["succeeded", "failed", "cancelled", "interrupted"].includes(previous) : isNew)) {
          transitions.push(task);
        }
      }
      if (transitions.length) {
        for (const task of transitions) {
          if (task.status === "succeeded") ctx.toast(t("common.done"), "success");
          else if (task.status === "failed") ctx.toast(taskErrorText(task) || t("common.failed"), "error");
          else ctx.toast(`${taskTypeLabel(task.type)}: ${taskStatusLabel(task.status)}`, "warn");
        }
        showRefreshHint();
        void refreshHeaderData();
      }
    }
    tasks = nextTasks;
    knownStatuses.clear();
    for (const task of tasks) {
      knownStatuses.set(task.id, task.status);
      knownTaskIds.add(task.id);
    }
    renderTasks();
    if (tasksError) {
      tasksError = null;
      if (tasksErrorBox) tasksErrorBox.innerHTML = "";
    }
    if (tasks.length) updateLatestTaskBadge(tasks[0].status);
  }

  async function refreshTasks(options = {}) {
    if (disposed) return;
    try {
      const rows = await api.listTasks({ project_id: projectId, limit: 10 });
      if (disposed) return;
      observeTasks(Array.isArray(rows) ? rows : [], options);
    } catch (error) {
      if (disposed) return;
      tasksError = error;
      if (tasksErrorBox) tasksErrorBox.innerHTML = alertHtml(localizeError(error), "danger");
    }
  }

  async function pollTasks() {
    if (disposed || document.hidden || taskNotificationInFlight) return;
    taskNotificationInFlight = true;
    try {
      await refreshTasks({ notify: true });
    } finally {
      taskNotificationInFlight = false;
    }
  }

  function trackTask(task, { successMessage = "", onSuccess = null } = {}) {
    if (!task || !task.id || disposed) return;
    if (watchers.has(task.id)) return;
    watchedTaskIds.add(task.id);
    const stop = watchTask(task.id, {
      onDone: async (finished) => {
        watchers.delete(task.id);
        watchedTaskIds.delete(task.id);
        if (disposed) return;
        if (finished.status === "succeeded") {
          if (successMessage) ctx.toast(successMessage, "success");
        } else if (finished.status === "failed") {
          ctx.toast(taskErrorText(finished) || t("common.failed"), "error");
        } else {
          ctx.toast(`${taskTypeLabel(finished.type)}: ${taskStatusLabel(finished.status)}`, "warn");
        }
        await refreshTasks({ notify: false });
        if (disposed) return;
        if (finished.status === "succeeded" && typeof onSuccess === "function") onSuccess(finished);
        else ctx.rerender();
      },
      onError: (error) => {
        watchers.delete(task.id);
        watchedTaskIds.delete(task.id);
        if (disposed) return;
        ctx.toast(localizeError(error), "error");
        ctx.rerender();
      },
    });
    watchers.set(task.id, stop);
  }

  async function refreshTab() {
    if (disposed || !tabHost) return;
    if (typeof tabCleanup === "function") {
      try {
        tabCleanup();
      } catch {
        // Ignore tab cleanup failures.
      }
      tabCleanup = null;
    }
    tabHost.innerHTML = `<div class="row"><span class="spinner" aria-hidden="true"></span><span class="muted">${esc(t("common.loading"))}</span></div>`;
    const renderer = TAB_RENDERERS[activeTab];
    try {
      const cleanup = await renderer(tabHost, helpers);
      if (disposed) {
        if (typeof cleanup === "function") cleanup();
      } else {
        tabCleanup = typeof cleanup === "function" ? cleanup : null;
      }
    } catch (error) {
      if (!disposed) tabHost.innerHTML = alertHtml(localizeError(error), "danger");
    }
  }

  const helpers = {
    projectId,
    project,
    ctx,
    refreshTasks: () => refreshTasks({ notify: false }),
    trackTask,
  };

  function switchPanel(panel) {
    if (editForm) editForm.hidden = panel !== "edit";
    if (deletePanel) deletePanel.hidden = panel !== "delete";
    if (panel === "edit") editForm?.querySelector("input")?.focus();
    if (panel === "delete") deleteInput?.focus();
  }

  async function saveProject(event) {
    event.preventDefault();
    if (!editForm || !editError) return;
    editError.innerHTML = "";
    const formData = new FormData(editForm);
    const payload = {
      name: String(formData.get("name") || "").trim(),
      description: String(formData.get("description") || "").trim(),
      source_language: String(formData.get("source_language") || "auto"),
      target_language: String(formData.get("target_language") || "zh-CN"),
    };
    if (!payload.name) {
      editError.innerHTML = alertHtml(localizeError({ code: "VALIDATION_ERROR" }), "danger");
      return;
    }
    const submit = editForm.querySelector('button[type="submit"]');
    const originalText = submit?.textContent || "";
    if (submit) {
      submit.disabled = true;
      submit.textContent = t("common.saving");
    }
    try {
      await api.updateProject(projectId, payload);
      ctx.toast(t("common.saved"), "success");
      ctx.rerender();
    } catch (error) {
      editError.innerHTML = alertHtml(localizeError(error), "danger");
      if (submit) {
        submit.disabled = false;
        submit.textContent = originalText;
      }
    }
  }

  async function confirmDelete() {
    if (!deleteError) return;
    deleteError.innerHTML = "";
    const entered = deleteInput?.value || "";
    if (entered.trim() !== project.name) {
      deleteError.innerHTML = alertHtml(localizeError({ code: "CONFIRMATION_REQUIRED" }), "danger");
      return;
    }
    const button = container.querySelector('[data-page-action="confirm-delete"]');
    const originalText = button?.textContent || "";
    if (button) {
      button.disabled = true;
      button.textContent = t("common.working");
    }
    try {
      await api.deleteProject(projectId, entered.trim());
      ctx.toast(t("project.deleted"), "success");
      ctx.navigate("#/projects");
    } catch (error) {
      deleteError.innerHTML = alertHtml(localizeError(error), "danger");
      if (button) {
        button.disabled = false;
        button.textContent = originalText;
      }
    }
  }

  async function handleTaskAction(event, action, taskId) {
    if (!taskId) return;
    const button = event.target.closest("[data-page-action]");
    if (action === "cancel-task") {
      if (!window.confirm(t("tasks.cancelConfirm"))) return;
      if (button) button.disabled = true;
      try {
        await api.cancelTask(taskId);
        ctx.toast(t("tasks.cancelledNotice"), "info");
        await refreshTasks({ notify: false });
      } catch (error) {
        ctx.toast(localizeError(error), "error");
        if (button) button.disabled = false;
      }
    } else if (action === "retry-task") {
      if (button) button.disabled = true;
      try {
        const response = await api.retryTask(taskId);
        ctx.toast(t("tasks.retryQueued"), "info");
        const retried = response?.task;
        if (retried?.id) {
          trackTask(retried, {
            successMessage: t("common.done"),
            onSuccess: () => {
              showRefreshHint();
              void refreshTasks({ notify: false });
            },
          });
        }
        await refreshTasks({ notify: false });
      } catch (error) {
        ctx.toast(localizeError(error), "error");
        if (button) button.disabled = false;
      }
    }
  }

  async function onClick(event) {
    const button = event.target.closest("[data-page-action]");
    if (!button) return;
    const action = button.dataset.pageAction;
    if (action === "reload") {
      ctx.rerender();
    } else if (action === "toggle-edit") {
      switchPanel(editForm?.hidden ? "edit" : null);
    } else if (action === "cancel-edit") {
      editForm?.reset();
      if (editError) editError.innerHTML = "";
      switchPanel(null);
    } else if (action === "toggle-delete") {
      deleteInput && (deleteInput.value = "");
      if (deleteError) deleteError.innerHTML = "";
      switchPanel(deletePanel?.hidden ? "delete" : null);
    } else if (action === "cancel-delete") {
      if (deleteInput) deleteInput.value = "";
      if (deleteError) deleteError.innerHTML = "";
      switchPanel(null);
    } else if (action === "confirm-delete") {
      await confirmDelete();
    } else if (action === "tasks-refresh") {
      await refreshTasks({ notify: false });
    } else if (action === "cancel-task" || action === "retry-task") {
      await handleTaskAction(event, action, button.dataset.taskId);
    }
  }

  container.addEventListener("click", onClick);
  editForm?.addEventListener("submit", saveProject);

  updateLatestTaskBadge(latestStatus);
  renderTasks();
  if (tasksError) tasksErrorBox.innerHTML = alertHtml(localizeError(tasksError), "danger");

  await refreshTab();

  const startPolling = () => {
    if (pollTimer) window.clearInterval(pollTimer);
    pollTimer = window.setInterval(() => void pollTasks(), 2500);
  };
  startPolling();

  return () => {
    disposed = true;
    if (pollTimer) window.clearInterval(pollTimer);
    pollTimer = null;
    container.removeEventListener("click", onClick);
    editForm?.removeEventListener("submit", saveProject);
    for (const stop of watchers.values()) {
      try {
        stop();
      } catch {
        // Ignore watcher stop failures.
      }
    }
    watchers.clear();
    watchedTaskIds.clear();
    if (typeof tabCleanup === "function") {
      try {
        tabCleanup();
      } catch {
        // Ignore tab cleanup failures.
      }
      tabCleanup = null;
    }
  };
}
