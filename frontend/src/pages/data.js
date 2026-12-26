import { api } from "../api.js";
import { getLanguage, hasTranslation, localizeError, t } from "../i18n.js";
import {
  alertHtml,
  badgeHtml,
  emptyHtml,
  progressHtml,
  shortIdentifier,
  statusTone,
  taskErrorText,
  taskStatusLabel,
  taskTypeLabel,
} from "../ui.js";
import { esc, formatBytes, formatDate, formatPercent, shortId } from "../utils.js";
import { watchTask } from "../watch.js";

const OPERATIONS = [
  { operation: "scan_orphans", labelKey: "data.scanOrphans", confirmKey: "data.scanOrphansConfirm", runningKey: "data.scanning" },
  { operation: "cleanup_orphans", labelKey: "data.cleanupOrphans", confirmKey: "data.cleanupOrphansConfirm" },
  { operation: "cleanup_temp", labelKey: "data.cleanupTemp", confirmKey: "data.cleanupTempConfirm" },
  { operation: "vacuum", labelKey: "data.vacuum", confirmKey: "data.vacuumConfirm" },
  { operation: "purge_invalid_cache", labelKey: "data.purgeInvalidCache", confirmKey: "data.purgeInvalidCacheConfirm" },
];

function runtimeModeLabel(prefix, value) {
  const key = `data.${prefix}.${value}`;
  return hasTranslation(getLanguage(), key) ? t(key) : String(value ?? "");
}

function backupKindLabel(kind) {
  const key = `data.backupKind.${kind}`;
  return hasTranslation(getLanguage(), key) ? t(key) : String(kind ?? "");
}

