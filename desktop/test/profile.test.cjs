"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const {
  resolveProfile,
  validateRuntimeFiles,
  buildBackendEnvironment,
} = require("../src/profile.cjs");
const {
  BackendController,
  parseDoctorReport,
} = require("../src/backend.cjs");

test("development profile points to the repository and validated local runtime", () => {
  const root = path.resolve(__dirname, "..", "..");
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "revoice-desktop-profile-"));
  const profile = resolveProfile({
    isPackaged: false,
    resourcesPath: "",
    repoRoot: root,
    env: { REVOICE_DESKTOP_HOME: home },
    localAppData: path.join(home, "unused"),
  });
  assert.equal(profile.mode, "development");
  assert.equal(profile.appRoot, root);
  assert.equal(profile.srcRoot, path.join(root, "src"));
  assert.equal(profile.pythonExe, path.join(home, "venv", "Scripts", "python.exe"));
  assert.equal(profile.modelsDir, path.join(root, "data", "models"));
  assert.equal(profile.dataDir, path.join(root, "data"));
  assert.equal(profile.whisperModelDir, path.join(root, "data", "models", "faster-whisper-small"));
  assert.equal(profile.qwenModelDir, path.join(root, "data", "models", "Qwen3-TTS-12Hz-0.6B-Base"));
  assert.equal(profile.desktopDir, path.join(home, "desktop-dev"));
  assert.equal(profile.whisperDevice, "cuda");
  fs.rmSync(home, { recursive: true, force: true });
});

test("packaged profile stays inside the installed resources and per-user data roots", () => {
  const resources = path.join("D:\\", "Program Files", "RevoiceLite", "resources");
  const local = path.join("C:\\", "Users", "Example", "AppData", "Local");
  const profile = resolveProfile({
    isPackaged: true,
    resourcesPath: resources,
    repoRoot: "ignored",
    env: {},
    localAppData: local,
  });
  assert.equal(profile.packaged, true);
  assert.equal(profile.home, path.join(local, "RevoiceLite"));
  assert.equal(profile.appRoot, path.join(resources, "backend", "app"));
  assert.equal(profile.pythonExe, path.join(resources, "backend", "python", "python.exe"));
  assert.equal(profile.ffmpegPath, path.join(resources, "backend", "bin", "ffmpeg.exe"));
  assert.equal(profile.modelsDir, path.join(resources, "backend", "models"));
  assert.equal(profile.dataDir, path.join(local, "RevoiceLite", "data"));
  assert.equal(profile.desktopDir, path.join(local, "RevoiceLite", "desktop"));
  assert.equal(profile.logsDir, path.join(local, "RevoiceLite", "logs"));
});

test("backend environment forces real local engines and strips inherited overrides", () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "revoice-desktop-env-"));
  const profile = resolveProfile({
    isPackaged: true,
    resourcesPath: path.join(home, "resources"),
    repoRoot: home,
    env: { REVOICE_DESKTOP_HOME: home },
    localAppData: home,
  });
  const env = buildBackendEnvironment(
    profile,
    "a".repeat(64),
    {
      PATH: "C:\\Windows\\System32",
      SystemRoot: "C:\\Windows",
      REVOICE_ENGINE_MODE: "fake",
      REVOICE_WORKER_MODE: "process",
      REVOICE_DESKTOP_TOKEN: "wrong",
      REVOICE_SOME_SECRET: "secret",
      PYTHONPATH: "C:\\untrusted",
      NODE_OPTIONS: "--require bad.js",
      ELECTRON_RUN_AS_NODE: "1",
      OPENAI_API_KEY: "keep-for-explicit-provider-use",
    },
  );
  assert.equal(env.REVOICE_ENGINE_MODE, "real");
  assert.equal(env.REVOICE_WORKER_MODE, "inline");
  assert.equal(env.REVOICE_PACKAGED, "1");
  assert.equal(env.REVOICE_DESKTOP_MODE, "1");
  assert.equal(env.REVOICE_DESKTOP_TOKEN, "a".repeat(64));
  assert.equal(env.REVOICE_WHISPER_MODEL, profile.whisperModelDir);
  assert.equal(env.REVOICE_QWEN_TTS_MODEL, profile.qwenModelDir);
  assert.equal(env.REVOICE_WHISPER_DEVICE, "cuda");
  assert.equal(env.HF_HUB_OFFLINE, "1");
  assert.equal(env.TRANSFORMERS_OFFLINE, "1");
  assert.equal(env.PYTHONPATH, profile.srcRoot);
  assert.equal(env.PYTHONNOUSERSITE, "1");
  assert.equal(env.REVOICE_SOME_SECRET, undefined);
  assert.equal(env.NODE_OPTIONS, undefined);
  assert.equal(env.ELECTRON_RUN_AS_NODE, undefined);
  assert.equal(env.SystemRoot, "C:\\Windows");
  assert.ok(env.PATH.startsWith(`${profile.runtimeRoot}${path.delimiter}`));
  assert.equal(env.REVOICE_FFMPEG_PATH, profile.ffmpegPath);
  fs.rmSync(home, { recursive: true, force: true });
});

test("runtime validation reports every missing local file with an actionable path", () => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "revoice-desktop-files-"));
  const profile = resolveProfile({
    isPackaged: true,
    resourcesPath: path.join(home, "resources"),
    repoRoot: home,
    env: { REVOICE_DESKTOP_HOME: home },
    localAppData: home,
  });
  const missing = validateRuntimeFiles(profile);
  assert.equal(missing.length, 6);
  assert.ok(missing.some((line) => line.startsWith("Python:")));
  assert.ok(missing.some((line) => line.startsWith("Backend:")));
  assert.ok(missing.some((line) => line.startsWith("Frontend:")));
  assert.ok(missing.some((line) => line.startsWith("Whisper model:")));
  assert.ok(missing.some((line) => line.startsWith("Qwen3-TTS model:")));
  assert.ok(missing.some((line) => line.startsWith("ffmpeg:")));
  fs.rmSync(home, { recursive: true, force: true });
});

test("doctor output parser accepts prefixed logs and controllers never reuse tokens", () => {
  const report = parseDoctorReport('startup note\n{"ok":true,"checks":[{"name":"gpu_cuda","ok":true}]}\nfooter');
  assert.deepEqual(report, { ok: true, checks: [{ name: "gpu_cuda", ok: true }] });
  assert.throws(() => parseDoctorReport("no report"), /JSON/);
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "revoice-desktop-token-"));
  const profile = resolveProfile({
    isPackaged: false,
    resourcesPath: "",
    repoRoot: home,
    env: { REVOICE_DESKTOP_HOME: home },
    localAppData: home,
  });
  const first = new BackendController(profile);
  const second = new BackendController(profile);
  assert.match(first.token, /^[a-f0-9]{64}$/);
  assert.notEqual(first.token, second.token);
  fs.rmSync(home, { recursive: true, force: true });
});
