"use strict";

const {
  app,
  BrowserWindow,
  Menu,
  Tray,
  nativeImage,
  dialog,
  shell,
  session,
  Notification,
} = require("electron");
const fs = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");
const { resolveProfile, ensureProfileDirectories } = require("./profile.cjs");
const { BackendController, BackendStartupError, COOKIE_NAME } = require("./backend.cjs");

const APP_ID = "com.revoicelite.desktop";
const APP_TITLE = "Revoice Lite";
const profile = resolveProfile({
  isPackaged: app.isPackaged,
  resourcesPath: process.resourcesPath,
  repoRoot: path.resolve(__dirname, "..", ".."),
});

ensureProfileDirectories(profile);
app.setPath("userData", profile.desktopDir);
app.setAppUserModelId(APP_ID);

if (profile.testMode && profile.testCdpPort) {
  app.commandLine.appendSwitch("remote-debugging-port", String(profile.testCdpPort));
  app.commandLine.appendSwitch("remote-allow-origins", "*");
}
// The desktop renderer is local and offline. Avoid browser background services and remote probes.
for (const feature of [
  "disable-background-networking",
  "disable-component-update",
  "disable-domain-reliability",
  "disable-sync",
  "metrics-recording-only",
  "no-first-run",
  "no-default-browser-check",
]) {
  app.commandLine.appendSwitch(feature);
}
app.commandLine.appendSwitch("disable-features", "AutofillServerCommunication,MediaRouter,OptimizationHints,Translate");

const gotSingleInstanceLock = app.requestSingleInstanceLock();
if (!gotSingleInstanceLock) {
  app.quit();
}

const SPLASH_FILE = path.join(__dirname, "splash.html");
const ICON_PNG = path.join(__dirname, "assets", "icon.png");
const ICON_ICO = path.join(__dirname, "assets", "icon.ico");
const backend = new BackendController(profile);
const state = {
  window: null,
  tray: null,
  appOrigin: "",
  quitting: false,
  sessionConfigured: false,
  activeTaskCount: 0,
  pollTimer: null,
  pollInFlight: false,
  hideHintShown: false,
  lastDownload: null,
  saveStateTimer: null,
};

function log(level, message) {
  const line = `[${new Date().toISOString()}] [${level}] ${message}\n`;
  try {
    fs.appendFileSync(profile.desktopLog, line);
  } catch {
    // Logging must never prevent the application from starting or shutting down.
  }
  if (!app.isPackaged) {
    const stream = level === "ERROR" ? process.stderr : process.stdout;
    stream.write(line);
  }
}

function errorToLog(error) {
  if (!error) return "";
  return `${error.stack || error.message || String(error)}${error.logTail ? `\n${error.logTail}` : ""}`;
}

function isAppOrigin(url) {
  if (!state.appOrigin || !url) return false;
  try {
    return new URL(url).origin === state.appOrigin;
  } catch {
    return false;
  }
}

function loadWindowState() {
  const fallback = { width: 1360, height: 880, maximized: false };
  try {
    if (!fs.existsSync(profile.stateFile)) return fallback;
    const raw = JSON.parse(fs.readFileSync(profile.stateFile, "utf8"));
    const width = Math.max(960, Math.min(4096, Number(raw.width) || fallback.width));
    const height = Math.max(640, Math.min(2400, Number(raw.height) || fallback.height));
    const next = { width, height, maximized: Boolean(raw.maximized) };
    if (Number.isFinite(raw.x) && Number.isFinite(raw.y)) {
      const visible = require("electron").screen.getAllDisplays().some((display) => {
        const area = display.workArea;
        return raw.x < area.x + area.width - 80 && raw.x + width > area.x + 80
          && raw.y >= area.y - 10 && raw.y < area.y + area.height - 80;
      });
      if (visible) {
        next.x = Math.round(raw.x);
        next.y = Math.round(raw.y);
      }
    }
    return next;
  } catch {
    return fallback;
  }
}