export async function renderDataPage(container, ctx) {
  const language = getLanguage();
  let backups = [];
  let backupsError = null;
  let backupsLoaded = false;
  let maintenance = null;
  let maintenanceError = null;
  let disposed = false;
  let refreshing = false;

  const verifying = new Set();
  const deleting = new Set();
  const verifyResults = new Map();
  const backupRuns = new Map();
  let backupSubmitting = null;
  let operationBusy = null;
  let operationConfirmed = false;

  container.innerHTML = `
    <div class="page-head">
      <div>
        <h1>${esc(t("data.title"))}</h1>
        <p class="muted">${esc(t("data.desc"))}</p>
      </div>
      <div class="head-actions">
        <button type="button" class="btn btn-secondary" data-action="refresh">${esc(t("common.refreshData"))}</button>
      </div>
    </div>
    <div id="data-error"></div>

    <div class="card stack">
      <div class="row-between wrap">
        <div>
          <h2 class="card-title">${esc(t("data.backups"))}</h2>
          <p class="card-sub">${esc(t("data.backupsDesc"))}</p>
        </div>
        <div class="row wrap">
          <button type="button" class="btn btn-primary" data-action="create-backup" data-scope="database">${esc(t("data.createDatabase"))}</button>
          <button type="button" class="btn btn-secondary" data-action="create-backup" data-scope="full">${esc(t("data.createFull"))}</button>
        </div>
      </div>
      ${alertHtml(t("data.backupWarning"), "warn")}
      <p class="small muted">${esc(t("data.backupTaskHint"))} <a href="#/tasks">${esc(t("nav.tasks"))}</a></p>
      <div id="backups-area"><div class="row"><span class="spinner" aria-hidden="true"></span><span class="muted">${esc(t("common.loading"))}</span></div></div>
    </div>

    <div class="card stack" id="maintenance-card">
      <div class="row-between wrap">
        <div>
          <h2 class="card-title">${esc(t("data.maintenance"))}</h2>
          <p class="card-sub">${esc(t("data.maintenanceDesc"))}</p>
        </div>
      </div>
      <div id="maintenance-area"><div class="row"><span class="spinner" aria-hidden="true"></span><span class="muted">${esc(t("common.loading"))}</span></div></div>
    </div>

    <div class="card stack">
      <h2 class="card-title">${esc(t("data.restore"))}</h2>
      <p>${esc(t("data.restoreDesc"))}</p>
      ${alertHtml(t("data.restoreWarning"), "warn")}
      <h3>${esc(t("data.restoreCommand"))}</h3>
      <pre><code>${esc(t("data.restoreScript"))}</code>
<code>${esc(t("data.restoreBundleScript"))}</code></pre>
    </div>`;

  const backupsArea = container.querySelector("#backups-area");
  const maintenanceArea = container.querySelector("#maintenance-area");
  const dataError = container.querySelector("#data-error");
  const refreshButton = container.querySelector('[data-action="refresh"]');

  function isIdle() {
    return Boolean(
      maintenance &&
        Number(maintenance.active_task_count || 0) === 0 &&
        !maintenance.maintenance_active,
    );
  }

  function syncPageChrome() {
    if (refreshButton) refreshButton.disabled = refreshing;
    document.querySelectorAll?.('[data-action="refresh"]');
  }

  function syncBackupButtons() {
    const busy = Boolean(backupSubmitting) || backupRuns.size > 0;
    container.querySelectorAll('[data-action="create-backup"]').forEach((button) => {
      button.disabled = busy;
    });
  }

  function syncOperationButtons() {
    const canRun = isIdle() && operationConfirmed && !operationBusy;
    container.querySelectorAll('[data-action="run-maintenance"]').forEach((button) => {
      const supported = maintenance?.supported_operations;
      const isSupported = !Array.isArray(supported) || supported.includes(button.dataset.operation);
      button.disabled = !canRun || !isSupported;
    });
  }

  function renderBackups() {
    if (!backupsArea || disposed) return;
    syncBackupButtons();
    const sections = [];
    if (backupsError) {
      sections.push(
        `${alertHtml(localizeError(backupsError), "danger")}
         <div><button type="button" class="btn btn-secondary btn-sm" data-action="refresh">${esc(t("common.refreshData"))}</button></div>`,
      );
    }
    if (!backups.length) {
      if (!backupsError) {
        sections.push(emptyHtml(t("data.emptyBackups"), t("data.backupsDesc")));
      } else if (!backupsLoaded) {
        sections.push("");
      }
    } else {
      const rows = backups
        .map((backup) => {
          const filename = backup.filename || "";
          const isVerifying = verifying.has(filename);
          const isDeleting = deleting.has(filename);
          const verification = verifyResults.get(filename);
          const kindLabel = backupKindLabel(backup.kind);
          const sha = backup.sha256 ? shortId(backup.sha256, 14) : t("common.none");
          let stateMarkup = "";
          if (backup.invalid) {
            stateMarkup = badgeHtml(t("data.invalid"), "danger");
          }
          if (verification?.ok) {
            stateMarkup = `${badgeHtml(t("data.verified"), "ok")}${verification.schemaVersion ? `<span class="small muted">${esc(t("data.schema"))}: ${esc(String(verification.schemaVersion))}</span>` : ""}${verification.members ? `<span class="small muted">${esc(String(verification.members))} ${esc(t("data.files"))}</span>` : ""}`;
          } else if (verification && !verification.ok) {
            stateMarkup = `${badgeHtml(t("data.invalid"), "danger")}<div class="task-error">${esc(verification.error)}</div>`;
          }
          return `
            <tr data-backup="${esc(filename)}">
              <td>
                <span class="mono wrap-any">${esc(filename)}</span>
                <div class="small muted">${stateMarkup}</div>
              </td>
              <td>${badgeHtml(kindLabel, backup.kind === "full" ? "info" : "neutral")}</td>
              <td>${esc(formatBytes(backup.size_bytes || 0))}</td>
              <td><span class="mono" title="${esc(backup.sha256 || "")}">${esc(sha)}</span></td>
              <td class="small muted">${esc(formatDate(backup.created_at, language))}</td>
              <td>
                <div class="row wrap">
                  <button type="button" class="btn btn-secondary btn-sm" data-action="verify-backup" data-filename="${esc(filename)}"${isVerifying || isDeleting ? " disabled" : ""}>${esc(isVerifying ? t("data.verifyRunning") : t("data.verify"))}</button>
                  <a class="btn btn-secondary btn-sm" href="${esc(api.backupDownloadUrl(filename))}" download="${esc(filename)}">${esc(t("data.download"))}</a>
                  <button type="button" class="btn btn-danger btn-sm" data-action="delete-backup" data-filename="${esc(filename)}"${isVerifying || isDeleting ? " disabled" : ""}>${esc(t("data.delete"))}</button>
                </div>
              </td>
            </tr>`;
        })
        .join("");
      sections.push(`
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>${esc(t("data.filename"))}</th>
                <th>${esc(t("data.kind"))}</th>
                <th>${esc(t("data.size"))}</th>
                <th>${esc(t("data.sha"))}</th>
                <th>${esc(t("data.createdAt"))}</th>
                <th>${esc(t("common.actions"))}</th>
              </tr>
            </thead>
            <tbody>${rows}</tbody>
          </table>
        </div>`);
    }
    backupsArea.innerHTML = sections.join("");
    syncBackupButtons();
  }

  function activeTasksMarkup() {
    const active = Array.isArray(maintenance?.active_tasks) ? maintenance.active_tasks : [];
    if (!active.length) return `<div class="empty"><strong>${esc(t("data.noActiveTasks"))}</strong></div>`;
    return `
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>${esc(t("tasks.typeLabel"))}</th>
              <th>${esc(t("common.status"))}</th>
              <th>${esc(t("tasks.progress"))}</th>
            </tr>
          </thead>
          <tbody>
            ${active
              .map(
                (task) => `
                <tr>
                  <td>
                    <a href="#/tasks">${esc(taskTypeLabel(task.type))}</a>
                    <div class="mono small muted">${esc(shortIdentifier(task.id || ""))}${task.project_id ? "" : ` · ${esc(t("tasks.globalTask"))}`}</div>
                  </td>
                  <td>${badgeHtml(taskStatusLabel(task.status), statusTone(task.status))}</td>
                  <td>${progressHtml(task.progress ?? 0, t("common.progress"))}<span class="small muted">${esc(formatPercent(task.progress ?? 0))}</span></td>
                </tr>`,
              )
              .join("")}
          </tbody>
        </table>
      </div>`;
  }

  function orphanMarkup() {
    const orphans = maintenance?.orphans || {};
    const entries = Array.isArray(orphans.entries) ? orphans.entries : [];
    if (!Number(orphans.count || 0)) {
      return `<p class="muted small">${esc(t("data.orphansEmpty"))}</p>`;
    }
    const list = entries
      .map(
        (entry) => `
        <li class="row-between">
          <code class="mono wrap-any">${esc(entry.relative_path)}</code>
          <span class="small muted">${esc(formatBytes(entry.size_bytes))}</span>
        </li>`,
      )
      .join("");
    return `
      <details>
        <summary>${esc(t("data.expandOrphans"))} (${esc(String(orphans.count))})</summary>
        <div class="details-body">
          <ul class="stack">${list}</ul>
        </div>
      </details>`;
  }

  function directoryMarkup() {
    const directories = maintenance?.directories || {};
    const names = Object.keys(directories);
    if (!names.length) return `<p class="muted small">${esc(t("common.noData"))}</p>`;
    return `
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>${esc(t("data.path"))}</th>
              <th>${esc(t("data.files"))}</th>
              <th>${esc(t("data.size"))}</th>
            </tr>
          </thead>
          <tbody>
            ${names
              .map((name) => {
                const directory = directories[name] || {};
                return `
                  <tr>
                    <td><span class="mono small">${esc(name)}</span><div class="mono small muted wrap-any">${esc(directory.path || "")}</div></td>
                    <td>${esc(String(directory.files ?? 0))}</td>
                    <td>${esc(formatBytes(directory.size_bytes || 0))}</td>
                  </tr>`;
              })
              .join("")}
          </tbody>
        </table>
      </div>`;
  }

  function maintenanceOperationsMarkup() {
    const supported = maintenance?.supported_operations;
    const idle = isIdle();
    if (!idle) {
      const messages = [];
      if (Number(maintenance?.active_task_count || 0) > 0) messages.push(t("data.needIdle"));
      if (maintenance?.maintenance_active) messages.push(t("data.needIdle"));
      if (messages.length) {
        // Keep a single, clear message when either active tasks or the lock blocks operations.
      }
    }
    const buttons = OPERATIONS.map((item) => {
      const isSupported = !Array.isArray(supported) || supported.includes(item.operation);
      const isBusy = operationBusy === item.operation;
      const label = isBusy ? t("common.working") : t(item.labelKey);
      return `<button type="button" class="btn btn-secondary" data-action="run-maintenance" data-operation="${esc(item.operation)}"${(!idle || !operationConfirmed || operationBusy || !isSupported) ? " disabled" : ""}>${esc(label)}</button>`;
    }).join("");
    return `
      <div class="field">
        <label class="checkbox">
          <input type="checkbox" id="maintenance-confirm"${operationConfirmed ? " checked" : ""}${operationBusy ? " disabled" : ""}>
          <span>${esc(t("data.confirm"))}</span>
        </label>
        <span class="field-hint">${esc(t("data.confirmRequired"))}</span>
      </div>
      <div class="row wrap">${buttons}</div>`;
  }

  function renderMaintenance() {
    if (!maintenanceArea || disposed) return;
    const chunks = [];
    if (maintenanceError) {
      chunks.push(
        `${alertHtml(localizeError(maintenanceError), "danger")}
         <div><button type="button" class="btn btn-secondary btn-sm" data-action="refresh">${esc(t("common.refreshData"))}</button></div>`,
      );
    }
    if (!maintenance) {
      maintenanceArea.innerHTML = chunks.join("");
      return;
    }
    const idle = isIdle();
    const activeCount = Number(maintenance.active_task_count || 0);
    const db = maintenance.database || {};
    const disk = maintenance.disk || {};
    const invalidCache = maintenance.invalid_tts_cache || {};
    const orphans = maintenance.orphans || {};
    const usedPercent = Number(disk.total_bytes) > 0 ? (Number(disk.used_bytes || 0) / Number(disk.total_bytes)) * 100 : 0;

    if (!idle) chunks.push(alertHtml(t("data.needIdle"), "warn"));
    if (maintenance.worker_mode === "disabled") chunks.push(alertHtml(t("data.workerDisabled"), "warn"));

    chunks.push(`
      <div class="grid grid-3">
        <div class="stat"><span>${esc(t("data.schema"))}</span><strong>${esc(String(maintenance.schema_version ?? "—"))} / ${esc(String(maintenance.supported_schema_version ?? "—"))}</strong></div>
        <div class="stat"><span>${esc(t("data.engine"))}</span><strong>${esc(runtimeModeLabel("engineMode", maintenance.engine_mode))}</strong></div>
        <div class="stat"><span>${esc(t("data.worker"))}</span><strong>${esc(runtimeModeLabel("workerMode", maintenance.worker_mode))}</strong></div>
        <div class="stat"><span>${esc(t("data.database"))}</span><strong>${esc(formatBytes(db.size_bytes || 0))}</strong><span class="mono small muted wrap-any">${esc(db.path || "")}</span></div>
        <div class="stat"><span>${esc(t("data.orphans"))}</span><strong>${esc(String(orphans.count ?? 0))}</strong><span class="small muted">${esc(formatBytes(orphans.size_bytes || 0))}</span></div>
        <div class="stat"><span>${esc(t("data.invalidCache"))}</span><strong>${esc(String(invalidCache.entries ?? 0))} ${esc(t("data.invalidEntries"))}</strong><span class="small muted">${esc(formatBytes(invalidCache.size_bytes || 0))}</span></div>
      </div>
      <div class="small muted">${esc(t("data.lastChecked"))}: ${esc(formatDate(maintenance.checked_at, language))}${maintenance.python ? ` · Python ${esc(String(maintenance.python))}` : ""}</div>
      <h3>${esc(t("data.disk"))}</h3>
      ${progressHtml(usedPercent, t("data.usedSpace"))}
      <div class="row wrap small muted">
        <span>${esc(t("data.usedSpace"))}: ${esc(formatBytes(disk.used_bytes || 0))}</span>
        <span>${esc(t("data.freeSpace"))}: ${esc(formatBytes(disk.free_bytes || 0))}</span>
        <span>${esc(t("data.totalSpace"))}: ${esc(formatBytes(disk.total_bytes || 0))}</span>
      </div>
      <h3>${esc(t("data.activeTasks"))}</h3>
      <p class="small muted">${esc(t("data.activeTaskList"))}</p>
      ${activeTasksMarkup()}
      <h3>${esc(t("data.orphans"))}</h3>
      <p class="small muted">${esc(t("data.orphansHint"))}</p>
      ${orphanMarkup()}
      <h3>${esc(t("data.operationsHeader"))}</h3>
      ${maintenanceOperationsMarkup()}
      <h3>${esc(t("data.directories"))}</h3>
      ${directoryMarkup()}
    `);
    maintenanceArea.innerHTML = chunks.join("");
    syncOperationButtons();
  }

  async function loadBackups() {
    try {
      const result = await api.listBackups();
      if (disposed) return;
      backups = Array.isArray(result) ? result : [];
      backupsError = null;
      backupsLoaded = true;
    } catch (error) {
      if (disposed) return;
      backupsError = error;
    }
    renderBackups();
  }

  async function loadMaintenance() {
    try {
      const result = await api.maintenanceStatus();
      if (disposed) return;
      maintenance = result;
      maintenanceError = null;
    } catch (error) {
      if (disposed) return;
      maintenanceError = error;
    }
    renderMaintenance();
  }

  async function refreshAll() {
    if (refreshing) return;
    refreshing = true;
    if (refreshButton) refreshButton.disabled = true;
    await Promise.allSettled([loadBackups(), loadMaintenance()]);
    refreshing = false;
    if (refreshButton) refreshButton.disabled = false;
  }

  function watchBackupTask(task, scope) {
    if (!task || !task.id) return;
    const stop = watchTask(task.id, {
      onDone: async (finished) => {
        backupRuns.delete(task.id);
        if (disposed) return;
        if (finished.status === "succeeded") {
          ctx.toast(t("data.backupFinished"), "success");
        } else if (finished.status === "failed") {
          ctx.toast(taskErrorText(finished) || t("common.failed"), "error");
        } else {
          ctx.toast(`${taskTypeLabel(finished.type)}: ${taskStatusLabel(finished.status)}`, "warn");
        }
        await Promise.allSettled([loadBackups(), loadMaintenance()]);
      },
      onError: (error) => {
        backupRuns.delete(task.id);
        if (disposed) return;
        ctx.toast(localizeError(error), "error");
      },
    });
    backupRuns.set(task.id, { stop, scope });
    syncBackupButtons();
  }

  async function createBackup(scope, button) {
    if (backupSubmitting) return;
    backupSubmitting = scope;
    if (button) button.disabled = true;
    syncBackupButtons();
    try {
      const response = await api.createBackup(scope);
      const task = response?.task || response;
      if (disposed) return;
      ctx.toast(t("data.backupQueued"), "info");
      watchBackupTask(task, scope);
      await loadMaintenance();
    } catch (error) {
      if (disposed) return;
      ctx.toast(localizeError(error), "error");
    } finally {
      backupSubmitting = null;
      syncBackupButtons();
    }
  }

  async function verifyBackup(filename) {
    if (verifying.has(filename)) return;
    verifying.add(filename);
    verifyResults.delete(filename);
    renderBackups();
    try {
      const result = await api.verifyBackup(filename);
      if (disposed) return;
      verifyResults.set(filename, {
        ok: true,
        schemaVersion: result?.schema_version,
        members: result?.members,
      });
      ctx.toast(t("data.verified"), "success");
    } catch (error) {
      if (disposed) return;
      verifyResults.set(filename, { ok: false, error: localizeError(error) });
      ctx.toast(localizeError(error), "error");
    } finally {
      verifying.delete(filename);
      renderBackups();
    }
  }

  async function deleteBackup(filename) {
    if (deleting.has(filename)) return;
    if (!window.confirm(t("data.deletePrompt"))) return;
    deleting.add(filename);
    renderBackups();
    try {
      await api.deleteBackup(filename, true);
      if (disposed) return;
      verifyResults.delete(filename);
      ctx.toast(t("data.deleted"), "success");
      await Promise.allSettled([loadBackups(), loadMaintenance()]);
    } catch (error) {
      if (disposed) return;
      ctx.toast(localizeError(error), "error");
    } finally {
      deleting.delete(filename);
      renderBackups();
    }
  }

  async function runOperation(operation) {
    if (operationBusy) return;
    if (!operationConfirmed) {
      ctx.toast(t("data.confirmRequired"), "warn");
      return;
    }
    if (!isIdle()) {
      ctx.toast(t("data.needIdle"), "warn");
      return;
    }
    const meta = OPERATIONS.find((item) => item.operation === operation);
    if (!meta) return;
    if (!window.confirm(t(meta.confirmKey))) return;
    operationBusy = operation;
    operationConfirmed = false;
    renderMaintenance();
    try {
      await api.runMaintenance(operation, true);
      if (disposed) return;
      ctx.toast(t("data.operationDone"), "success");
    } catch (error) {
      if (disposed) return;
      ctx.toast(localizeError(error), "error");
    } finally {
      operationBusy = null;
      await loadMaintenance();
    }
  }

  async function onClick(event) {
    const button = event.target.closest("[data-action]");
    if (!button || disposed) return;
    const action = button.dataset.action;
    if (action === "refresh") {
      await refreshAll();
    } else if (action === "create-backup") {
      await createBackup(button.dataset.scope || "database", button);
    } else if (action === "verify-backup") {
      await verifyBackup(button.dataset.filename || "");
    } else if (action === "delete-backup") {
      await deleteBackup(button.dataset.filename || "");
    } else if (action === "run-maintenance") {
      await runOperation(button.dataset.operation || "");
    }
  }

  function onChange(event) {
    if (event.target?.id === "maintenance-confirm") {
      operationConfirmed = Boolean(event.target.checked);
      syncOperationButtons();
    }
  }

  container.addEventListener("click", onClick);
  container.addEventListener("change", onChange);

  await refreshAll();

  return () => {
    disposed = true;
    container.removeEventListener("click", onClick);
    container.removeEventListener("change", onChange);
    for (const entry of backupRuns.values()) {
      try {
        entry.stop?.();
      } catch {
        // Ignore watcher stop failures.
      }
    }
    backupRuns.clear();
  };
}
