import { api } from "../api.js";
import { projectHash } from "../core.js";
import { getLanguage, localizeError, t } from "../i18n.js";
import { alertHtml, artifactKindLabel, badgeHtml, emptyHtml, shortIdentifier } from "../ui.js";
import { esc, formatBytes, formatDate } from "../utils.js";

export async function renderArtifactsTab(host, helpers) {
  const { projectId, ctx } = helpers;
  host.innerHTML = `<div class="row"><span class="spinner" aria-hidden="true"></span><span class="muted">${esc(t("common.loading"))}</span></div>`;

  const results = await Promise.allSettled([
    api.listArtifacts(projectId),
    api.listTranscriptions(projectId),
  ]);
  const [artifactsRes, versionsRes] = results;
  const artifacts = artifactsRes.status === "fulfilled" && Array.isArray(artifactsRes.value) ? artifactsRes.value : [];
  const versions = versionsRes.status === "fulfilled" && Array.isArray(versionsRes.value) ? versionsRes.value : [];
  const loadError = artifactsRes.status === "rejected" ? artifactsRes.reason : null;

  const versionOptions = versions.map((version) => {
    const label = `${t("artifacts.versionOption", { n: version.version_no })}${version.is_current ? ` (${t("artifacts.currentVersion")})` : ""}`;
    return `<option value="${esc(version.id)}">${esc(label)}</option>`;
  }).join("");

  const artifactsMarkup = loadError
    ? alertHtml(localizeError(loadError), "danger")
    : artifacts.length
      ? `<div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>${esc(t("artifacts.kind"))}</th>
                <th>${esc(t("artifacts.size"))}</th>
                <th>${esc(t("artifacts.sha"))}</th>
                <th>${esc(t("artifacts.createdAt"))}</th>
                <th>${esc(t("common.actions"))}</th>
              </tr>
            </thead>
            <tbody>
              ${artifacts.map((artifact) => `<tr>
                <td>
                  <strong>${esc(artifactKindLabel(artifact.kind))}</strong>
                  <div class="mono small muted">${esc(shortIdentifier(artifact.id))}</div>
                </td>
                <td>${esc(formatBytes(artifact.size_bytes))}</td>
                <td class="mono small" title="${esc(artifact.sha256 || "")}">${esc(shortIdentifier(artifact.sha256 || ""))}</td>
                <td class="small muted">${esc(formatDate(artifact.created_at, getLanguage()))}</td>
                <td>
                  <a class="btn btn-secondary btn-sm" href="${esc(api.artifactDownloadUrl(projectId, artifact.id))}" download>${esc(t("artifacts.download"))}</a>
                </td>
              </tr>`).join("")}
            </tbody>
          </table>
        </div>`
      : emptyHtml(t("artifacts.empty"));

  host.innerHTML = `
    <div class="stack">
      <div class="card stack">
        <div>
          <h2 class="card-title">${esc(t("artifacts.subtitleExport"))}</h2>
          <p class="card-sub">${esc(t("artifacts.desc"))}</p>
        </div>
        ${versions.length
          ? ""
          : `<div class="alert alert-info"><div class="stack">
              <span>${esc(t("transcript.empty"))}</span>
              <div><a class="btn btn-secondary btn-sm" href="${esc(projectHash(projectId, "transcript"))}">${esc(t("project.tabs.transcript"))}</a></div>
            </div></div>`}
        <form id="subtitle-export-form" class="stack" novalidate>
          <div class="form-grid">
            <div class="field">
              <label for="subtitle-format">${esc(t("artifacts.format"))}</label>
              <select id="subtitle-format">
                <option value="srt">SRT</option>
                <option value="vtt">VTT</option>
                <option value="txt">TXT</option>
              </select>
            </div>
            <div class="field">
              <label for="subtitle-content">${esc(t("artifacts.content"))}</label>
              <select id="subtitle-content">
                <option value="source">${esc(t("artifacts.sourceContent"))}</option>
                <option value="translation">${esc(t("artifacts.translationContent"))}</option>
              </select>
            </div>
            <div class="field">
              <label for="subtitle-version">${esc(t("artifacts.version"))}</label>
              <select id="subtitle-version">
                <option value="">${esc(t("artifacts.currentVersion"))}</option>
                ${versionOptions}
              </select>
            </div>
          </div>
          <div class="form-actions">
            <button type="submit" class="btn btn-primary" id="subtitle-export-submit"${versions.length ? "" : " disabled"}>${esc(t("artifacts.export"))}</button>
          </div>
          <div id="subtitle-export-error"></div>
        </form>
      </div>
      <div class="card stack">
        <div class="row row-between wrap">
          <h2 class="card-title">${esc(t("artifacts.title"))}</h2>
          ${badgeHtml(String(artifacts.length), "neutral")}
        </div>
        ${artifactsMarkup}
      </div>
    </div>`;

  const form = host.querySelector("#subtitle-export-form");
  const format = host.querySelector("#subtitle-format");
  const content = host.querySelector("#subtitle-content");
  const version = host.querySelector("#subtitle-version");
  const submit = host.querySelector("#subtitle-export-submit");
  const errorBox = host.querySelector("#subtitle-export-error");

  async function onSubmit(event) {
    event.preventDefault();
    errorBox.innerHTML = "";
    if (!submit || submit.disabled) return;
    const previousText = submit.textContent;
    submit.disabled = true;
    submit.textContent = t("artifacts.exporting");
    try {
      await api.exportSubtitles(projectId, {
        format: format?.value || "srt",
        content: content?.value || "source",
        version_id: version?.value || undefined,
      });
      ctx.toast(t("artifacts.exported"), "success");
      ctx.rerender();
    } catch (error) {
      errorBox.innerHTML = alertHtml(localizeError(error), "danger");
      submit.disabled = false;
      submit.textContent = previousText;
    }
  }

  form?.addEventListener("submit", onSubmit);
  return () => form?.removeEventListener("submit", onSubmit);
}
