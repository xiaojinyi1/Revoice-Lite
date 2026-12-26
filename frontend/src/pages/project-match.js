import { api } from "../api.js";
import { projectHash } from "../core.js";
import { getLanguage, hasTranslation, localizeError, t } from "../i18n.js";
import {
  alertHtml,
  artifactKindLabel,
  badgeHtml,
  emptyHtml,
  languageLabel,
  shortIdentifier,
  statusTone,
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
  if (!verdict) return badgeHtml(t("match.notScored"), "neutral");
  return badgeHtml(t(`match.verdict.${verdict}`), verdictTone(verdict));
}

function verdictTone(verdict) {
  if (verdict === "match") return "ok";
  if (verdict === "partial") return "warn";
  if (verdict === "mismatch") return "danger";
  return "neutral";
}

function statusLabel(status) {
  return t(`match.status.${status}`);
}

function aiStatusLabel(status) {
  return t(`match.aiStatus.${status}`);
}

function checkText(item) {
  const key = `match.check.${item.code}`;
  return hasTranslation(getLanguage(), key)
    ? t(key, item.params || undefined)
    : item.message || item.code || "";
}

function degradationText(item) {
  const key = `match.degrade.${item.code}`;
  return hasTranslation(getLanguage(), key)
    ? t(key, { modality: item.modality || "" })
    : item.message || item.code || "";
}

function severityBadge(severity) {
  const tone = severity === "fail" ? "danger" : severity === "warn" ? "warn" : "info";
  return badgeHtml(t(`match.severity.${severity || "info"}`), tone);
}

