export const API_BASE = "/api";

export class ApiError extends Error {
  constructor({ code, message, details, status }) {
    super(message || code || "Request failed");
    this.name = "ApiError";
    this.code = code || "UNKNOWN";
    this.details = details ?? null;
    this.status = status ?? 0;
  }
}

export function apiUrl(path, query) {
  const base = `${API_BASE}${path}`;
  if (!query) return base;
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === "") continue;
    params.set(key, String(value));
  }
  const suffix = params.toString();
  return suffix ? `${base}?${suffix}` : base;
}

async function parseBody(response) {
  const text = await response.text();
  if (!text) return null;
  const type = response.headers?.get?.("content-type") || "";
  if (type.includes("json")) {
    try {
      return JSON.parse(text);
    } catch {
      return text;
    }
  }
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

export async function request(path, options = {}) {
  const { method = "GET", body, form, query, signal, headers } = options;
  const init = { method, signal, headers: { Accept: "application/json" } };
  if (form !== undefined) {
    init.body = form;
  } else if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  if (headers) Object.assign(init.headers, headers);

  let response;
  try {
    response = await fetch(apiUrl(path, query), init);
  } catch (error) {
    throw new ApiError({
      code: "NETWORK",
      message: error?.message || "Network request failed",
      status: 0,
    });
  }
  const data = await parseBody(response);
  if (!response.ok) {
    const envelope = data && typeof data === "object" ? data.error : null;
    throw new ApiError({
      code: envelope?.code || `HTTP_${response.status}`,
      message: envelope?.message || (typeof data === "string" ? data : response.statusText),
      details: envelope?.details ?? null,
      status: response.status,
    });
  }
  return data;
}

const enc = encodeURIComponent;

export const api = {
  health: () => request("/health"),
  meta: () => request("/meta"),
  getSettings: () => request("/settings"),
  updateSettings: (patch) => request("/settings", { method: "PATCH", body: patch }),

  listProjects: () => request("/projects"),
  getProject: (projectId) => request(`/projects/${enc(projectId)}`),
  createProject: (data) => request("/projects", { method: "POST", body: data }),
  updateProject: (projectId, data) =>
    request(`/projects/${enc(projectId)}`, { method: "PATCH", body: data }),
  deleteProject: (projectId, confirm) =>
    request(`/projects/${enc(projectId)}`, { method: "DELETE", query: { confirm } }),
  importProject: ({ name, file, description, source_language, target_language, kind }) => {
    const form = new FormData();
    form.set("name", name);
    form.set("file", file);
    if (description) form.set("description", description);
    if (source_language) form.set("source_language", source_language);
    if (target_language) form.set("target_language", target_language);
    if (kind) form.set("kind", kind);
    return request("/projects/import", { method: "POST", form });
  },

  listMedia: (projectId) => request(`/projects/${enc(projectId)}/media`),
  uploadMedia: (projectId, file, kind) => {
    const form = new FormData();
    form.set("file", file);
    if (kind) form.set("kind", kind);
    return request(`/projects/${enc(projectId)}/media`, { method: "POST", form });
  },
  deleteMedia: (projectId, mediaId, confirm = true) =>
    request(`/projects/${enc(projectId)}/media/${enc(mediaId)}`, {
      method: "DELETE",
      query: { confirm },
    }),
  mediaSourceUrl: (projectId, mediaId, download = false) =>
    apiUrl(`/projects/${enc(projectId)}/media/${enc(mediaId)}/source`, download ? { download: "1" } : undefined),

  createTranscriptionTask: (projectId, data) =>
    request(`/projects/${enc(projectId)}/transcribe`, { method: "POST", body: data }),
  listTranscriptions: (projectId) => request(`/projects/${enc(projectId)}/transcriptions`),
  getCurrentTranscription: (projectId) =>
    request(`/projects/${enc(projectId)}/transcriptions/current`),
  getTranscription: (projectId, versionId) =>
    request(`/projects/${enc(projectId)}/transcriptions/${enc(versionId)}`),
  listSegments: (projectId) => request(`/projects/${enc(projectId)}/segments`),
  updateSegment: (projectId, segmentId, data) =>
    request(`/projects/${enc(projectId)}/segments/${enc(segmentId)}`, {
      method: "PATCH",
      body: data,
    }),
  listSegmentRevisions: (projectId, segmentId) =>
    request(`/projects/${enc(projectId)}/segments/${enc(segmentId)}/revisions`),
  listProjectRevisions: (projectId) => request(`/projects/${enc(projectId)}/revisions`),

  listArtifacts: (projectId) => request(`/projects/${enc(projectId)}/artifacts`),
  getArtifact: (projectId, artifactId) =>
    request(`/projects/${enc(projectId)}/artifacts/${enc(artifactId)}`),
  artifactDownloadUrl: (projectId, artifactId) =>
    apiUrl(`/projects/${enc(projectId)}/artifacts/${enc(artifactId)}/download`),
  exportSubtitles: (projectId, { format, content, version_id }) =>
    request(`/projects/${enc(projectId)}/subtitles/export`, {
      method: "POST",
      body: { format, content, version_id: version_id || undefined },
    }),

  listVoices: (includeDeleted = false) =>
    request("/voices", { query: includeDeleted ? { include_deleted: "true" } : undefined }),
  getVoice: (voiceId) => request(`/voices/${enc(voiceId)}`),
  createVoice: (input) => {
    const form = new FormData();
    for (const key of ["name", "language", "reference_text", "description", "consent_version"]) {
      if (input[key] !== undefined && input[key] !== null) form.set(key, String(input[key]));
    }
    form.set("consent_confirmed", input.consent_confirmed ? "true" : "false");
    form.set("file", input.file);
    return request("/voices", { method: "POST", form });
  },
  updateVoice: (voiceId, data) =>
    request(`/voices/${enc(voiceId)}`, { method: "PATCH", body: data }),
  deleteVoice: (voiceId) => request(`/voices/${enc(voiceId)}`, { method: "DELETE" }),
  voicePreviewUrl: (voiceId) => apiUrl(`/voices/${enc(voiceId)}/preview`),

  listSpeechGenerations: (limit = 50) => request("/speech/generations", { query: { limit } }),
  createSpeechGeneration: ({ voice_id, text }) =>
    request("/speech/generations", { method: "POST", body: { voice_id, text } }),
  speechAudioUrl: (generationId) => apiUrl(`/speech/generations/${enc(generationId)}/audio`),

  synthesizeSegment: (projectId, segmentId, data) =>
    request(`/projects/${enc(projectId)}/segments/${enc(segmentId)}/tts`, {
      method: "POST",
      body: data,
    }),
  segmentAudioUrl: (projectId, segmentId, { voice_id, generation_id } = {}) =>
    apiUrl(`/projects/${enc(projectId)}/segments/${enc(segmentId)}/audio`, {
      voice_id,
      generation_id,
    }),
  listTtsHistory: (projectId, query) => request(`/projects/${enc(projectId)}/tts/history`, { query }),
  assembleTts: (projectId, data) =>
    request(`/projects/${enc(projectId)}/tts/assemble`, { method: "POST", body: data }),

  translate: (projectId, { override } = {}) =>
    request(`/projects/${enc(projectId)}/translate`, {
      method: "POST",
      body: { override: Boolean(override) },
    }),
  dub: (projectId, data) =>
    request(`/projects/${enc(projectId)}/dub`, { method: "POST", body: data }),
  listSnapshots: (projectId) => request(`/projects/${enc(projectId)}/dubbing-snapshots`),
  getSnapshot: (projectId, snapshotId) =>
    request(`/projects/${enc(projectId)}/dubbing-snapshots/${enc(snapshotId)}`),

  createQualityReport: (projectId, data) =>
    request(`/projects/${enc(projectId)}/quality-reports`, { method: "POST", body: data }),
  listQualityReports: (projectId, { snapshot_id } = {}) =>
    request(`/projects/${enc(projectId)}/quality-reports`, {
      query: snapshot_id ? { snapshot_id } : undefined,
    }),
  getLatestQualityReport: (projectId, { snapshot_id } = {}) =>
    request(`/projects/${enc(projectId)}/quality-reports/latest`, {
      query: snapshot_id ? { snapshot_id } : undefined,
    }),
  getQualityReport: (projectId, reportId) =>
    request(`/projects/${enc(projectId)}/quality-reports/${enc(reportId)}`),
  clearQualityEvidence: (projectId, reportId) =>
    request(`/projects/${enc(projectId)}/quality-reports/${enc(reportId)}/clear-evidence`, {
      method: "POST",
    }),

  createMatchReport: (projectId, data) =>
    request(`/projects/${enc(projectId)}/match-reports`, { method: "POST", body: data }),
  listMatchReports: (projectId, { media_id } = {}) =>
    request(`/projects/${enc(projectId)}/match-reports`, {
      query: media_id ? { media_id } : undefined,
    }),
  getLatestMatchReport: (projectId, { media_id } = {}) =>
    request(`/projects/${enc(projectId)}/match-reports/latest`, {
      query: media_id ? { media_id } : undefined,
    }),
  getMatchReport: (projectId, reportId) =>
    request(`/projects/${enc(projectId)}/match-reports/${enc(reportId)}`),
  clearMatchEvidence: (projectId, reportId) =>
    request(`/projects/${enc(projectId)}/match-reports/${enc(reportId)}/clear-evidence`, {
      method: "POST",
    }),
  matchSegmentAudioUrl: (projectId, reportId, idx) =>
    apiUrl(`/projects/${enc(projectId)}/match-reports/${enc(reportId)}/segments/${enc(idx)}/audio`),

  listProviders: (includeDeleted = false) =>
    request("/providers", { query: includeDeleted ? { include_deleted: "true" } : undefined }),
  createProvider: (data) => request("/providers", { method: "POST", body: data }),
  updateProvider: (providerId, data) =>
    request(`/providers/${enc(providerId)}`, { method: "PATCH", body: data }),
  deleteProvider: (providerId) =>
    request(`/providers/${enc(providerId)}`, { method: "DELETE" }),
  testProvider: (providerId) =>
    request(`/providers/${enc(providerId)}/test`, { method: "POST" }),
  getBindings: () => request("/providers/bindings"),
  bindRole: (role, providerId) =>
    request(`/providers/bindings/${enc(role)}`, {
      method: "PUT",
      body: { provider_id: providerId },
    }),
  unbindRole: (role) =>
    request(`/providers/bindings/${enc(role)}`, { method: "DELETE" }),
  listProviderPresets: () => request("/providers/presets"),
  setProviderRoles: (providerId, roles) =>
    request(`/providers/${enc(providerId)}/roles`, {
      method: "PUT",
      body: { roles },
    }),

  listTasks: (query) => request("/tasks", { query }),
  getTask: (taskId) => request(`/tasks/${enc(taskId)}`),
  getTaskEvents: (taskId, { after_id } = {}) =>
    request(`/tasks/${enc(taskId)}/events`, { query: { after_id } }),
  cancelTask: (taskId) => request(`/tasks/${enc(taskId)}/cancel`, { method: "POST" }),
  retryTask: (taskId) => request(`/tasks/${enc(taskId)}/retry`, { method: "POST" }),

  listBackups: () => request("/backups"),
  createBackup: (scope) => request("/backups", { method: "POST", body: { scope } }),
  getBackup: (filename) => request(`/backups/${enc(filename)}`),
  backupDownloadUrl: (filename) => apiUrl(`/backups/${enc(filename)}/download`),
  verifyBackup: (filename) => request(`/backups/${enc(filename)}/verify`, { method: "POST" }),
  deleteBackup: (filename, confirm = true) =>
    request(`/backups/${enc(filename)}`, { method: "DELETE", query: { confirm } }),

  maintenanceStatus: () => request("/maintenance/status"),
  runMaintenance: (operation, confirm) =>
    request(`/maintenance/${enc(operation)}`, { method: "POST", body: { confirm: Boolean(confirm) } }),
};
