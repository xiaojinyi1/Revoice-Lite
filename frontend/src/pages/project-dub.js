import { api } from "../api.js";
import { projectHash } from "../core.js";
import { getLanguage, localizeError, t } from "../i18n.js";
import { alertHtml, badgeHtml, emptyHtml, languageLabel, shortIdentifier } from "../ui.js";
import { esc, formatDate, formatDuration, formatTime } from "../utils.js";

function fixed(value) {
  const number = Number(value);
  return Number.isFinite(number) ? number.toFixed(2) : "";
}

function snapshotWarnings(snapshot) {
  return (snapshot.segments || [])
    .map((segment, index) => (segment.warning ? { index, message: segment.warning } : null))
    .filter(Boolean);
}

function artifactLink(projectId, artifact, label) {
  if (!artifact) return "";
  const url = api.artifactDownloadUrl(projectId, artifact.id);
  return `<a class="btn btn-secondary btn-sm" href="${esc(url)}" download>${esc(label)}</a>`;
}

export async function renderDubTab(host, helpers) {
  const { projectId, project, ctx } = helpers;
  host.innerHTML = `<div class="row"><span class="spinner" aria-hidden="true"></span><span class="muted">${esc(t("common.loading"))}</span></div>`;

  const results = await Promise.allSettled([
    api.listVoices(true),
    api.listMedia(projectId),
    api.listSnapshots(projectId),
    api.listArtifacts(projectId),
    api.getBindings(),
    api.listTranscriptions(projectId),
    api.getCurrentTranscription(projectId),
  ]);
  const [voicesRes, mediaRes, snapshotsRes, artifactsRes, bindingsRes, versionsRes, currentRes] = results;
  const voicesAll = voicesRes.status === "fulfilled" && Array.isArray(voicesRes.value) ? voicesRes.value : [];
  const media = mediaRes.status === "fulfilled" && Array.isArray(mediaRes.value) ? mediaRes.value : [];
  const snapshots = snapshotsRes.status === "fulfilled" && Array.isArray(snapshotsRes.value) ? snapshotsRes.value : [];
  const artifacts = artifactsRes.status === "fulfilled" && Array.isArray(artifactsRes.value) ? artifactsRes.value : [];
  const bindings = bindingsRes.status === "fulfilled" ? bindingsRes.value : null;
  const versions = versionsRes.status === "fulfilled" && Array.isArray(versionsRes.value) ? versionsRes.value : [];
  let currentVersion = currentRes.status === "fulfilled" ? currentRes.value : null;
  let loadError = null;
  for (const result of [voicesRes, mediaRes, snapshotsRes, artifactsRes]) {
    if (result.status === "rejected") {
      loadError = result.reason;
      break;
    }
  }
  if (currentRes.status === "rejected" && !["TRANSCRIPTION_NOT_FOUND", "NO_MEDIA"].includes(currentRes.reason?.code)) {
    loadError = loadError || currentRes.reason;
  }
  if (versionsRes.status === "rejected" && !loadError) loadError = versionsRes.reason;

  const settings = ctx.state.settings || {};
  const activeVoices = voicesAll.filter((voice) => !voice.deleted && !voice.deleted_at);
  const videos = media.filter((item) => item.has_video && item.has_audio);
  const validVideos = currentVersion ? videos.filter((item) => item.id === currentVersion.media_id) : [];
  const binding = bindings?.translation || null;
  const bindingValid = Boolean(binding && binding.valid && binding.provider && !binding.provider.deleted);
  const segments = Array.isArray(currentVersion?.segments) ? currentVersion.segments : [];
  const missingTranslations = segments.filter((segment) => !String(segment.translated_text || "").trim()).length;

  let selectedVoiceId = activeVoices[0]?.id || "";
  let selectedVideoId = validVideos[0]?.id || "";
  const useVisionDefault = Boolean(settings.use_vision);
  const useAudioDefault = Boolean(settings.use_audio);
  const autoQualityDefault = settings.auto_quality !== false;
  const useTranslationDefault = true;

  const mediaById = new Map(media.map((item) => [item.id, item]));
  const voiceById = new Map(voicesAll.map((item) => [item.id, item]));
  const versionById = new Map(versions.map((item) => [item.id, item]));
  const artifactsBySnapshot = new Map();
  for (const artifact of artifacts) {
    const snapshotId = artifact?.meta?.snapshot_id;
    if (!snapshotId) continue;
    if (!artifactsBySnapshot.has(snapshotId)) artifactsBySnapshot.set(snapshotId, []);
    artifactsBySnapshot.get(snapshotId).push(artifact);
  }

  function snapshotMarkup(snapshot, index) {
    const linked = artifactsBySnapshot.get(snapshot.id) || [];
    const videoArtifact = linked.find((artifact) => artifact.kind === "dubbed_video");
    const subtitlesArtifact = linked.find((artifact) => artifact.kind === "dub_subtitles");
    const trackArtifact = linked.find((artifact) => artifact.kind === "dub_track");
    const snapshotSegments = Array.isArray(snapshot.segments) ? snapshot.segments : [];
    const warnings = snapshotWarnings(snapshot);
    const truncatedCount = snapshotSegments.filter((segment) => segment.truncated).length;
    const mediaItem = mediaById.get(snapshot.media_id);
    const firstSegment = snapshotSegments[0] || {};
    const voice = voiceById.get(firstSegment.voice_id);
    const versionInfo = versionById.get(snapshot.transcription_version_id);
    const extraArtifacts = linked.filter((artifact) => !["dubbed_video", "dub_subtitles", "dub_track"].includes(artifact.kind));

    const segmentMarkup = snapshotSegments.map((segment, segIndex) => `
      <article class="segment">
        <div class="segment-head">
          <strong>${esc(t("transcript.segment", { n: segIndex + 1 }))}</strong>
          <span class="segment-time">${esc(formatTime(segment.start_ms))} – ${esc(formatTime(segment.end_ms))}</span>
          ${segment.truncated ? badgeHtml(t("dubbing.truncated"), "warn") : ""}
          ${badgeHtml(`${t("dubbing.speed")} ×${esc(fixed(segment.speed))}`, "neutral")}
          ${badgeHtml(segment.use_translation ? t("dubbing.useTranslation") : t("dubbing.sourceText"), "neutral")}
          <span class="muted small">${esc(languageLabel(segment.language || voice?.language))}</span>
        </div>
        <div class="grid grid-2">
          <div><div class="field-label">${esc(t("dubbing.sourceText"))}</div><div class="wrap-any small">${esc(segment.text || "—")}</div></div>
          <div><div class="field-label">${esc(t("dubbing.translation"))}</div><div class="wrap-any small">${esc(segment.translated_text || "—")}</div></div>
        </div>
        <div class="small"><div class="field-label">${esc(t("dubbing.ttsText"))}</div><div class="wrap-any">${esc(segment.tts_text || "—")}</div></div>
        <div class="meta-row">
          <span>${esc(t("dubbing.duration"))}: ${esc(formatDuration(segment.source_duration_ms))}</span>
          <span>${esc(t("dubbing.slotMs"))}: ${esc(formatDuration(segment.target_duration_ms))}</span>
          <span>${esc(t("dubbing.targetMs"))}: ${esc(formatDuration(segment.duration_ms))}</span>
        </div>
        ${segment.warning ? `<div class="task-error">${esc(segment.warning)}</div>` : ""}
        ${segment.generation_id ? `<div class="row wrap"><span class="muted small">${esc(t("dubbing.segmentAudio"))}</span>
          <audio class="tts-audio" controls preload="none" src="${esc(api.segmentAudioUrl(projectId, segment.id, { generation_id: segment.generation_id }))}"></audio>
        </div>` : ""}
      </article>`).join("");

    return `
      <details class="report" data-snapshot-id="${esc(snapshot.id)}"${index === 0 ? " open" : ""}>
        <summary>
          <span class="row wrap">
            <strong>${esc(t("dubbing.snapshot"))} ${esc(shortIdentifier(snapshot.id))}</strong>
            <span class="muted small">${esc(formatDate(snapshot.created_at, getLanguage()))}</span>
            ${badgeHtml(`${t("dubbing.segmentsCount")}: ${snapshotSegments.length}`, "neutral")}
            ${truncatedCount ? badgeHtml(`${t("dubbing.truncated")}: ${truncatedCount}`, "warn") : ""}
          </span>
        </summary>
        <div class="details-body stack">
          <div class="meta-row">
            <span>${esc(t("common.media"))}: ${esc(mediaItem?.original_name || shortIdentifier(snapshot.media_id))}</span>
            <span>${esc(t("dubbing.voiceLabel"))}: ${esc(voice?.name || shortIdentifier(firstSegment.voice_id))}</span>
            <span>${esc(t("dubbing.language"))}: ${esc(languageLabel(firstSegment.language || voice?.language))}</span>
            ${versionInfo ? `<span>${esc(t("transcript.version"))}: v${esc(String(versionInfo.version_no))}</span>` : ""}
          </div>
          <div class="row wrap">
            ${artifactLink(projectId, videoArtifact, t("dubbing.video"))}
            ${artifactLink(projectId, subtitlesArtifact, t("dubbing.subtitles"))}
            ${artifactLink(projectId, trackArtifact, t("dubbing.track"))}
            ${extraArtifacts.map((artifact) => artifactLink(projectId, artifact, artifact.export_filename || artifact.kind)).join("")}
          </div>
          ${videoArtifact ? `<video class="media-preview" controls preload="none" src="${esc(api.artifactDownloadUrl(projectId, videoArtifact.id))}"></video>` : ""}
          ${trackArtifact ? `<audio class="tts-audio" controls preload="none" src="${esc(api.artifactDownloadUrl(projectId, trackArtifact.id))}"></audio>` : ""}
          ${warnings.length
            ? `<div class="alert alert-warn"><div class="stack">
                <strong>${esc(t("dubbing.warnings"))} (${warnings.length})</strong>
                <ul class="plain-list">${warnings.map((item) => `<li>${esc(t("transcript.segment", { n: item.index + 1 }))}: ${esc(item.message)}</li>`).join("")}</ul>
              </div></div>`
            : `<div class="muted small">${esc(t("dubbing.noWarnings"))}</div>`}
          <div class="stack">${segmentMarkup || emptyHtml(t("transcript.noSegments"))}</div>
        </div>
      </details>`;
  }

  const voiceWarning = activeVoices.length
    ? ""
    : `<div class="alert alert-warn"><div class="stack">
        <span>${esc(t("dubbing.noVoice"))}</span>
        <div><a class="btn btn-secondary btn-sm" href="#/voices">${esc(t("nav.voices"))}</a></div>
      </div></div>`;

  let videoWarning = "";
  if (!currentVersion) {
    videoWarning = `<div class="alert alert-warn"><div class="stack">
      <span>${esc(t("transcript.empty"))}</span>
      <div><a class="btn btn-secondary btn-sm" href="${esc(projectHash(projectId, "transcript"))}">${esc(t("project.tabs.transcript"))}</a></div>
    </div></div>`;
  } else if (!validVideos.length) {
    videoWarning = `
      <div class="alert alert-warn"><div class="stack">
        <span>${esc(t("dubbing.needVideo"))}</span>
        <div class="row wrap">
          <a class="btn btn-secondary btn-sm" href="${esc(projectHash(projectId, "media"))}">${esc(t("project.tabs.media"))}</a>
          <a class="btn btn-secondary btn-sm" href="${esc(projectHash(projectId, "transcript"))}">${esc(t("project.tabs.transcript"))}</a>
        </div>
      </div></div>`;
  }

  let translationWarning = "";
  if (missingTranslations > 0) {
    const hint = bindingValid ? t("dubbing.needTranslation") : `${t("dubbing.needTranslation")} ${t("dubbing.needTranslationProvider")}`;
    translationWarning = `
      <div class="alert alert-warn" id="dub-translation-warning"${useTranslationDefault ? "" : " hidden"}>
        <div class="stack">
          <span>${esc(hint)}</span>
          <div class="row wrap">
            <a class="btn btn-secondary btn-sm" href="${esc(projectHash(projectId, "translate"))}">${esc(t("project.tabs.translate"))}</a>
          </div>
        </div>
      </div>`;
  }

  const privacyHint = `
    <div class="alert alert-info" id="dub-privacy-hint"${useVisionDefault || useAudioDefault ? "" : " hidden"}>${esc(t("quality.privacyHint"))}</div>`;

  const canRun = Boolean(activeVoices.length && validVideos.length);
  const voiceField = activeVoices.length
    ? `<select id="dub-voice">${activeVoices.map((voice) => `<option value="${esc(voice.id)}"${voice.id === selectedVoiceId ? " selected" : ""}>${esc(voice.name)} (${esc(languageLabel(voice.language))})</option>`).join("")}</select>`
    : `<select id="dub-voice" disabled><option value="">${esc(t("dubbing.voicePlaceholder"))}</option></select>`;
  const videoField = validVideos.length
    ? `<select id="dub-media">${validVideos.map((item) => `<option value="${esc(item.id)}"${item.id === selectedVideoId ? " selected" : ""}>${esc(item.original_name || item.id)}</option>`).join("")}</select>`
    : `<select id="dub-media" disabled><option value="">${esc(t("dubbing.needVideo"))}</option></select>`;

  const snapshotsHtml = snapshots.length
    ? snapshots.map(snapshotMarkup).join("")
    : emptyHtml(t("dubbing.empty"));

  host.innerHTML = `
    <div class="stack">
      ${loadError ? alertHtml(localizeError(loadError), "danger") : ""}
      <div class="card stack">
        <div>
          <h2 class="card-title">${esc(t("dubbing.title"))}</h2>
          <p class="card-sub">${esc(t("dubbing.desc"))}</p>
        </div>
        ${voiceWarning}
        ${videoWarning}
        <form id="dub-form" class="stack" novalidate>
          <div class="form-grid">
            <div class="field">
              <label for="dub-voice">${esc(t("dubbing.voice"))}</label>
              ${voiceField}
            </div>
            <div class="field">
              <label for="dub-media">${esc(t("dubbing.media"))}</label>
              ${videoField}
            </div>
          </div>
          <div class="row wrap">
            <label class="checkbox"><input type="checkbox" id="dub-use-translation"${useTranslationDefault ? " checked" : ""}><span>${esc(t("dubbing.useTranslation"))}</span></label>
            <label class="checkbox"><input type="checkbox" id="dub-use-reference" checked><span>${esc(t("dubbing.useReferenceText"))}</span></label>
          </div>
          ${translationWarning}
          <div class="field">
            <label for="dub-qa-focus">${esc(t("dubbing.qaFocus"))}</label>
            <textarea id="dub-qa-focus" rows="2" placeholder="${esc(t("dubbing.qaFocusPlaceholder"))}">${esc(settings.qa_focus || "")}</textarea>
          </div>
          <label class="checkbox"><input type="checkbox" id="dub-auto-quality"${autoQualityDefault ? " checked" : ""}><span>${esc(t("dubbing.autoQuality"))}</span></label>
          <div class="row wrap">
            <label class="checkbox"><input type="checkbox" id="dub-use-vision"${useVisionDefault ? " checked" : ""}><span>${esc(t("quality.useVision"))}</span></label>
            <label class="checkbox"><input type="checkbox" id="dub-use-audio"${useAudioDefault ? " checked" : ""}><span>${esc(t("quality.useAudio"))}</span></label>
          </div>
          ${privacyHint}
          <div class="form-actions">
            <button type="submit" class="btn btn-primary" id="dub-submit"${canRun ? "" : " disabled"}>${esc(t("dubbing.start"))}</button>
            ${canRun ? "" : `<span class="muted small">${esc(t("dubbing.needVoiceVideo"))}</span>`}
          </div>
          <div id="dub-error"></div>
        </form>
      </div>
      <div class="card stack">
        <div class="row row-between wrap">
          <h2 class="card-title">${esc(t("dubbing.snapshots"))}</h2>
          <span class="muted small">${esc(String(snapshots.length))}</span>
        </div>
        <div id="dub-snapshots" class="stack">${snapshotsHtml}</div>
      </div>
    </div>`;

  const form = host.querySelector("#dub-form");
  const voiceSelect = host.querySelector("#dub-voice");
  const videoSelect = host.querySelector("#dub-media");
  const useTranslation = host.querySelector("#dub-use-translation");
  const useReference = host.querySelector("#dub-use-reference");
  const qaFocus = host.querySelector("#dub-qa-focus");
  const autoQuality = host.querySelector("#dub-auto-quality");
  const useVision = host.querySelector("#dub-use-vision");
  const useAudio = host.querySelector("#dub-use-audio");
  const submit = host.querySelector("#dub-submit");
  const errorBox = host.querySelector("#dub-error");
  const translationWarn = host.querySelector("#dub-translation-warning");
  const privacy = host.querySelector("#dub-privacy-hint");

  function syncOptions() {
    if (translationWarn) translationWarn.hidden = !useTranslation?.checked;
    if (privacy) privacy.hidden = !(useVision?.checked || useAudio?.checked);
    if (voiceSelect) selectedVoiceId = voiceSelect.value;
    if (videoSelect) selectedVideoId = videoSelect.value;
  }

  async function onSubmit(event) {
    event.preventDefault();
    errorBox.innerHTML = "";
    selectedVoiceId = voiceSelect?.value || "";
    selectedVideoId = videoSelect?.value || "";
    if (!selectedVoiceId || !selectedVideoId) {
      errorBox.innerHTML = alertHtml(t("dubbing.needVoiceVideo"), "danger");
      return;
    }
    const previousText = submit.textContent;
    submit.disabled = true;
    submit.textContent = t("common.working");
    try {
      const payload = {
        voice_id: selectedVoiceId,
        use_translation: Boolean(useTranslation?.checked),
        use_reference_text: Boolean(useReference?.checked),
        media_id: selectedVideoId,
        qa_focus: (qaFocus?.value || "").trim(),
        auto_quality: Boolean(autoQuality?.checked),
        ui_language: getLanguage(),
        use_vision: Boolean(useVision?.checked),
        use_audio: Boolean(useAudio?.checked),
      };
      const response = await api.dub(projectId, payload);
      const task = response?.task;
      ctx.toast(t("dubbing.queued"), "info");
      helpers.refreshTasks();
      helpers.trackTask(task, {
        successMessage: t("dubbing.finished"),
        onSuccess: () => ctx.rerender(),
      });
      submit.textContent = previousText;
    } catch (error) {
      errorBox.innerHTML = alertHtml(localizeError(error), "danger");
      submit.disabled = false;
      submit.textContent = previousText;
    }
  }

  form?.addEventListener("submit", onSubmit);
  host.addEventListener("change", syncOptions);

  return () => {
    form?.removeEventListener("submit", onSubmit);
    host.removeEventListener("change", syncOptions);
  };
}