export async function renderMatchTab(host, helpers) {
  const { projectId, project, ctx } = helpers;
  host.innerHTML = `<div class="row"><span class="spinner" aria-hidden="true"></span><span class="muted">${esc(t("common.loading"))}</span></div>`;

  const results = await Promise.allSettled([
    api.listMedia(projectId),
    api.listMatchReports(projectId),
    api.getBindings(),
    api.listVoices(),
    api.listProviders(false),
  ]);
  const [mediaRes, reportsRes, bindingsRes, voicesRes, providersRes] = results;
  const media = mediaRes.status === "fulfilled" && Array.isArray(mediaRes.value) ? mediaRes.value : [];
  let reports = reportsRes.status === "fulfilled" && Array.isArray(reportsRes.value) ? reportsRes.value : [];
  let bindings = bindingsRes.status === "fulfilled" ? bindingsRes.value : null;
  const bindingsError = bindingsRes.status === "rejected" ? bindingsRes.reason : null;
  const voices = voicesRes.status === "fulfilled" && Array.isArray(voicesRes.value)
    ? voicesRes.value.filter((voice) => !voice.deleted)
    : [];
  const providers =
    providersRes.status === "fulfilled" && Array.isArray(providersRes.value) ? providersRes.value : [];
  const providersError = providersRes.status === "rejected" ? providersRes.reason : null;
  let bindingBusy = false;
  const currentBinding = () => bindings?.match || null;
  let loadError = null;
  for (const result of [mediaRes, reportsRes]) {
    if (result.status === "rejected") {
      loadError = result.reason;
      break;
    }
  }

  const videos = media.filter((item) => item.has_video);
  const mediaById = new Map(media.map((item) => [item.id, item]));
  const settings = ctx.state.settings || {};
  const openReports = new Set(reports[0]?.id ? [reports[0].id] : []);
  const languageDefault = project?.source_language || "zh-CN";
  const languageCodes = (() => {
    const rows = ctx.state.meta?.languages;
    const codes = Array.isArray(rows)
      ? rows.map((item) => (typeof item === "string" ? item : item.code)).filter(Boolean)
      : [];
    return codes.length ? codes : ["zh-CN", "en", "ja"];
  })();
  const languageOptions = languageCodes
    .map((code) => `<option value="${esc(code)}"${code === languageDefault ? " selected" : ""}>${esc(languageLabel(code))}</option>`)
    .join("");

  function bindingCardMarkup() {
    if (bindingsError) return alertHtml(localizeError(bindingsError), "danger");
    const binding = currentBinding();
    const bindingValid = isBindingValid(binding);
    const selectorState = bindingSelectorState("match", providers, binding);
    const provider = bindingValid ? binding?.provider : null;
    const disabled = Boolean(providersError) || selectorState.disabled || bindingBusy;
    const capabilities = provider?.capabilities || {};
    const details = provider
      ? `<div class="stack">
          <div class="row row-between wrap">
            <div>
              <div class="field-label">${esc(t("match.provider"))}</div>
              <strong>${esc(provider.name || provider.id)}</strong>
            </div>
            <div class="row wrap">
              ${provider.model ? badgeHtml(provider.model, "neutral") : ""}
              ${badgeHtml(t("providers.vision"), capabilities.vision ? "ok" : "neutral")}
              ${badgeHtml(t("providers.audio"), capabilities.audio ? "ok" : "neutral")}
            </div>
          </div>
          <p class="small muted">${esc(t("match.capabilityHint"))}</p>
        </div>`
      : "";
    const unbound = selectorState.unbound
      ? `<div class="alert alert-info">${esc(t("match.noProvider"))}</div>`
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
        <label for="match-binding-select">${esc(t("providers.currentProvider"))}</label>
        <select id="match-binding-select" data-binding-role="match"${disabled ? " disabled" : ""}>
          ${bindingOptionsHtml(selectorState, {
            noAi: t("providers.noAiOption"),
            invalid: t("providers.invalid"),
          })}
        </select>
      </div>
      <p class="field-hint">${esc(t("providers.globalBindingHint"))}</p>
      ${providersError ? alertHtml(localizeError(providersError), "danger") : ""}
      ${selectorState.invalid ? alertHtml(t("match.invalidBinding"), "danger") : ""}
      ${details}
      ${unbound}
      ${addProvider}
    </div>`;
  }

  function imagesMarkup(images) {
    if (!images.length) return "";
    return `
      <details>
        <summary>${esc(t("match.images"))} (${images.length})</summary>
        <div class="details-body table-wrap">
          <table>
            <thead><tr><th>${esc(t("common.file"))}</th><th>${esc(t("match.time"))}</th><th>${esc(t("common.size"))}</th><th>${esc(t("common.id"))}</th></tr></thead>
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

  function clipsMarkup(clips) {
    if (!clips.length) return "";
    return `
      <details>
        <summary>${esc(t("match.audioClips"))} (${clips.length})</summary>
        <div class="details-body table-wrap">
          <table>
            <thead><tr><th>${esc(t("match.segment"))}</th><th>${esc(t("common.type"))}</th><th>${esc(t("common.duration"))}</th><th>${esc(t("common.size"))}</th><th>${esc(t("common.id"))}</th></tr></thead>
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

  function speechMarkup(speech, report, cleared) {
    if (!speech.length) return "";
    return `
      <details>
        <summary>${esc(t("match.speech"))} (${speech.length})</summary>
        <div class="details-body table-wrap">
          <table>
            <thead><tr><th>${esc(t("match.segment"))}</th><th>${esc(t("match.time"))}</th><th>${esc(t("common.duration"))}</th><th>${esc(t("match.speech"))}</th></tr></thead>
            <tbody>
              ${speech.map((item) => `<tr>
                <td>${esc(String(Number(item.idx) + 1))}</td>
                <td>${esc(formatTime(Number(item.start_ms) || 0))}</td>
                <td>${esc(formatTime(Number(item.duration_ms) || 0))}</td>
                <td>
                  ${cleared
                    ? `<span class="muted small">${esc(t("match.audioUnavailable"))}</span>`
                    : `<audio controls preload="none" src="${esc(api.matchSegmentAudioUrl(projectId, report.id, item.idx))}"></audio>`}
                </td>
              </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </details>`;
  }

  function reportMarkup(report) {
    const ai = report.ai || {};
    const evidence = report.evidence || {};
    const evidenceModalities = evidence.modalities || {};
    const images = Array.isArray(evidence.images) ? evidence.images : [];
    const clips = Array.isArray(evidence.audio_clips) ? evidence.audio_clips : [];
    const speech = Array.isArray(evidence.speech) ? evidence.speech : [];
    const reportArtifacts = Array.isArray(report.artifacts) ? report.artifacts : [];
    const cleared = Boolean(evidence.cleared || report.evidence_cleared);
    const degradations = Array.isArray(report.degradations)
      ? report.degradations
      : (Array.isArray(evidence.degradations) ? evidence.degradations : []);
    const checks = Array.isArray(report.local_checks) ? report.local_checks : [];
    const segments = Array.isArray(report.segments) ? report.segments : [];
    const mismatches = Array.isArray(report.mismatches) ? report.mismatches : [];
    const dimensions = report.dimensions && typeof report.dimensions === "object" ? report.dimensions : {};
    const dimensionKeys = Object.keys(dimensions);
    const mediaItem = mediaById.get(report.media_id);
    const mediaLabel = mediaItem?.original_name
      || t("match.mediaMissing", { id: shortIdentifier(report.media_id) });
    const providerName = ai.provider?.name || evidence.provider?.name || t("common.none");
    const aiError = ai?.error_code
      ? localizeError({ code: ai.error_code, message: ai.error || "" })
      : (ai?.error || "");
    const clearedAt = evidence.cleared_at;
    const weights = report.weights && typeof report.weights === "object" ? report.weights : {};
    const thresholds = report.thresholds || {};
    const evidenceFiles = !cleared && (images.length > 0 || clips.length > 0 || speech.length > 0);

    const artifactsMarkup = reportArtifacts.length
      ? `<div class="row wrap">
          <span class="field-label">${esc(t("match.artifacts"))}</span>
          ${reportArtifacts.map((artifact) => {
            const key = artifact.kind === "match_report_json"
              ? "match.downloadJson"
              : artifact.kind === "match_report_md"
                ? "match.downloadMarkdown"
                : null;
            const label = key ? t(key) : artifactKindLabel(artifact.kind);
            return `<a class="btn btn-secondary btn-sm" href="${esc(api.artifactDownloadUrl(projectId, artifact.id))}" download>${esc(label)}</a>`;
          }).join("")}
        </div>`
      : "";

    const dimensionsMarkup = dimensionKeys.length
      ? `<div class="table-wrap">
          <table>
            <thead><tr>
              <th>${esc(t("match.dimension"))}</th>
              <th>${esc(t("match.dimensionScore"))}</th>
              <th>${esc(t("match.dimensionConfidence"))}</th>
              <th>${esc(t("match.reason"))}</th>
            </tr></thead>
            <tbody>
              ${dimensionKeys.map((key) => {
                const item = dimensions[key] || {};
                return `<tr>
                  <td>${esc(t(`match.dimension.${key}`))}</td>
                  <td>${esc(formatPercent(item.score ?? 0))}</td>
                  <td>${esc(formatPercent(item.confidence ?? 0))}</td>
                  <td class="wrap-any">${esc(item.reason || "")}</td>
                </tr>`;
              }).join("")}
            </tbody>
          </table>
        </div>`
      : `<div class="muted small">${esc(t("match.noDimensions"))}</div>`;

    const mismatchMarkup = mismatches.length
      ? `<div class="table-wrap">
          <table>
            <thead><tr>
              <th>${esc(t("match.segment"))}</th>
              <th>${esc(t("match.time"))}</th>
              <th>${esc(t("match.verdict"))}</th>
              <th>${esc(t("match.category"))}</th>
              <th>${esc(t("match.severity"))}</th>
              <th>${esc(t("match.matchScore"))}</th>
              <th>${esc(t("match.reason"))}</th>
              <th>${esc(t("match.visualSummary"))}</th>
            </tr></thead>
            <tbody>
              ${mismatches.map((item) => `<tr>
                <td>${esc(String(Number(item.idx) + 1))}</td>
                <td>${esc(formatTime(Number(item.start_ms) || 0))} – ${esc(formatTime(Number(item.end_ms) || 0))}</td>
                <td>${verdictSpan(item.verdict)}</td>
                <td>${esc(item.category ? t(`match.category.${item.category}`) : "")}</td>
                <td>${severityBadge(item.severity)}</td>
                <td>${item.match_score === null || item.match_score === undefined ? "—" : esc(formatPercent(item.match_score))}</td>
                <td class="wrap-any">${esc(item.reason || "")}</td>
                <td class="wrap-any">${esc(item.visual_summary || "—")}</td>
              </tr>`).join("")}
            </tbody>
          </table>
        </div>`
      : `<div class="muted small">${esc(t("match.noMismatches"))}</div>`;

    const segmentsMarkup = segments.length
      ? `<div class="table-wrap">
          <table>
            <thead><tr>
              <th>${esc(t("match.segment"))}</th>
              <th>${esc(t("match.time"))}</th>
              <th>${esc(t("match.text"))}</th>
              <th>${esc(t("match.verdict"))}</th>
              <th>${esc(t("match.matchScore"))}</th>
              <th>${esc(t("match.confidence"))}</th>
              <th>${esc(t("match.category"))}</th>
              <th>${esc(t("match.reason"))}</th>
            </tr></thead>
            <tbody>
              ${segments.map((segment) => `<tr>
                <td>${esc(String(Number(segment.idx) + 1))}</td>
                <td>${esc(formatTime(Number(segment.start_ms) || 0))} – ${esc(formatTime(Number(segment.end_ms) || 0))}</td>
                <td class="wrap-any">${esc(segment.text || "")}</td>
                <td>${verdictSpan(segment.verdict)}</td>
                <td>${segment.match_score === null || segment.match_score === undefined ? "—" : esc(formatPercent(segment.match_score))}</td>
                <td>${esc(formatPercent(segment.confidence ?? 0))}</td>
                <td>${esc(segment.category ? t(`match.category.${segment.category}`) : "")}</td>
                <td class="wrap-any">${esc(segment.reason || "")}${segment.visual_summary ? `<div class="small muted">${esc(t("match.visualSummary"))}: ${esc(segment.visual_summary)}</div>` : ""}</td>
              </tr>`).join("")}
            </tbody>
          </table>
        </div>`
      : `<div class="muted small">${esc(t("match.noSegments"))}</div>`;

    const checksMarkup = checks.length
      ? `<ul class="plain-list">${checks.map((item) => `<li>
          <div class="row wrap">${severityBadge(item.severity)}<span class="wrap-any">${esc(checkText(item))}</span></div>
        </li>`).join("")}</ul>`
      : `<div class="muted small">${esc(t("match.noChecks"))}</div>`;

    const degradationsMarkup = degradations.length
      ? `<ul class="plain-list">${degradations.map((item) => `<li>
          <div class="row wrap">${severityBadge(item.severity === "error" ? "fail" : (item.severity || "warn"))}<span class="wrap-any">${esc(degradationText(item))}</span></div>
        </li>`).join("")}</ul>`
      : `<div class="muted small">${esc(t("match.degrade.none"))}</div>`;

    return `
      <details class="report" data-report-id="${esc(report.id)}"${openReports.has(report.id) ? " open" : ""}>
        <summary>
          <span class="row wrap">
            <strong>${esc(t("match.report"))} ${esc(shortIdentifier(report.id))}</strong>
            ${badgeHtml(statusLabel(report.status), statusTone(report.status))}
            ${verdictSpan(report.verdict)}
            ${badgeHtml(aiStatusLabel(report.ai_status), statusTone(report.ai_status))}
            <span class="muted small">${esc(formatDate(report.created_at, getLanguage()))}</span>
          </span>
        </summary>
        <div class="details-body stack">
          <div class="meta-row">
            <span>${esc(t("match.source"))}: ${esc(t(`match.sourceValue.${report.source}`))}</span>
            <span>${esc(t("match.timeline"))}: ${esc(t(`match.timeline.${report.timeline_mode}`))}</span>
            <span>${esc(t("match.media"))}: ${esc(mediaLabel)}</span>
            <span>${esc(t("match.language"))}: ${esc(languageLabel(report.language))}</span>
            <span>${esc(t("match.provider"))}: ${esc(providerName)}</span>
            <span>${esc(t("match.createdAt"))}: ${esc(formatDate(report.created_at, getLanguage()))}</span>
          </div>

          <section class="stack">
            <div class="grid grid-2">
              <div class="report stack">
                <div class="field-label">${esc(t("match.matchScore"))}</div>
                <strong>${report.match_score === null || report.match_score === undefined ? esc(t("match.notScored")) : esc(formatPercent(report.match_score))}</strong>
              </div>
              <div class="report stack">
                <div class="field-label">${esc(t("match.confidence"))}</div>
                <strong>${esc(formatPercent(report.confidence ?? 0))}</strong>
              </div>
            </div>
            <div class="row wrap">
              <span class="muted small">${esc(t("match.thresholds"))}: ${esc(t("match.thresholdsValue", {
                match: formatPercent(thresholds.match ?? 0),
                mismatch: formatPercent(thresholds.mismatch ?? 0),
              }))}</span>
              <span class="muted small">${esc(t("match.weights"))}: ${dimensionKeysOf(weights).map((key) => `${esc(t(`match.dimension.${key}`))} ${esc(formatPercent(weights[key]))}`).join(" · ")}</span>
            </div>
            ${report.summary ? `<p class="wrap-any">${esc(report.summary)}</p>` : ""}
            ${aiError ? alertHtml(aiError, "danger") : ""}
          </section>

          <section class="stack">
            <h3 class="card-title">${esc(t("match.dimensions"))}</h3>
            ${dimensionsMarkup}
          </section>

          <section class="stack">
            <h3 class="card-title">${esc(t("match.mismatches"))} (${mismatches.length})</h3>
            ${mismatchMarkup}
          </section>

          <section class="stack">
            <h3 class="card-title">${esc(t("match.segments"))} (${segments.length})</h3>
            ${segmentsMarkup}
          </section>

          <section class="stack">
            <h3 class="card-title">${esc(t("match.localChecks"))} (${checks.length})</h3>
            ${checksMarkup}
          </section>

          <section class="stack">
            <h3 class="card-title">${esc(t("match.degradations"))}</h3>
            ${degradationsMarkup}
          </section>

          <section class="stack">
            <h3 class="card-title">${esc(t("match.evidence"))}</h3>
            <div class="row wrap">
              <span class="muted small">${esc(t("match.evidenceCounts", {
                images: images.length,
                clips: clips.length,
                speech: speech.length,
              }))}</span>
              ${cleared ? badgeHtml(t("match.cleared"), "warn") : ""}
              ${cleared && clearedAt ? `<span class="muted small">${esc(t("quality.clearedAt"))}: ${esc(formatDate(clearedAt, getLanguage()))}</span>` : ""}
            </div>
            <div class="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>${esc(t("match.evidence"))}</th>
                    <th>${esc(t("match.requested"))}</th>
                    <th>${esc(t("match.capabilities"))}</th>
                    <th>${esc(t("match.actualSent"))}</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td>${esc(t("match.images"))}</td>
                    <td>${boolLabel(evidenceModalities.requested?.vision)}</td>
                    <td>${boolLabel(evidenceModalities.capabilities?.vision)}</td>
                    <td>${badgeHtml(evidenceModalities.vision || evidenceModalities.images_sent ? t("match.sent") : t("match.notSent"), evidenceModalities.vision || evidenceModalities.images_sent ? "ok" : "neutral")}</td>
                  </tr>
                  <tr>
                    <td>${esc(t("match.audioClips"))}</td>
                    <td>${boolLabel(evidenceModalities.requested?.audio)}</td>
                    <td>${boolLabel(evidenceModalities.capabilities?.audio)}</td>
                    <td>${badgeHtml(evidenceModalities.audio || evidenceModalities.audio_sent ? t("match.sent") : t("match.notSent"), evidenceModalities.audio || evidenceModalities.audio_sent ? "ok" : "neutral")}</td>
                  </tr>
                </tbody>
              </table>
            </div>
            ${imagesMarkup(images)}
            ${clipsMarkup(clips)}
            ${speechMarkup(speech, report, cleared)}
            ${alertHtml(t("match.privacyHint"), "info")}
            ${evidenceFiles ? `<div class="row wrap"><button type="button" class="btn btn-danger btn-sm" data-action="clear-evidence" data-id="${esc(report.id)}">${esc(t("match.clearEvidence"))}</button></div>` : ""}
          </section>

          ${artifactsMarkup}
        </div>
      </details>`;
  }

  function reportsMarkup() {
    return reports.length ? reports.map(reportMarkup).join("") : emptyHtml(t("match.noReports"));
  }

  const videoOptions = videos.map((item) => `
    <option value="${esc(item.id)}">${esc(item.original_name || item.id)}${item.duration_ms ? ` · ${formatTime(item.duration_ms)}` : ""}</option>`).join("");
  const voiceOptions = voices.map((voice) => `
    <option value="${esc(voice.id)}">${esc(voice.name || voice.id)}${voice.language ? ` · ${languageLabel(voice.language)}` : ""}</option>`).join("");

  host.innerHTML = `
    <div class="stack">
      ${loadError ? alertHtml(localizeError(loadError), "danger") : ""}
      <div class="card stack">
        <div>
          <h2 class="card-title">${esc(t("match.title"))}</h2>
          <p class="card-sub">${esc(t("match.desc"))}</p>
        </div>
        ${alertHtml(t("match.boundary"), "info")}
        <div id="match-binding">${bindingCardMarkup()}</div>
        ${videos.length ? "" : `<div class="alert alert-warn"><div class="stack">
          <span>${esc(t("match.needVideo"))}</span>
          <div><a class="btn btn-secondary btn-sm" href="${esc(projectHash(projectId, "media"))}">${esc(t("project.tabs.media"))}</a></div>
        </div></div>`}
        <form id="match-form" class="stack" novalidate>
          <div class="form-grid">
            <div class="field">
              <label for="match-media">${esc(t("match.media"))}</label>
              <select id="match-media"${videos.length ? "" : " disabled"}>${videoOptions}</select>
              <span class="field-hint">${esc(t("match.mediaHint"))}</span>
            </div>
            <div class="field">
              <label for="match-source">${esc(t("match.source"))}</label>
              <select id="match-source">
                <option value="transcription">${esc(t("match.source.transcription"))}</option>
                <option value="text">${esc(t("match.source.text"))}</option>
              </select>
            </div>
            <div class="field span-2" id="match-text-field" hidden>
              <label for="match-text">${esc(t("match.text"))}</label>
              <textarea id="match-text" rows="4" placeholder="${esc(t("match.textPlaceholder"))}"></textarea>
              <span class="field-hint">${esc(t("match.textHint"))}</span>
            </div>
            <div class="field">
              <label for="match-voice">${esc(t("match.voice"))}</label>
              <select id="match-voice">
                <option value="">${esc(t("match.voiceNone"))}</option>
                ${voiceOptions}
              </select>
              <span class="field-hint">${esc(t("match.voiceHint"))}</span>
            </div>
            <div class="field">
              <label for="match-language">${esc(t("match.language"))}</label>
              <select id="match-language">${languageOptions}</select>
            </div>
            <div class="field span-2">
              <label class="checkbox">
                <input type="checkbox" id="match-use-reference-text" checked>
                <span>${esc(t("match.useReferenceText"))}</span>
              </label>
            </div>
          </div>
          <div class="field">
            <label for="match-focus">${esc(t("match.qaFocus"))}</label>
            <textarea id="match-focus" rows="2" placeholder="${esc(t("match.qaFocusPlaceholder"))}">${esc(settings.qa_focus || "")}</textarea>
          </div>
          <div class="row wrap">
            <label class="checkbox"><input type="checkbox" id="match-use-vision" checked><span>${esc(t("match.useVision"))}</span></label>
            <label class="checkbox"><input type="checkbox" id="match-use-audio" checked disabled><span>${esc(t("match.useAudio"))}</span></label>
          </div>
          <div class="alert alert-info" id="match-privacy">${esc(t("match.privacyHint"))}</div>
          <div class="form-actions">
            <button type="submit" class="btn btn-primary" id="match-submit"${videos.length ? "" : " disabled"}>${esc(t("match.run"))}</button>
          </div>
          <div id="match-form-error"></div>
        </form>
      </div>
      <div class="card stack">
        <div class="row row-between wrap">
          <h2 class="card-title">${esc(t("match.reports"))}</h2>
          <span class="muted small">${esc(String(reports.length))}</span>
        </div>
        <div id="match-reports" class="stack">${reportsMarkup()}</div>
      </div>
    </div>`;

  const form = host.querySelector("#match-form");
  const sourceSelect = host.querySelector("#match-source");
  const textField = host.querySelector("#match-text-field");
  const textArea = host.querySelector("#match-text");
  const mediaSelect = host.querySelector("#match-media");
  const voiceSelect = host.querySelector("#match-voice");
  const languageSelect = host.querySelector("#match-language");
  const referenceText = host.querySelector("#match-use-reference-text");
  const focus = host.querySelector("#match-focus");
  const useVision = host.querySelector("#match-use-vision");
  const useAudio = host.querySelector("#match-use-audio");
  const privacy = host.querySelector("#match-privacy");
  const submit = host.querySelector("#match-submit");
  const errorBox = host.querySelector("#match-form-error");
  const reportsEl = host.querySelector("#match-reports");
  const bindingArea = host.querySelector("#match-binding");

  function renderBindingCard() {
    if (bindingArea) bindingArea.innerHTML = bindingCardMarkup();
  }

  async function onBindingChange(event) {
    const select = event.target?.closest?.('select[data-binding-role="match"]');
    if (!select || bindingBusy) return;
    bindingBusy = true;
    select.disabled = true;
    try {
      const updated = await applyBindingSelection(api, "match", select.value, currentBinding());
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

  function syncForm() {
    const isText = sourceSelect?.value === "text";
    if (textField) textField.hidden = !isText;
    if (textArea) textArea.required = isText;
    const hasVoice = Boolean(voiceSelect?.value);
    if (useAudio) useAudio.disabled = !hasVoice;
    if (!hasVoice && useAudio) useAudio.checked = false;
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
    const source = sourceSelect?.value || "transcription";
    if (source === "text" && !(textArea?.value || "").trim()) {
      errorBox.innerHTML = alertHtml(localizeError({ code: "MATCH_TEXT_REQUIRED", message: "" }), "danger");
      return;
    }
    const previousText = submit.textContent;
    submit.disabled = true;
    submit.textContent = t("match.queuing");
    try {
      const voiceId = voiceSelect?.value || undefined;
      const payload = {
        media_id: mediaSelect?.value || undefined,
        source,
        text: source === "text" ? textArea?.value || "" : undefined,
        voice_id: voiceId,
        language: languageSelect?.value || undefined,
        use_reference_text: Boolean(referenceText?.checked),
        qa_focus: (focus?.value || "").trim(),
        ui_language: getLanguage(),
        use_vision: Boolean(useVision?.checked),
        use_audio: Boolean(voiceId && useAudio?.checked),
      };
      const response = await api.createMatchReport(projectId, payload);
      const task = response?.task;
      ctx.toast(t("match.runQueued"), "info");
      helpers.refreshTasks();
      helpers.trackTask(task, {
        successMessage: t("match.finished"),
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
    if (!window.confirm(t("match.clearConfirm"))) return;
    captureOpenReports();
    button.disabled = true;
    button.textContent = t("match.clearing");
    try {
      const response = await api.clearMatchEvidence(projectId, reportId);
      const updated = response?.report;
      const index = reports.findIndex((report) => report.id === reportId);
      if (index >= 0 && updated) reports[index] = updated;
      rerenderReports();
      ctx.toast(t("match.clearedNotice"), "success");
    } catch (error) {
      ctx.toast(localizeError(error), "error");
      button.disabled = false;
      button.textContent = t("match.clearEvidence");
    }
  }

  function dimensionKeysOf(weights) {
    return ["semantic", "timing", "visual", "audio"].filter((key) => weights[key] !== undefined);
  }

  syncForm();
  form?.addEventListener("submit", onSubmit);
  host.addEventListener("change", syncForm);
  host.addEventListener("change", onBindingChange);
  host.addEventListener("click", onClick);

  return () => {
    form?.removeEventListener("submit", onSubmit);
    host.removeEventListener("change", syncForm);
    host.removeEventListener("change", onBindingChange);
    host.removeEventListener("click", onClick);
  };
}
