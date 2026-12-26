import { api } from "../api.js";
import { projectHash } from "../core.js";
import { getLanguage, localizeError, t } from "../i18n.js";
import {
  aiStatusLabel,
  alertHtml,
  artifactKindLabel,
  asrStatusLabel,
  badgeHtml,
  degradationHtml,
  emptyHtml,
  evidenceCountsText,
  normalizeReportEvidence,
  qualityIssueHtml,
  reportStatusLabel,
  shortIdentifier,
  statusTone,
  verdictLabel,
  verdictTone,
} from "../ui.js";
import { esc, formatBytes, formatDate, formatPercent, formatTime } from "../utils.js";
import {
  applyBindingSelection,
  bindingOptionsHtml,
  bindingSelectorState,
  isBindingValid,
} from "../binding-selector.js";

function boolLabel(value) {
  return esc(value ? t("common.yes") : t("common.no"));
}

function verdictSpan(verdict) {
  const safe = ["pass", "warn", "fail"].includes(verdict) ? verdict : "warn";
  return `<span class="verdict verdict-${safe}">${esc(verdictLabel(verdict))}</span>`;
}

export async function renderQualityTab(host, helpers) {
  const { projectId, project, ctx } = helpers;
  host.innerHTML = `<div class="row"><span class="spinner" aria-hidden="true"></span><span class="muted">${esc(t("common.loading"))}</span></div>`;

  const results = await Promise.allSettled([
    api.listSnapshots(projectId),
    api.listQualityReports(projectId),
    api.getBindings(),
    api.listTranscriptions(projectId),
    api.listProviders(false),
  ]);
  const [snapshotsRes, reportsRes, bindingsRes, versionsRes, providersRes] = results;
  const snapshots = snapshotsRes.status === "fulfilled" && Array.isArray(snapshotsRes.value) ? snapshotsRes.value : [];
  let reports = reportsRes.status === "fulfilled" && Array.isArray(reportsRes.value) ? reportsRes.value : [];
  let bindings = bindingsRes.status === "fulfilled" ? bindingsRes.value : null;
  const bindingsError = bindingsRes.status === "rejected" ? bindingsRes.reason : null;
  const versions = versionsRes.status === "fulfilled" && Array.isArray(versionsRes.value) ? versionsRes.value : [];
  const providers =
    providersRes.status === "fulfilled" && Array.isArray(providersRes.value) ? providersRes.value : [];
  const providersError = providersRes.status === "rejected" ? providersRes.reason : null;
  let bindingBusy = false;
  const currentBinding = () => bindings?.quality || null;
  let loadError = null;
  for (const result of [snapshotsRes, reportsRes]) {
    if (result.status === "rejected") {
      loadError = result.reason;
      break;
    }
  }

  const versionById = new Map(versions.map((version) => [version.id, version]));
  const settings = ctx.state.settings || {};
  const openReports = new Set(reports[0]?.id ? [reports[0].id] : []);

  function bindingCardMarkup() {
    if (bindingsError) return alertHtml(localizeError(bindingsError), "danger");
    const binding = currentBinding();
    const bindingValid = isBindingValid(binding);
    const selectorState = bindingSelectorState("quality", providers, binding);
    const provider = bindingValid ? binding?.provider : null;
    const disabled = Boolean(providersError) || selectorState.disabled || bindingBusy;
    const capabilities = provider?.capabilities || {};
    const details = provider
      ? `<div class="row row-between wrap">
          <div>
            <div class="field-label">${esc(t("quality.provider"))}</div>
            <strong>${esc(provider.name || provider.id)}</strong>
          </div>
          <div class="row wrap">
            ${provider.model ? badgeHtml(provider.model, "neutral") : ""}
            ${badgeHtml(t("providers.vision"), capabilities.vision ? "ok" : "neutral")}
            ${badgeHtml(t("providers.audio"), capabilities.audio ? "ok" : "neutral")}
          </div>
        </div>`
      : "";
    const unbound = selectorState.unbound
      ? `<div class="alert alert-info">${esc(t("quality.rulesOnly"))} — ${esc(t("providers.noBinding"))}</div>`
      : "";
    const addProvider =
      !providersError && !bindingValid && selectorState.eligible.length === 0
        ? `<div class="row wrap">
            <span class="muted small">${esc(t("providers.noEligibleProviders"))}</span>
            <a class="btn btn-secondary btn-sm" href="#/providers">${esc(t("providers.addProviderLink"))}</a>
          </div>`
        : "";
    return `<div class="stack">
      <div class="field">
        <label for="quality-binding-select">${esc(t("providers.currentProvider"))}</label>
        <select id="quality-binding-select" data-binding-role="quality"${disabled ? " disabled" : ""}>
          ${bindingOptionsHtml(selectorState, {
            noAi: t("providers.noAiOption"),
            invalid: t("providers.invalid"),
          })}
        </select>
      </div>
      <p class="field-hint">${esc(t("providers.globalBindingHint"))}</p>
      ${providersError ? alertHtml(localizeError(providersError), "danger") : ""}
      ${selectorState.invalid ? alertHtml(t("providers.invalidBinding"), "danger") : ""}
      ${details}
      ${unbound}
      ${addProvider}
    </div>`;
  }

  const snapshotOptions = snapshots.map((snapshot) => {
    const version = versionById.get(snapshot.transcription_version_id);
    const parts = [t("quality.snapshotOption", { id: shortIdentifier(snapshot.id) })];
    if (version) parts.push(`v${version.version_no}`);
    parts.push(formatDate(snapshot.created_at, getLanguage()));
    return `<option value="${esc(snapshot.id)}">${esc(parts.join(" · "))}</option>`;
  }).join("");

  const snapshotField = snapshots.length
    ? `<select id="quality-snapshot">
        <option value="">${esc(t("quality.snapshotLatest"))}</option>
        ${snapshotOptions}
      </select>`
    : `<select id="quality-snapshot" disabled><option value="">${esc(t("quality.snapshotLatest"))}</option></select>`;

  function imagesMarkup(images) {
    if (!images.length) return "";
    return `
      <details>
        <summary>${esc(t("quality.images"))} (${images.length})</summary>
        <div class="details-body table-wrap">
          <table>
            <thead><tr><th>${esc(t("common.file"))}</th><th>${esc(t("common.duration"))}</th><th>${esc(t("common.size"))}</th><th>${esc(t("common.id"))}</th></tr></thead>
            <tbody>
              ${images.map((image) => `<tr>
                <td class="wrap-any">${esc(image.filename || "")}</td>
                <td>${esc(formatTime(Number(image.at_ms) || 0))}</td>
                <td>${esc(formatBytes(image.bytes))}</td>
                <td class="mono small" title="${esc(image.sha256 || "")}">${esc(shortIdentifier(image.sha256 || "—"))}</td>
              </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </details>`;
  }

  function audioClipsMarkup(clips) {
    if (!clips.length) return "";
    return `
      <details>
        <summary>${esc(t("quality.audioClips"))} (${clips.length})</summary>
        <div class="details-body table-wrap">
          <table>
            <thead><tr><th>${esc(t("quality.segment"))}</th><th>${esc(t("common.type"))}</th><th>${esc(t("common.duration"))}</th><th>${esc(t("common.size"))}</th><th>${esc(t("common.id"))}</th></tr></thead>
            <tbody>
              ${clips.map((clip) => `<tr>
                <td>${esc(String(Number(clip.idx) + 1))}</td>
                <td>${esc(clip.role || "")}</td>
                <td>${esc(formatTime(Number(clip.clip_ms) || 0))}</td>
                <td>${esc(formatBytes(clip.bytes))}</td>
                <td class="mono small" title="${esc(clip.sha256 || "")}">${esc(shortIdentifier(clip.sha256 || "—"))}</td>
              </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </details>`;
  }

  function reportMarkup(report) {
    const rules = report.rules || {};
    const counts = rules.counts || report.summary || {};
    const asr = rules.asr || {};
    const checks = Array.isArray(asr.checks) ? asr.checks : (Array.isArray(report.asr_checks) ? report.asr_checks : []);
    const issues = Array.isArray(rules.issues) ? rules.issues : (Array.isArray(report.issues) ? report.issues : []);
    const ai = report.ai || null;
    const evidence = normalizeReportEvidence(report.evidence);
    const cleared = Boolean(evidence.cleared || report.evidence_cleared);
    const reportArtifacts = Array.isArray(report.artifacts) ? report.artifacts : [];
    const evidenceFiles = !cleared && (evidence.images.length > 0 || evidence.audioClips.length > 0);
    const finalVerdict = report.final_verdict || report.overall_verdict || "warn";
    const rulesVerdict = rules.verdict || report.overall_verdict || "warn";
    const aiProvider = ai?.provider || evidence.value?.provider?.name || "";
    const aiError = ai?.error_code
      ? localizeError({ code: ai.error_code, message: ai.error || "" })
      : (ai?.error || "");
    const clearedAt = evidence.value?.cleared_at;

    const artifactsMarkup = reportArtifacts.length
      ? `<div class="row wrap">
          <span class="field-label">${esc(t("quality.reportArtifacts"))}</span>
          ${reportArtifacts.map((artifact) => {
            const key = artifact.kind === "quality_report_json"
              ? "quality.downloadJson"
              : artifact.kind === "quality_report_md"
                ? "quality.downloadMarkdown"
                : null;
            const label = key ? t(key) : artifactKindLabel(artifact.kind);
            return `<a class="btn btn-secondary btn-sm" href="${esc(api.artifactDownloadUrl(projectId, artifact.id))}" download>${esc(label)}</a>`;
          }).join("")}
        </div>`
      : "";

    return `
      <details class="report" data-report-id="${esc(report.id)}"${openReports.has(report.id) ? " open" : ""}>
        <summary>
          <span class="row wrap">
            <strong>${esc(t("quality.report"))} v${esc(String(report.version_no ?? report.version ?? ""))}</strong>
            ${badgeHtml(reportStatusLabel(report.status), statusTone(report.status))}
            ${verdictSpan(finalVerdict)}
            ${badgeHtml(aiStatusLabel(report.ai_status), statusTone(report.ai_status))}
            <span class="muted small">${esc(formatDate(report.created_at, getLanguage()))}</span>
          </span>
        </summary>
        <div class="details-body stack">
          <div class="meta-row">
            <span>${esc(t("quality.version"))}: v${esc(String(report.version_no ?? report.version ?? ""))}</span>
            <span>${esc(t("quality.createdAt"))}: ${esc(formatDate(report.created_at, getLanguage()))}</span>
            <span>${esc(t("quality.provider"))}: ${esc(aiProvider || t("quality.noProvider"))}</span>
            <span>${esc(t("quality.snapshot"))}: ${esc(shortIdentifier(report.snapshot_id))}</span>
          </div>

          <section class="stack">
            <h3 class="card-title">${esc(t("quality.rulesHeader"))}</h3>
            <div class="row wrap">
              <span class="muted small">${esc(t("quality.localVerdict"))}:</span>
              ${verdictSpan(rulesVerdict)}
              <span class="muted small">${esc(t("quality.counts", {
                fail: counts.fail ?? 0,
                warn: counts.warn ?? counts.warning ?? 0,
                total: counts.total ?? issues.length,
              }))}</span>
              ${rules.segments_checked !== undefined ? `<span class="muted small">${esc(t("quality.segments"))}: ${esc(String(rules.segments_checked))}</span>` : ""}
            </div>
            ${issues.length
              ? `<ul class="plain-list">${issues.map((issue) => qualityIssueHtml({ source: "rule", ...issue })).join("")}</ul>`
              : `<div class="muted small">${esc(t("quality.noIssues"))}</div>`}
          </section>

          <section class="stack">
            <h3 class="card-title">${esc(t("quality.asr"))}</h3>
            <div class="row wrap">
              <span class="muted small">${esc(t("quality.asrStatus"))}:</span>
              ${badgeHtml(asrStatusLabel(asr.status), statusTone(asr.status))}
              ${asr.checked !== undefined ? `<span class="muted small">${esc(t("quality.checked"))}: ${esc(String(asr.checked))}</span>` : ""}
              ${asr.passed !== undefined ? `<span class="muted small">${esc(t("quality.passed"))}: ${esc(String(asr.passed))}</span>` : ""}
              ${asr.failed !== undefined ? `<span class="muted small">${esc(t("quality.failed"))}: ${esc(String(asr.failed))}</span>` : ""}
            </div>
            ${checks.length
              ? `<div class="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>${esc(t("quality.segment"))}</th>
                        <th>${esc(t("quality.asrExpected"))}</th>
                        <th>${esc(t("quality.asrHeard"))}</th>
                        <th>${esc(t("quality.asrSimilarity"))}</th>
                        <th>${esc(t("quality.thresholdLabel"))}</th>
                        <th>${esc(t("common.status"))}</th>
                      </tr>
                    </thead>
                    <tbody>
                      ${checks.map((check) => `<tr>
                        <td>${esc(String(Number(check.idx) + 1))}</td>
                        <td class="wrap-any">${esc(check.expected || "")}</td>
                        <td class="wrap-any">${esc(check.heard || "")}</td>
                        <td>${esc(formatPercent(check.similarity ?? 0))}</td>
                        <td>${esc(formatPercent(check.threshold ?? 0))}</td>
                        <td>${badgeHtml(check.passed ? t("quality.passed") : t("quality.failed"), check.passed ? "ok" : "danger")}</td>
                      </tr>`).join("")}
                    </tbody>
                  </table>
                </div>`
              : `<div class="muted small">${esc(t("quality.noChecks"))}</div>`}
          </section>

          <section class="stack">
            <h3 class="card-title">${esc(t("quality.aiReviewHeader"))}</h3>
            <div class="row wrap">
              <span class="muted small">${esc(t("quality.aiStatus"))}:</span>
              ${badgeHtml(aiStatusLabel(report.ai_status), statusTone(report.ai_status))}
              ${ai?.verdict ? `<span class="muted small">${esc(t("quality.verdict"))}:</span>${verdictSpan(ai.verdict)}` : ""}
              ${ai?.qa_focus ? `<span class="muted small">${esc(t("quality.qaFocus"))}: ${esc(ai.qa_focus)}</span>` : ""}
            </div>
            ${report.ai_status === "succeeded" && ai
              ? `<div class="stack">
                  ${ai.summary ? `<p class="wrap-any">${esc(ai.summary)}</p>` : ""}
                  ${Array.isArray(ai.issues) && ai.issues.length
                    ? `<div><div class="field-label">${esc(t("quality.aiIssues"))}</div><ul class="plain-list">${ai.issues.map((issue) => qualityIssueHtml({ source: "ai", ...issue, severity: issue.severity || "info" })).join("")}</ul></div>`
                    : `<div class="muted small">${esc(t("quality.noAiIssues"))}</div>`}
                </div>`
              : `<div class="stack">
                  <div class="muted small">${esc(t("quality.noAi"))}</div>
                  ${aiError ? alertHtml(aiError, "danger") : ""}
                </div>`}
          </section>

          <section class="stack">
            <h3 class="card-title">${esc(t("quality.evidenceHeader"))}</h3>
            <div class="row wrap">
              <span class="muted small">${esc(evidenceCountsText(report))}</span>
              ${cleared ? badgeHtml(t("quality.cleared"), "warn") : ""}
              ${cleared && clearedAt ? `<span class="muted small">${esc(t("quality.clearedAt"))}: ${esc(formatDate(clearedAt, getLanguage()))}</span>` : ""}
            </div>
            <div class="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>${esc(t("quality.modality"))}</th>
                    <th>${esc(t("quality.requested"))}</th>
                    <th>${esc(t("quality.capabilities"))}</th>
                    <th>${esc(t("quality.actualSent"))}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td>${esc(t("quality.images"))}</td>
                    <td>${boolLabel(evidence.requested.vision)}</td>
                    <td>${boolLabel(evidence.capabilities.vision)}</td>
                    <td>${badgeHtml(evidence.modalities.vision ? t("quality.sent") : t("quality.notSent"), evidence.modalities.vision ? "ok" : "neutral")}</td>
                  </tr>
                  <tr>
                    <td>${esc(t("quality.audioClips"))}</td>
                    <td>${boolLabel(evidence.requested.audio)}</td>
                    <td>${boolLabel(evidence.capabilities.audio)}</td>
                    <td>${badgeHtml(evidence.modalities.audio ? t("quality.sent") : t("quality.notSent"), evidence.modalities.audio ? "ok" : "neutral")}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            ${imagesMarkup(evidence.images)}
            ${audioClipsMarkup(evidence.audioClips)}
            <div>
              <div class="field-label">${esc(t("quality.degradations"))}</div>
              ${evidence.degradations.length
                ? `<ul class="plain-list">${evidence.degradations.map((item) => degradationHtml(item)).join("")}</ul>`
                : `<div class="muted small">${esc(t("quality.degradation.none"))}</div>`}
            </div>
            ${alertHtml(t("quality.privacyHint"), "info")}
            ${evidenceFiles ? `<div class="row wrap"><button type="button" class="btn btn-danger btn-sm" data-action="clear-evidence" data-id="${esc(report.id)}">${esc(t("quality.clearEvidence"))}</button></div>` : ""}
          </section>

          ${artifactsMarkup}
        </div>
      </details>`;
  }

  function reportsMarkup() {
    return reports.length ? reports.map(reportMarkup).join("") : emptyHtml(t("quality.noReports"));
  }

  host.innerHTML = `
    <div class="stack">
      ${loadError ? alertHtml(localizeError(loadError), "danger") : ""}
      <div class="card stack">
        <div>
          <h2 class="card-title">${esc(t("quality.title"))}</h2>
          <p class="card-sub">${esc(t("quality.desc"))}</p>
        </div>
        <div id="quality-binding">${bindingCardMarkup()}</div>
        ${snapshots.length ? "" : `<div class="alert alert-warn"><div class="stack">
          <span>${esc(t("quality.needSnapshot"))}</span>
          <div><a class="btn btn-secondary btn-sm" href="${esc(projectHash(projectId, "dub"))}">${esc(t("project.tabs.dub"))}</a></div>
        </div></div>`}
        <form id="quality-form" class="stack" novalidate>
          <div class="form-grid">
            <div class="field">
              <label for="quality-snapshot">${esc(t("quality.snapshot"))}</label>
              ${snapshotField}
            </div>
          </div>
          <div class="field">
            <label for="quality-focus">${esc(t("quality.qaFocus"))}</label>
            <textarea id="quality-focus" rows="2" placeholder="${esc(t("quality.qaFocusPlaceholder"))}">${esc(settings.qa_focus || "")}</textarea>
          </div>
          <div class="row wrap">
            <label class="checkbox"><input type="checkbox" id="quality-use-vision"${settings.use_vision ? " checked" : ""}><span>${esc(t("quality.useVision"))}</span></label>
            <label class="checkbox"><input type="checkbox" id="quality-use-audio"${settings.use_audio ? " checked" : ""}><span>${esc(t("quality.useAudio"))}</span></label>
          </div>
          <div class="alert alert-info" id="quality-privacy"${settings.use_vision || settings.use_audio ? "" : " hidden"}>${esc(t("quality.privacyHint"))}</div>
          <div class="form-actions">
            <button type="submit" class="btn btn-primary" id="quality-submit"${snapshots.length ? "" : " disabled"}>${esc(t("quality.run"))}</button>
          </div>
          <div id="quality-form-error"></div>
        </form>
      </div>
      <div class="card stack">
        <div class="row row-between wrap">
          <h2 class="card-title">${esc(t("quality.reports"))}</h2>
          <span class="muted small">${esc(String(reports.length))}</span>
        </div>
        <div id="quality-reports" class="stack">${reportsMarkup()}</div>
      </div>
    </div>`;

  const form = host.querySelector("#quality-form");
  const snapshotSelect = host.querySelector("#quality-snapshot");
  const focus = host.querySelector("#quality-focus");
  const useVision = host.querySelector("#quality-use-vision");
  const useAudio = host.querySelector("#quality-use-audio");
  const privacy = host.querySelector("#quality-privacy");
  const submit = host.querySelector("#quality-submit");
  const errorBox = host.querySelector("#quality-form-error");
  const reportsEl = host.querySelector("#quality-reports");
  const bindingArea = host.querySelector("#quality-binding");

  function renderBindingCard() {
    if (bindingArea) bindingArea.innerHTML = bindingCardMarkup();
  }

  async function onBindingChange(event) {
    const select = event.target?.closest?.('select[data-binding-role="quality"]');
    if (!select || bindingBusy) return;
    bindingBusy = true;
    select.disabled = true;
    try {
      const updated = await applyBindingSelection(api, "quality", select.value, currentBinding());
      if (updated) {
        bindings = updated;
        ctx.toast(t("providers.bindingSaved"));
      }
    } catch (error) {
      ctx.toast(localizeError(error), "error");
    } finally {
      bindingBusy = false;
      renderBindingCard();
    }
  }

  function syncPrivacy() {
    privacy.hidden = !(useVision?.checked || useAudio?.checked);
  }

  function captureOpenReports() {
    openReports.clear();
    for (const details of reportsEl.querySelectorAll("details.report")) {
      if (details.open) openReports.add(details.dataset.reportId);
    }
  }

  function rerenderReports() {
    reportsEl.innerHTML = reportsMarkup();
  }

  async function onSubmit(event) {
    event.preventDefault();
    errorBox.innerHTML = "";
    if (!snapshots.length) {
      errorBox.innerHTML = alertHtml(t("quality.needSnapshot"), "warn");
      return;
    }
    const previousText = submit.textContent;
    submit.disabled = true;
    submit.textContent = t("quality.queuing");
    try {
      const payload = {
        snapshot_id: snapshotSelect?.value || undefined,
        qa_focus: (focus?.value || "").trim(),
        ui_language: getLanguage(),
        use_vision: Boolean(useVision?.checked),
        use_audio: Boolean(useAudio?.checked),
      };
      const response = await api.createQualityReport(projectId, payload);
      const task = response?.task;
      ctx.toast(t("quality.runQueued"), "info");
      helpers.refreshTasks();
      helpers.trackTask(task, {
        successMessage: t("quality.finished"),
        onSuccess: () => ctx.rerender(),
      });
      submit.textContent = previousText;
    } catch (error) {
      errorBox.innerHTML = alertHtml(localizeError(error), "danger");
      submit.disabled = false;
      submit.textContent = previousText;
    }
  }

  async function onClick(event) {
    const button = event.target.closest('[data-action="clear-evidence"]');
    if (!button) return;
    const reportId = button.dataset.id;
    if (!reportId) return;
    if (!window.confirm(t("quality.clearConfirm"))) return;
    captureOpenReports();
    button.disabled = true;
    button.textContent = t("quality.clearing");
    try {
      const response = await api.clearQualityEvidence(projectId, reportId);
      const updated = response?.report;
      const index = reports.findIndex((report) => report.id === reportId);
      if (index >= 0 && updated) reports[index] = updated;
      rerenderReports();
      ctx.toast(t("quality.clearedNotice"), "success");
    } catch (error) {
      ctx.toast(localizeError(error), "error");
      button.disabled = false;
      button.textContent = t("quality.clearEvidence");
    }
  }

  form?.addEventListener("submit", onSubmit);
  host.addEventListener("change", syncPrivacy);
  host.addEventListener("change", onBindingChange);
  host.addEventListener("click", onClick);

  return () => {
    form?.removeEventListener("submit", onSubmit);
    host.removeEventListener("change", syncPrivacy);
    host.removeEventListener("change", onBindingChange);
    host.removeEventListener("click", onClick);
  };
}