function saveWindowState() {
  const window = state.window;
  if (!window || window.isDestroyed()) return;
  try {
    const bounds = window.getNormalBounds();
    const data = { ...bounds, maximized: window.isMaximized() };
    const temporary = `${profile.stateFile}.tmp`;
    fs.writeFileSync(temporary, JSON.stringify(data));
    fs.renameSync(temporary, profile.stateFile);
  } catch (error) {
    log("WARN", `Could not save window state: ${error.message}`);
  }
}

function scheduleWindowStateSave() {
  clearTimeout(state.saveStateTimer);
  state.saveStateTimer = setTimeout(saveWindowState, 250);
}

function createMainWindow() {
  const saved = loadWindowState();
  const window = new BrowserWindow({
    width: saved.width,
    height: saved.height,
    x: saved.x,
    y: saved.y,
    minWidth: 960,
    minHeight: 640,
    show: false,
    title: APP_TITLE,
    icon: fs.existsSync(ICON_ICO) ? ICON_ICO : ICON_PNG,
    backgroundColor: "#f5f0e8",
    autoHideMenuBar: true,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webviewTag: false,
      spellcheck: false,
      devTools: profile.testMode,
      backgroundThrottling: false,
    },
  });
  state.window = window;
  Menu.setApplicationMenu(null);
  window.setMenuBarVisibility(false);
  if (saved.maximized) window.maximize();

  window.once("ready-to-show", () => {
    if (!state.quitting) window.show();
  });
  window.on("resize", scheduleWindowStateSave);
  window.on("move", scheduleWindowStateSave);
  window.on("close", (event) => {
    if (state.quitting) {
      saveWindowState();
      return;
    }
    event.preventDefault();
    saveWindowState();
    if (state.appOrigin && state.activeTaskCount > 0) {
      window.hide();
      notifyBackgroundTasks();
    } else {
      void quitApplication();
    }
  });
  window.on("closed", () => {
    if (state.window === window) state.window = null;
  });

  const webContents = window.webContents;
  webContents.on("will-navigate", (event, url) => {
    if (isAppOrigin(url) || url === pathToFileURL(SPLASH_FILE).href) return;
    event.preventDefault();
    openExternalSafely(url);
  });
  webContents.setWindowOpenHandler(({ url }) => {
    openExternalSafely(url);
    return { action: "deny" };
  });
  webContents.on("will-attach-webview", (event) => event.preventDefault());
  webContents.on("render-process-gone", (_event, details) => {
    log("ERROR", `Renderer exited: ${details.reason} (${details.exitCode})`);
    if (state.quitting) return;
    void dialog.showMessageBox(window, {
      type: "error",
      title: APP_TITLE,
      message: "界面进程意外退出",
      detail: `原因：${details.reason}。可以重新载入本地界面；尚未完成的任务由后台继续处理。`,
      buttons: ["重新载入", "退出"],
      defaultId: 0,
      cancelId: 1,
      noLink: true,
    }).then(({ response }) => {
      if (response === 0 && state.appOrigin && !window.isDestroyed()) void window.loadURL(state.appOrigin);
      else void quitApplication({ confirmed: true });
    });
  });
  void window.loadFile(SPLASH_FILE);
  return window;
}

function openExternalSafely(url) {
  if (profile.testMode) return;
  try {
    const parsed = new URL(url);
    if (parsed.protocol === "https:" || parsed.protocol === "http:") void shell.openExternal(parsed.href);
  } catch {
    // Ignore malformed or unsupported protocols.
  }
}

function showWindow() {
  const window = state.window;
  if (!window || window.isDestroyed()) return;
  if (window.isMinimized()) window.restore();
  window.show();
  window.focus();
}

