const state = {
  meta: null,
  health: null,
  settings: null,
  booted: false,
  bootError: null,
};

const stateListeners = new Set();
const taskListeners = new Set();

export function getState() {
  return state;
}

export function setState(patch) {
  Object.assign(state, patch);
  for (const listener of stateListeners) {
    try {
      listener(state);
    } catch {
      // Listener errors must not break navigation.
    }
  }
  return state;
}

export function subscribeState(listener) {
  stateListeners.add(listener);
  return () => stateListeners.delete(listener);
}

export function subscribeTasks(listener) {
  taskListeners.add(listener);
  return () => taskListeners.delete(listener);
}

export function emitTasks(tasks) {
  for (const listener of taskListeners) {
    try {
      listener(tasks);
    } catch {
      // Ignore listener failures during polling.
    }
  }
}

export const PAGE_TITLES = {
  projects: "nav.projects",
  project: "nav.projects",
  voices: "nav.voices",
  providers: "nav.providers",
  tasks: "nav.tasks",
  speech: "nav.speech",
  settings: "nav.settings",
  data: "nav.data",
  notFound: "notFound.title",
};

function decodePart(part) {
  try {
    return decodeURIComponent(part);
  } catch {
    return part;
  }
}

export function parseQuery(queryString) {
  const params = new URLSearchParams(queryString || "");
  const result = {};
  for (const [key, value] of params.entries()) result[key] = value;
  return result;
}

export function parseHash(hash) {
  let raw = String(hash || "").replace(/^#/, "");
  if (!raw) return { name: "projects", query: {} };
  if (!raw.startsWith("/")) raw = `/${raw}`;
  const [pathPart, queryPart] = raw.split("?");
  const parts = pathPart.split("/").filter(Boolean).map(decodePart);
  const query = parseQuery(queryPart);
  if (parts.length === 0) return { name: "projects", query };
  switch (parts[0]) {
    case "projects":
      if (parts.length >= 2) return { name: "project", projectId: parts[1], query };
      return { name: "projects", query };
    case "voices":
      return { name: "voices", query };
    case "providers":
      return { name: "providers", query };
    case "tasks":
      return { name: "tasks", query };
    case "speech":
      return { name: "speech", query };
    case "settings":
      return { name: "settings", query };
    case "data":
      return { name: "data", query };
    default:
      return { name: "notFound", query, path: pathPart };
  }
}

export function projectHash(projectId, tab = undefined, extra = {}) {
  const query = new URLSearchParams();
  if (tab) query.set("tab", tab);
  for (const [key, value] of Object.entries(extra || {})) {
    if (value !== undefined && value !== null && value !== "") query.set(key, String(value));
  }
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return `#/projects/${encodeURIComponent(projectId)}${suffix}`;
}

export function navigate(hash) {
  if (typeof window === "undefined") return;
  const target = hash.startsWith("#") ? hash : `#${hash}`;
  if (window.location.hash === target) {
    window.dispatchEvent(new HashChangeEvent("hashchange"));
  } else {
    window.location.hash = target;
  }
}

export function dispatchHashChange() {
  if (typeof window === "undefined") return;
  window.dispatchEvent(new HashChangeEvent("hashchange"));
}

export function isSameRoute(a, b) {
  if (!a || !b) return false;
  if (a.name !== b.name) return false;
  if (a.projectId !== b.projectId) return false;
  return true;
}

export function pageTitleKey(route) {
  return PAGE_TITLES[route?.name] || "app.title";
}

export function replaceQuery(route, patch) {
  const next = { ...(route?.query || {}), ...patch };
  for (const [key, value] of Object.entries(next)) {
    if (value === undefined || value === null || value === "") delete next[key];
  }
  const query = new URLSearchParams(next).toString();
  if (route?.name === "project") {
    return `#/projects/${encodeURIComponent(route.projectId)}${query ? `?${query}` : ""}`;
  }
  const name = route?.name || "projects";
  return `#/${name}${query ? `?${query}` : ""}`;
}
