import {
  initI18n,
  isSupportedLocale,
  getLanguage,
  localizeError,
  setLanguage,
  SUPPORTED_LOCALES,
  t,
} from "./i18n.js";
import { api } from "./api.js";
import {
  getState,
  navigate,
  pageTitleKey,
  parseHash,
  setState,
} from "./core.js";
import { alertHtml } from "./ui.js";
import { esc } from "./utils.js";
import { renderNotFoundPage } from "./pages/notFound.js";
import { renderProjectsPage } from "./pages/projects.js";
import { renderProjectPage } from "./pages/project.js";
import { renderVoicesPage } from "./pages/voices.js";
import { renderSpeechPage } from "./pages/speech.js";
import { renderProvidersPage } from "./pages/providers.js";
import { renderTasksPage } from "./pages/tasks.js";
import { renderSettingsPage } from "./pages/settings.js";
import { renderDataPage } from "./pages/data.js";

const root = document.getElementById("app");
const PAGES = {
  projects: renderProjectsPage,
  project: renderProjectPage,
  voices: renderVoicesPage,
  speech: renderSpeechPage,
  providers: renderProvidersPage,
  tasks: renderTasksPage,
  settings: renderSettingsPage,
  data: renderDataPage,
  notFound: renderNotFoundPage,
};
const NAV_ITEMS = [
  { name: "projects", href: "#/projects", label: "nav.projects" },
  { name: "voices", href: "#/voices", label: "nav.voices" },
  { name: "speech", href: "#/speech", label: "nav.speech" },
  { name: "providers", href: "#/providers", label: "nav.providers" },
  { name: "tasks", href: "#/tasks", label: "nav.tasks", count: true },
  { name: "settings", href: "#/settings", label: "nav.settings" },
  { name: "data", href: "#/data", label: "nav.data" },
];

const BRAND_MARK = `<svg viewBox="0 0 32 32" focusable="false" aria-hidden="true">
  <rect width="32" height="32" rx="10" fill="currentColor"/>
  <g fill="#FFF8F0">
    <rect x="6.8" y="13" width="2.4" height="6" rx="1.2" opacity=".9"/>
    <rect x="10.65" y="9" width="2.6" height="14" rx="1.3"/>
    <rect x="14.7" y="6" width="2.6" height="20" rx="1.3"/>
    <rect x="18.75" y="10" width="2.6" height="12" rx="1.3" opacity=".96"/>
    <rect x="22.8" y="12.5" width="2.4" height="7" rx="1.2" opacity=".86"/>
  </g>
</svg>`;

const NAV_ICONS = {
  projects: `<svg viewBox="0 0 24 24"><path d="M3.5 7.5a2 2 0 0 1 2-2h3.2l2 2.2h7.8a2 2 0 0 1 2 2v7.8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/></svg>`,
  voices: `<svg viewBox="0 0 24 24"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3M8.5 21h7"/></svg>`,
  speech: `<svg viewBox="0 0 24 24"><path d="M20.5 11.5a8 8 0 0 1-8 8H7.5l-4 1.8 1.1-4.2a8 8 0 1 1 15.9-5.6Z"/><path d="M8 9.5h8M8 13.5h5"/></svg>`,
  providers: `<svg viewBox="0 0 24 24"><path d="M11 3.5l1.8 5.2 5.2 1.8-5.2 1.8L11 17.5l-1.8-5.2L4 10.5l5.2-1.8L11 3.5Z"/><path d="M19 14.5l.7 2.3 2.3.7-2.3.7-.7 2.3-.7-2.3-2.3-.7 2.3-.7.7-2.3Z"/></svg>`,
  tasks: `<svg viewBox="0 0 24 24"><path d="M9.5 6h11M9.5 12h11M9.5 18h11"/><path d="M3.5 6l1.4 1.4L7.6 4.7M3.5 12l1.4 1.4 2.7-2.7M3.5 18l1.4 1.4 2.7-2.7"/></svg>`,
  settings: `<svg viewBox="0 0 24 24"><path d="M4 7h7M16 7h4M4 17h3M12 17h8"/><circle cx="13.5" cy="7" r="2.3"/><circle cx="9.5" cy="17" r="2.3"/></svg>`,
  data: `<svg viewBox="0 0 24 24"><ellipse cx="12" cy="5.5" rx="7.5" ry="3"/><path d="M4.5 5.5v6c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3v-6M4.5 11.5v6c0 1.7 3.4 3 7.5 3s7.5-1.3 7.5-3v-6"/></svg>`,
};

const GLOBE_ICON = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3.5 3 14.5 0 18c-3-3.5-3-14.5 0-18Z"/></svg>`;