function notifyBackgroundTasks() {
  if (state.hideHintShown) return;
  state.hideHintShown = true;
  try {
    if (process.platform === "win32" && state.tray) {
      state.tray.displayBalloon({
        title: "Revoice Lite 仍在后台运行",
        content: "任务尚未完成。完成后可重新打开窗口，或右键托盘图标退出。",
        iconType: "info",
      });
    } else if (Notification.isSupported()) {
      new Notification({
        title: "Revoice Lite 仍在后台运行",
        body: "任务尚未完成。完成后可重新打开窗口。",
      }).show();
    }
  } catch {
    // A hidden window already keeps work alive; the balloon is only a courtesy hint.
  }
}

function trayMenu() {
  return Menu.buildFromTemplate([
    { label: "打开 Revoice Lite", click: showWindow },
    { type: "separator" },
    {
      label: state.activeTaskCount > 0 ? `后台任务：${state.activeTaskCount} 个运行中` : "当前没有运行中的任务",
      enabled: false,
    },
    { label: "打开数据文件夹", click: () => void shell.openPath(profile.dataDir) },
    { label: "查看运行日志", click: () => void shell.openPath(profile.logsDir) },
    { type: "separator" },
    { label: "退出 Revoice Lite", click: () => void quitApplication() },
  ]);
}

function updateTray() {
  if (!state.tray) return;
  state.tray.setToolTip(state.activeTaskCount > 0 ? `${APP_TITLE} · ${state.activeTaskCount} 个任务运行中` : APP_TITLE);
  state.tray.setContextMenu(trayMenu());
}

function createTray() {
  try {
    const icon = nativeImage.createFromPath(fs.existsSync(ICON_ICO) ? ICON_ICO : ICON_PNG);
    state.tray = new Tray(icon.resize({ width: 20, height: 20 }));
    state.tray.on("click", showWindow);
    state.tray.on("double-click", showWindow);
    state.tray.on("balloon-click", showWindow);
    updateTray();
  } catch (error) {
    log("WARN", `Could not create tray icon: ${error.message}`);
    state.tray = null;
  }
}

async function pollActiveTasks() {
  if (state.pollInFlight || !state.appOrigin || state.quitting) return;
  state.pollInFlight = true;
  try {
    const count = await backend.getActiveTaskCount();
    if (count !== state.activeTaskCount) {
      state.activeTaskCount = count;
      updateTray();
    }
  } finally {
    state.pollInFlight = false;
  }
}

function startTaskPolling() {
  if (state.pollTimer) return;
  void pollActiveTasks();
  state.pollTimer = setInterval(() => void pollActiveTasks(), 1600);
  state.pollTimer.unref?.();
}

