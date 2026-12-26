import { api } from "../api.js";
import { localizeError, t } from "../i18n.js";
import {
  alertHtml,
  badgeHtml,
  parseTaskPayload,
  parseTaskResult,
  progressHtml,
  shortIdentifier,
  statusTone,
  taskErrorText,
  taskStatusLabel,
  taskTypeLabel,
} from "../ui.js";
import { esc, formatDate, formatPercent } from "../utils.js";

const STATUSES = ["queued", "running", "cancelling", "succeeded", "failed", "cancelled", "interrupted"];
const TYPES = ["project_import", "transcribe", "translate", "dub", "quality", "subtitle_export", "backup", "media_delete", "speech"];

function jsonBlock(value) {
  if (value === null || value === undefined) return `<span class="muted small">${esc(t("common.none"))}</span>`;
  let text;
  try {
    text = JSON.stringify(value, null, 2);
  } catch {
    text = String(value);
  }
  return `<pre>${esc(text)}</pre>`;
}

export async function renderTasksPage(container, ctx) {
  const language = ctx.state.settings?.ui_language;
  const state = {
    tasks: [],
    projects: [],
    events: new Map(),
    eventErrors: new Map(),
    open: new Set(),
    loading: false,
    timer: null,
    stopped: false,
  };

  container.innerHTML = `
    <div class="page-head">
      <div>
        <h1>${esc(t("tasks.title"))}</h1>
        <p>${esc(t("tasks.desc"))}</p>
      </div>
      <div class="head-actions">
        <span class="badge badge-ok">${esc(t("tasks.live"))}</span>
        <button type="button" class="btn btn-secondary" id="tasks-refresh">${esc(t("tasks.refresh"))}</button>
      </div>
    </div>

    <div class="card stack">
      <p class="small muted">${esc(t("tasks.oneAtATime"))}</p>
      <div class="form-grid">
        <div class="field">
          <label for="tasks-status-filter">${esc(t("tasks.statusFilter"))}</label>
          <select id="tasks-status-filter">
            <option value="">${esc(t("tasks.allStatuses"))}</option>
            ${STATUSES.map((status) => `<option value="${esc(status)}">${esc(t("tasks.status." + status))}</option>`).join("")}
          </select>
        </div>
        <div class="field">
          <label for="tasks-project-filter">${esc(t("tasks.projectFilter"))}</label>
          <select id="tasks-project-filter">
            <option value="">${esc(t("tasks.allProjects"))}</option>
          </select>
        </div>
        <div class="field">
          <label for="tasks-type-filter">${esc(t("tasks.typeFilter"))}</label>
          <select id="tasks-type-filter">
            <option value="">${esc(t("common.all"))}</option>
            ${TYPES.map((type) => `<option value="${esc(type)}">${esc(t("tasks.type." + type))}</option>`).join("")}
          </select>
        </div>
      </div>
      <div id="tasks-summary" class="muted small"></div>
    </div>

    <div id="tasks-error"></div>
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>${esc(t("tasks.typeLabel"))}</th>
            <th>${esc(t("tasks.project"))}</th>
            <th>${esc(t("common.status"))}</th>
            <th>${esc(t("common.progress"))}</th>
            <th>${esc(t("tasks.createdAt"))}</th>
            <th>${esc(t("common.actions"))}</th>
          </tr>
        </thead>
        <tbody id="tasks-body">
          <tr><td colspan="6" class="muted">${esc(t("common.loading"))}</td></tr>
        </tbody>
      </table>
    </div>`;

  const bodyEl = container.querySelector("#tasks-body");
  const statusFilter = container.querySelector("#tasks-status-filter");
  const projectFilter = container.querySelector("#tasks-project-filter");
  const typeFilter = container.querySelector("#tasks-type-filter");
  const refreshButton = container.querySelector("#tasks-refresh");

  function visibleTasks() {
    const type = typeFilter.value;
    return type ? state.tasks.filter((task) => task.type === type) : state.tasks;
  }

  function eventsMarkup(taskId) {
    const error = state.eventErrors.get(taskId);
    if (error) return alertHtml(localizeError(error), "danger");
    if (!state.events.has(taskId)) return `<div class="muted small">${esc(t("common.loading"))}</div>`;
    const events = state.events.get(taskId) || [];
    if (!events.length) return `<div class="muted small">${esc(t("tasks.noEvents"))}</div>`;
    return `<ul class="task-events">
      ${events.map((event) => `<li><span class="mono">${esc(event.event_type || "")}</span>${event.progress !== undefined && event.progress !== null ? ` · ${esc(formatPercent(event.progress))}` : ""} — ${esc(event.message || "")} <span class="muted">(${esc(formatDate(event.created_at, language))})</span></li>`).join("")}
    </ul>`;
  }

  function detailsMarkup(task) {
    const payload = parseTaskPayload(task);
    const result = parseTaskResult(task);
    return `
      <tr>
        <td colspan="6">
          <div class="stack">
            ${task.error_code || task.error_message ? `<div class="task-error">${esc(taskErrorText(task))}</div>` : ""}
            <details open>
              <summary>${esc(t("tasks.eventsHeader"))}</summary>
              <div class="details-body">${eventsMarkup(task.id)}</div>
            </details>
            <details>
              <summary>${esc(t("tasks.payload"))}</summary>
              <div class="details-body">${jsonBlock(payload)}</div>
            </details>
            <details>
              <summary>${esc(t("tasks.result"))}</summary>
              <div class="details-body">${jsonBlock(result)}</div>
            </details>
          </div>
        </td>
      </tr>`;
  }

  function taskRow(task) {
    const open = state.open.has(task.id);
    const project = state.projects.find((item) => item.id === task.project_id);
    const canCancel = Boolean(task.can_cancel) || ["queued", "running"].includes(task.status);
    const canRetry = Boolean(task.can_retry) || ["failed", "cancelled", "interrupted"].includes(task.status);
    return `
      <tr class="task-row">
        <td>
          <strong>${esc(taskTypeLabel(task.type))}</strong>
          <div class="mono small muted">${esc(shortIdentifier(task.id))}</div>
        </td>
        <td>${task.project_id ? (project ? `<a href="#/projects/${encodeURIComponent(task.project_id)}">${esc(project.name)}</a>` : `<span class="mono small">${esc(shortIdentifier(task.project_id))}</span>`) : `<span class="muted">${esc(t("tasks.global"))}</span>`}</td>
        <td>
          ${badgeHtml(taskStatusLabel(task.status), statusTone(task.status))}
          <div class="small muted">${esc(t("tasks.attempts"))}: ${esc(String(task.attempts ?? 0))}</div>
        </td>
        <td>
          ${progressHtml(task.progress ?? 0, t("common.progress"))}
          <div class="small muted">${esc(formatPercent(task.progress ?? 0))}</div>
        </td>
        <td class="small muted">${esc(formatDate(task.created_at, language))}</td>
        <td>
          <div class="row">
            ${canCancel ? `<button type="button" class="btn btn-secondary btn-sm" data-action="cancel-task" data-id="${esc(task.id)}">${esc(t("tasks.cancel"))}</button>` : ""}
            ${canRetry ? `<button type="button" class="btn btn-secondary btn-sm" data-action="retry-task" data-id="${esc(task.id)}">${esc(t("tasks.retry"))}</button>` : ""}
            <button type="button" class="btn btn-ghost btn-sm" data-action="toggle-task" data-id="${esc(task.id)}">${esc(open ? t("tasks.hideDetails") : t("tasks.showDetails"))}</button>
          </div>
          ${task.error_code ? `<div class="task-error">${esc(taskErrorText(task))}</div>` : ""}
        </td>
      </tr>
      ${open ? detailsMarkup(task) : ""}`;
  }

  function renderTasks() {
    const tasks = visibleTasks();
    const active = state.tasks.filter((task) => ["queued", "running", "cancelling"].includes(task.status)).length;
    const summary = container.querySelector("#tasks-summary");
    if (summary) summary.textContent = t("tasks.runningCount", { count: active });
    if (!tasks.length) {
      bodyEl.innerHTML = `<tr><td colspan="6"><div class="empty"><strong>${esc(t("tasks.empty"))}</strong></div></td></tr>`;
      return;
    }
    bodyEl.innerHTML = tasks.map(taskRow).join("");
  }

  async function fetchEvents(taskId) {
    try {
      const events = await api.getTaskEvents(taskId);
      state.events.set(taskId, Array.isArray(events) ? events : []);
    } catch (error) {
      state.eventErrors.set(taskId, error);
    }
  }

  async function loadTasks({ quiet = false } = {}) {
    if (state.loading) return;
    state.loading = true;
    try {
      const query = { limit: 100 };
      if (statusFilter.value) query.status = statusFilter.value;
      if (projectFilter.value) query.project_id = projectFilter.value;
      const tasks = await api.listTasks(query);
      state.tasks = Array.isArray(tasks) ? tasks : [];
      const errorEl = container.querySelector("#tasks-error");
      if (errorEl) errorEl.innerHTML = "";
      if (!state.stopped) renderTasks();
    } catch (error) {
      if (!quiet) {
        const errorEl = container.querySelector("#tasks-error");
        if (errorEl) errorEl.innerHTML = alertHtml(localizeError(error), "danger");
      }
    } finally {
      state.loading = false;
    }
  }

  async function loadProjects() {
    try {
      const projects = await api.listProjects();
      state.projects = Array.isArray(projects) ? projects : [];
      const selected = projectFilter.value;
      projectFilter.innerHTML = `<option value="">${esc(t("tasks.allProjects"))}</option>${state.projects
        .map((project) => `<option value="${esc(project.id)}">${esc(project.name)}</option>`)
        .join("")}`;
      projectFilter.value = selected;
    } catch {
      // The task list still works without project labels.
    }
  }

  function schedulePoll() {
    if (state.stopped) return;
    state.timer = window.setTimeout(async () => {
      if (!state.stopped && !document.hidden) await loadTasks({ quiet: true });
      schedulePoll();
    }, 2000);
  }

  async function cancelTask(taskId) {
    if (!window.confirm(t("tasks.cancelConfirm"))) return;
    try {
      await api.cancelTask(taskId);
      ctx.toast(t("tasks.cancelledNotice"));
      await loadTasks({ quiet: true });
    } catch (error) {
      ctx.toast(localizeError(error), "error");
    }
  }

  async function retryTask(taskId) {
    try {
      await api.retryTask(taskId);
      ctx.toast(t("tasks.retryQueued"));
      await loadTasks({ quiet: true });
    } catch (error) {
      ctx.toast(localizeError(error), "error");
    }
  }

  const onClick = (event) => {
    const target = event.target.closest("[data-action]");
    if (!target) return;
    const action = target.getAttribute("data-action");
    const id = target.getAttribute("data-id");
    if (action === "toggle-task") {
      if (state.open.has(id)) {
        state.open.delete(id);
        renderTasks();
      } else {
        state.open.add(id);
        renderTasks();
        if (!state.events.has(id) && !state.eventErrors.has(id)) {
          void fetchEvents(id).then(() => {
            if (!state.stopped && state.open.has(id)) renderTasks();
          });
        }
      }
    } else if (action === "cancel-task") {
      void cancelTask(id);
    } else if (action === "retry-task") {
      void retryTask(id);
    }
  };

  const onChange = () => {
    void loadTasks();
  };

  refreshButton.addEventListener("click", () => void loadTasks());
  container.addEventListener("click", onClick);
  statusFilter.addEventListener("change", onChange);
  projectFilter.addEventListener("change", onChange);
  typeFilter.addEventListener("change", onChange);

  await loadProjects();
  await loadTasks();
  schedulePoll();

  return () => {
    state.stopped = true;
    if (state.timer) window.clearTimeout(state.timer);
    container.removeEventListener("click", onClick);
    statusFilter.removeEventListener("change", onChange);
    projectFilter.removeEventListener("change", onChange);
    typeFilter.removeEventListener("change", onChange);
  };
}