let pageCleanup = null;
let renderToken = 0;
let hashBound = false;
let pollTimer = null;
let activeTaskCount = 0;

function currentRoute() {
  return parseHash(window.location.hash);
}

function navMarkup(route) {
  return NAV_ITEMS.map((item) => {
    const active = item.name === route.name || (item.name === "projects" && route.name === "project");
    return `<a class="nav-link${active ? " is-active" : ""}" href="${item.href}"${active ? ' aria-current="page"' : ""}>
      <span class="nav-icon" aria-hidden="true">${NAV_ICONS[item.name] || ""}</span>
      <span class="nav-label">${esc(t(item.label))}</span>
      ${item.count ? `<span class="nav-count" id="nav-task-count"${activeTaskCount ? "" : " hidden"}>${esc(String(activeTaskCount))}</span>` : ""}
    </a>`;
  }).join("");
}

function renderShell(route = currentRoute()) {
  root.innerHTML = `
    <div class="app-shell">
      <aside class="sidebar">
        <div class="sidebar-top">
          <a class="brand" href="#/projects">
            <span class="brand-mark" aria-hidden="true">${BRAND_MARK}</span>
            <span class="brand-copy">
              <span class="brand-name">Revoice Lite</span>
              <span class="brand-sub">${esc(t("app.tagline"))}</span>
            </span>
          </a>
          <nav class="nav" aria-label="${esc(t("nav.projects"))} / ${esc(t("nav.voices"))} ...">
            ${navMarkup(route)}
          </nav>
        </div>
        <div class="sidebar-foot">
          <label class="language-picker">
            <span class="language-icon" aria-hidden="true">${GLOBE_ICON}</span>
            <span class="sr-only">${esc(t("language.label"))}</span>
            <select id="language-select" aria-label="${esc(t("language.label"))}">
              ${SUPPORTED_LOCALES.map((code) => `<option value="${esc(code)}"${code === getLanguage() ? " selected" : ""}>${esc(t(`language.${code}`, undefined, code))}</option>`).join("")}
            </select>
          </label>
        </div>
      </aside>
      <div class="workspace">
        <main class="main">
          <div id="page" class="page"></div>
        </main>
      </div>
      <div class="toast-stack" id="toasts" aria-live="polite" aria-atomic="false"></div>
    </div>`;

  const select = root.querySelector("#language-select");
  if (select) {
    select.addEventListener("change", () => {
      void changeLanguage(select.value, select);
    });
  }
  updateNav(route);
  updateTaskCount();
}

function updateNav(route = currentRoute()) {
  let activeLink = null;
  for (const link of root.querySelectorAll(".nav-link")) {
    const href = link.getAttribute("href");
    const name = href?.replace("#/", "");
    const active = name === route.name || (name === "projects" && route.name === "project");
    link.classList.toggle("is-active", active);
    if (active) {
      link.setAttribute("aria-current", "page");
      activeLink = link;
    } else {
      link.removeAttribute("aria-current");
    }
  }
  // Keep the current section visible when the navigation collapses into a scrollable strip.
  const nav = activeLink?.closest(".nav");
  if (nav && nav.scrollWidth > nav.clientWidth + 1) {
    const navRect = nav.getBoundingClientRect();
    const linkRect = activeLink.getBoundingClientRect();
    nav.scrollLeft += linkRect.left + linkRect.width / 2 - (navRect.left + navRect.width / 2);
  }
}

function updateTaskCount() {
  const badge = root.querySelector("#nav-task-count");
  if (!badge) return;
  badge.textContent = String(activeTaskCount);
  badge.hidden = activeTaskCount === 0;
  const link = badge.closest(".nav-link");
  if (link) link.setAttribute("title", t("tasks.runningCount", { count: activeTaskCount }));
}

async function changeLanguage(next, select) {
  const previous = getLanguage();
  if (!isSupportedLocale(next) || next === previous) return;
  setLanguage(next);
  try {
    const settings = await api.updateSettings({ ui_language: next });
    setState({ settings });
    renderShell();
    void renderRoute();
  } catch (error) {
    setLanguage(previous);
    if (select) select.value = previous;
    showToast(localizeError(error), "error");
  }
}

export function showToast(message, tone = "success") {
  let stack = document.getElementById("toasts");
  if (!stack) {
    stack = document.createElement("div");
    stack.id = "toasts";
    stack.className = "toast-stack";
    stack.setAttribute("aria-live", "polite");
    document.body.appendChild(stack);
  }
  const node = document.createElement("div");
  node.className = `toast toast-${tone === "error" ? "error" : tone === "warn" ? "warn" : tone === "info" ? "info" : "success"}`;
  node.setAttribute("role", tone === "error" ? "alert" : "status");
  node.textContent = message;
  stack.appendChild(node);
  window.setTimeout(() => node.remove(), tone === "error" ? 6500 : 4000);
}