function downloadDefaults(filename) {
  let decoded = filename || "download";
  try {
    // The server uses RFC 5987/6266 filenames, which Chromium already presents as a filename.
    decoded = decodeURIComponent(decoded);
  } catch {
    // Keep Chromium's original filename when it is not URI-encoded.
  }
  const safe = path.basename(decoded).replace(/[<>:"/\\|?*\u0000-\u001f]/g, "_").replace(/[. ]+$/g, "") || "download";
  return { safe, directory: app.getPath("downloads") };
}

function uniqueTestPath(directory, filename) {
  fs.mkdirSync(directory, { recursive: true });
  const extension = path.extname(filename);
  const stem = filename.slice(0, filename.length - extension.length);
  let candidate = path.join(directory, filename);
  let index = 1;
  while (fs.existsSync(candidate)) {
    candidate = path.join(directory, `${stem}-${index}${extension}`);
    index += 1;
  }
  return candidate;
}

function configureSession() {
  if (state.sessionConfigured) return;
  state.sessionConfigured = true;
  const ses = session.defaultSession;
  ses.setPermissionRequestHandler((webContents, permission, callback) => {
    callback(Boolean(isAppOrigin(webContents?.getURL?.()) && permission === "clipboard-sanitized-write"));
  });
  ses.setPermissionCheckHandler((_webContents, permission, requestingOrigin) => {
    return Boolean(isAppOrigin(requestingOrigin) && permission === "clipboard-sanitized-write");
  });
  ses.on("will-download", (event, item, webContents) => {
    const source = item.getURL();
    if (!isAppOrigin(source) || !webContents || !isAppOrigin(webContents.getURL())) {
      event.preventDefault();
      log("WARN", `Blocked a download from a non-app origin: ${source}`);
      return;
    }
    const { safe, directory } = downloadDefaults(item.getFilename());
    const record = { filename: safe, state: "started", path: "", bytes: 0 };
    state.lastDownload = record;
    if (profile.testMode && profile.testSaveDir) {
      const target = uniqueTestPath(profile.testSaveDir, safe);
      item.setSavePath(target);
      record.path = target;
    } else {
      item.setSaveDialogOptions({
        title: "保存导出文件",
        defaultPath: path.join(directory, safe),
        buttonLabel: "保存",
      });
    }
    item.on("updated", (_event, progress) => {
      record.bytes = progress.receivedBytes;
    });
    item.once("done", (_event, status) => {
      record.state = status;
      record.path = item.getSavePath() || record.path;
      record.bytes = record.bytes || item.getTotalBytes();
      log("INFO", `Download ${status}: ${record.filename} (${record.bytes} bytes)`);
      if (status !== "completed" && !state.quitting && status !== "cancelled") {
        void dialog.showMessageBox(state.window || undefined, {
          type: "error",
          title: APP_TITLE,
          message: "文件保存失败",
          detail: `未能保存“${safe}”。请检查磁盘空间和保存目录的写入权限后重试。\n状态：${status}`,
          buttons: ["确定"],
        });
      }
    });
  });
}

function friendlyStartupError(error) {
  const code = error instanceof BackendStartupError ? error.code : "UNKNOWN";
  const messages = {
    MISSING_FILES: ["本地运行文件不完整", "安装目录缺少 Python、模型或媒体工具。请重新运行安装程序，或查看启动日志确认缺失文件。"],
    PREFLIGHT_FAILED: ["本地引擎自检未通过", "运行环境不满足要求。请查看下方的检查结果与启动日志。"],
    GPU_UNAVAILABLE: ["未检测到可用的 NVIDIA GPU", "请更新 NVIDIA 显卡驱动，确认显卡支持 CUDA，并关闭可能占用显存的程序后重试。"],
    MODEL_INVALID: ["本地模型文件缺失或不完整", "请重新安装应用，或检查模型目录中的文件是否完整。"],
    DATA_NOT_WRITABLE: ["无法写入应用数据目录", "请检查磁盘空间和本地数据目录的写入权限后重试。"],
    PREFLIGHT_PROCESS: ["本地引擎自检未能运行", "Python 运行环境可能已损坏，或安全软件阻止了启动。请查看启动日志。"],
    PREFLIGHT_REPORT: ["无法读取本地引擎自检结果", "运行环境可能已损坏。请查看启动日志后重试。"],
    BACKEND_TIMEOUT: ["本地服务启动超时", "磁盘或显卡可能正忙。请稍后重试；如反复出现，请查看运行日志。"],
    BACKEND_EXITED: ["本地服务启动失败", "服务进程在就绪前退出。请查看运行日志以确认具体原因。"],
    UNKNOWN: ["Revoice Lite 无法启动", "启动本地服务时发生未预期的错误。请查看运行日志后重试。"],
  };
  const [message, guidance] = messages[code] || messages.UNKNOWN;
  const raw = String(error?.detail || error?.message || error || "").trim().slice(-1800);
  const tail = String(error?.logTail || "").trim().slice(-1000);
  const parts = [guidance];
  if (raw) parts.push(`原因：${raw}`);
  if (tail) parts.push(`最近日志：\n${tail}`);
  parts.push(`启动日志：${profile.desktopLog}`);
  return { code, message, detail: parts.join("\n\n") };
}

async function showStartupFailure(error) {
  const friendly = friendlyStartupError(error);
  log("ERROR", `Startup failed [${friendly.code}]: ${String(error?.detail || error?.message || error)}\n${error?.logTail || ""}`);
  while (!state.quitting) {
    const window = state.window && !state.window.isDestroyed() ? state.window : undefined;
    const result = await dialog.showMessageBox(window, {
      type: "error",
      title: `${APP_TITLE} 无法启动`,
      message: friendly.message,
      detail: friendly.detail,
      buttons: ["重试", "打开日志目录", "退出"],
      defaultId: 0,
      cancelId: 2,
      noLink: true,
    });
    if (result.response === 1) {
      await shell.openPath(profile.logsDir);
      continue;
    }
    return result.response === 0 ? "retry" : "quit";
  }
  return "quit";
}

async function bootstrap() {
  createTray();
  const window = createMainWindow();
  await new Promise((resolve) => window.webContents.once("did-finish-load", resolve));
  while (!state.quitting) {
    try {
      log("INFO", `Starting isolated ${profile.mode} backend`);
      const { origin } = await backend.start();
      if (state.quitting) return;
      if (!window || window.isDestroyed()) return;
      configureSession();
      state.appOrigin = origin;
      await session.defaultSession.cookies.set({
        url: origin,
        name: COOKIE_NAME,
        value: backend.token,
        path: "/",
        httpOnly: true,
        sameSite: "lax",
      });
      await window.loadURL(`${origin}/`);
      log("INFO", `Desktop window ready at ${origin} (${window.webContents.getTitle()})`);
      startTaskPolling();
      return;
    } catch (error) {
      if (state.quitting) return;
      const action = await showStartupFailure(error);
      if (action === "retry") {
        await backend.stop(1000);
        if (!state.appOrigin && window && !window.isDestroyed()) await window.loadFile(SPLASH_FILE);
        continue;
      }
      await quitApplication({ confirmed: true });
      return;
    }
  }
}

let quitPromise = null;
function quitApplication({ confirmed = false } = {}) {
  if (quitPromise) return quitPromise;
  quitPromise = (async () => {
    if (!confirmed && state.appOrigin && state.activeTaskCount > 0) {
      showWindow();
      const answer = await dialog.showMessageBox(state.window || undefined, {
        type: "warning",
        title: APP_TITLE,
        message: `仍有 ${state.activeTaskCount} 个任务正在运行`,
        detail: "退出会中断正在处理的任务。已保存的项目、声音和已完成的产物不会丢失。",
        buttons: ["继续运行", "仍然退出"],
        defaultId: 0,
        cancelId: 0,
        noLink: true,
      });
      if (answer.response !== 1) {
        quitPromise = null;
        return;
      }
    }
    state.quitting = true;
    clearTimeout(state.saveStateTimer);
    if (state.pollTimer) clearInterval(state.pollTimer);
    state.pollTimer = null;
    saveWindowState();
    log("INFO", "Shutting down desktop session");
    try {
      if (state.tray) {
        state.tray.destroy();
        state.tray = null;
      }
    } catch {
      // Tray is already gone.
    }
    await backend.stop();
    log("INFO", "Desktop session stopped");
    app.quit();
  })();
  return quitPromise;
}

if (gotSingleInstanceLock) {
  app.on("second-instance", () => {
    if (!state.window) return;
    if (state.window.isMinimized()) state.window.restore();
    showWindow();
  });
  app.on("before-quit", (event) => {
    if (!state.quitting) {
      event.preventDefault();
      void quitApplication();
    }
  });
  app.on("window-all-closed", () => {
    if (!state.quitting) void quitApplication({ confirmed: true });
  });
  app.on("activate", () => {
    if (state.window) showWindow();
  });
  app.whenReady().then(() => {
    log("INFO", `Initializing ${APP_TITLE} ${app.getVersion()} [${profile.mode}]`);
    return bootstrap();
  }).catch((error) => {
    log("ERROR", `Fatal initialization error: ${errorToLog(error)}`);
    dialog.showErrorBox(`${APP_TITLE} 无法启动`, `初始化失败：${error.message}\n日志：${profile.desktopLog}`);
    app.exit(1);
  });
}