function pageErrorMessage(error) {
  return alertHtml(localizeError(error), "danger");
}

async function renderRoute() {
  renderToken += 1;
  const token = renderToken;
  if (typeof pageCleanup === "function") {
    try {
      pageCleanup();
    } catch {
      // Page cleanup must never block navigation.
    }
  }
  pageCleanup = null;
  const state = getState();
  if (!state.booted) return;
  const route = currentRoute();
  const pageEl = root.querySelector("#page");
  if (!pageEl) return;
  updateNav(route);
  document.title = `${t(pageTitleKey(route))} · ${t("app.title")}`;
  pageEl.innerHTML = "";
  const renderer = PAGES[route.name] || renderNotFoundPage;
  const context = {
    route,
    state,
    navigate,
    toast: showToast,
    rerender: () => renderRoute(),
    applyLanguage,
    setTitle: (title) => {
      document.title = title ? `${title} · ${t("app.title")}` : t("app.title");
    },
    setPageError,
  };
  try {
    const cleanup = await renderer(pageEl, context);
    if (token === renderToken) {
      pageCleanup = typeof cleanup === "function" ? cleanup : null;
    } else if (typeof cleanup === "function") {
      cleanup();
    }
  } catch (error) {
    if (token !== renderToken) return;
    pageEl.innerHTML = `
      <div class="stack">
        ${pageErrorMessage(error)}
        <div class="row">
          <button class="btn btn-primary" id="retry-page-button">${esc(t("common.refreshData"))}</button>
        </div>
      </div>`;
    const button = pageEl.querySelector("#retry-page-button");
    if (button) button.addEventListener("click", () => void renderRoute());
  }
}

function setPageError(error) {
  showToast(localizeError(error), "error");
}

function applyLanguage(locale) {
  if (!isSupportedLocale(locale)) return;
  setLanguage(locale);
  renderShell();
  void renderRoute();
}

function showBootError(error) {
  root.innerHTML = `
    <div class="boot">
      <div class="boot-inner stack">
        <div class="brand"><span class="brand-mark" aria-hidden="true">${BRAND_MARK}</span><span class="brand-copy"><span class="brand-name">Revoice Lite</span><span class="brand-sub">${esc(t("app.tagline"))}</span></span></div>
        ${alertHtml(localizeError(error), "danger")}
        <p class="muted">${esc(t("app.backendOffline"))}</p>
        <button class="btn btn-primary" id="boot-retry-button">${esc(t("common.refreshData"))}</button>
      </div>
    </div>`;
  const retry = root.querySelector("#boot-retry-button");
  if (retry) retry.addEventListener("click", () => void boot());
}

function showBootLoading() {
  root.innerHTML = `
    <div class="boot">
      <div class="boot-inner stack">
        <div class="brand"><span class="brand-mark" aria-hidden="true">${BRAND_MARK}</span><span class="brand-copy"><span class="brand-name">Revoice Lite</span><span class="brand-sub">${esc(t("app.tagline"))}</span></span></div>
        <div class="row"><span class="spinner" aria-hidden="true"></span><span>${esc(t("app.loading"))}</span></div>
      </div>
    </div>`;
}

function bindHashChange() {
  if (hashBound) return;
  window.addEventListener("hashchange", () => void renderRoute());
  hashBound = true;
}

function startTaskPolling() {
  if (pollTimer) window.clearInterval(pollTimer);
  pollTimer = window.setInterval(() => void refreshTaskCount(), 3000);
}

async function refreshTaskCount() {
  if (document.hidden) return;
  try {
    const tasks = await api.listTasks({ limit: 100 });
    const active = (Array.isArray(tasks) ? tasks : []).filter((task) =>
      ["queued", "running", "cancelling"].includes(task.status),
    );
    if (active.length !== activeTaskCount) {
      activeTaskCount = active.length;
      updateTaskCount();
    }
  } catch {
    // Keep the shell usable while the backend is temporarily unavailable.
  }
}

async function boot() {
  initI18n();
  showBootLoading();
  try {
    const [meta, health, settings] = await Promise.all([
      api.meta(),
      api.health(),
      api.getSettings(),
    ]);
    setState({ meta, health, settings, booted: true, bootError: null });
    if (isSupportedLocale(settings?.ui_language)) {
      setLanguage(settings.ui_language);
    }
    renderShell();
    bindHashChange();
    startTaskPolling();
    if (!window.location.hash) {
      window.history.replaceState(null, "", "#/projects");
    }
    await renderRoute();
    void refreshTaskCount();
  } catch (error) {
    setState({ booted: false, bootError: error });
    showBootError(error);
  }
}

void boot();
