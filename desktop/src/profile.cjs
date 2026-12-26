"use strict";

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const WHISPER_DIRECTORY = "faster-whisper-small";
const QWEN_DIRECTORY = "Qwen3-TTS-12Hz-0.6B-Base";

function resolveProfile({
  isPackaged,
  resourcesPath,
  repoRoot,
  env = process.env,
  localAppData = env.LOCALAPPDATA || path.join(os.homedir(), "AppData", "Local"),
}) {
  const packaged = Boolean(isPackaged);
  const home = env.REVOICE_DESKTOP_HOME
    ? path.resolve(env.REVOICE_DESKTOP_HOME)
    : path.join(localAppData, "RevoiceLite");
  let appRoot;
  let resourceRoot;
  let runtimeRoot;
  let pythonExe;
  let defaultFfmpeg;

  if (packaged) {
    resourceRoot = resourcesPath;
    appRoot = env.REVOICE_DESKTOP_APP_ROOT
      ? path.resolve(env.REVOICE_DESKTOP_APP_ROOT)
      : path.join(resourceRoot, "backend", "app");
    const backend = path.join(resourceRoot, "backend");
    runtimeRoot = path.join(backend, "python");
    pythonExe = path.join(runtimeRoot, "python.exe");
    defaultFfmpeg = path.join(backend, "bin", "ffmpeg.exe");
  } else {
    appRoot = path.resolve(repoRoot);
    resourceRoot = appRoot;
    runtimeRoot = env.REVOICE_DESKTOP_RUNTIME_ROOT
      ? path.resolve(env.REVOICE_DESKTOP_RUNTIME_ROOT)
      : path.join(home, "venv");
    pythonExe = env.REVOICE_DESKTOP_PYTHON
      ? path.resolve(env.REVOICE_DESKTOP_PYTHON)
      : path.join(runtimeRoot, "Scripts", "python.exe");
    defaultFfmpeg = env.REVOICE_FFMPEG_PATH ? path.resolve(env.REVOICE_FFMPEG_PATH) : "";
  }

  const srcRoot = path.join(appRoot, "src");
  const dataDir = path.resolve(env.REVOICE_DATA_DIR || (packaged ? path.join(home, "data") : path.join(appRoot, "data")));
  const modelsDir = path.resolve(
    env.REVOICE_MODELS_DIR || (packaged ? path.join(resourceRoot, "backend", "models") : path.join(appRoot, "data", "models")),
  );
  const desktopDir = path.resolve(env.REVOICE_DESKTOP_USER_DATA || path.join(home, packaged ? "desktop" : "desktop-dev"));
  const logsDir = path.resolve(env.REVOICE_DESKTOP_LOGS || path.join(home, packaged ? "logs" : "logs-dev"));
  const cacheDir = path.resolve(env.REVOICE_DESKTOP_CACHE || path.join(home, "cache"));

  return {
    packaged,
    mode: packaged ? "packaged" : "development",
    home,
    appRoot,
    srcRoot,
    resourceRoot,
    runtimeRoot,
    pythonExe,
    dataDir,
    modelsDir,
    whisperModelDir: path.join(modelsDir, WHISPER_DIRECTORY),
    qwenModelDir: path.join(modelsDir, QWEN_DIRECTORY),
    ffmpegPath: defaultFfmpeg,
    desktopDir,
    logsDir,
    cacheDir,
    stateFile: path.join(desktopDir, "desktop-state.json"),
    desktopLog: path.join(logsDir, "desktop.log"),
    backendLog: path.join(logsDir, "backend.log"),
    whisperDevice: env.REVOICE_WHISPER_DEVICE || "cuda",
    whisperComputeType: env.REVOICE_WHISPER_COMPUTE_TYPE || "float16",
    skipPreflight: env.REVOICE_DESKTOP_SKIP_PREFLIGHT === "1",
    testMode: env.REVOICE_DESKTOP_TEST === "1",
    testSaveDir: env.REVOICE_DESKTOP_TEST_SAVE_DIR ? path.resolve(env.REVOICE_DESKTOP_TEST_SAVE_DIR) : "",
    testCdpPort: env.REVOICE_DESKTOP_TEST_CDP_PORT || "",
  };
}

function ensureProfileDirectories(profile) {
  for (const directory of [
    profile.home,
    profile.dataDir,
    profile.desktopDir,
    profile.logsDir,
    profile.cacheDir,
  ]) {
    fs.mkdirSync(directory, { recursive: true });
  }
}

function validateRuntimeFiles(profile) {
  const missing = [];
  const requireFile = (file, label) => {
    if (!file || !fs.existsSync(file) || !fs.statSync(file).isFile()) missing.push(`${label}: ${file}`);
  };
  requireFile(profile.pythonExe, "Python");
  requireFile(path.join(profile.srcRoot, "revoice_lite", "cli.py"), "Backend");
  requireFile(path.join(profile.srcRoot, "revoice_lite", "static", "index.html"), "Frontend");
  requireFile(path.join(profile.whisperModelDir, "model.bin"), "Whisper model");
  requireFile(path.join(profile.qwenModelDir, "model.safetensors"), "Qwen3-TTS model");
  if (profile.packaged) requireFile(profile.ffmpegPath, "ffmpeg");
  return missing;
}

function buildBackendEnvironment(profile, token, baseEnv = process.env) {
  const env = {};
  for (const [key, value] of Object.entries(baseEnv)) {
    const upper = key.toUpperCase();
    if (upper.startsWith("REVOICE_")) continue;
    if (["PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "NODE_OPTIONS", "ELECTRON_RUN_AS_NODE"].includes(upper)) continue;
    env[key] = value;
  }
  const cache = profile.cacheDir;
  const pathKey = Object.keys(env).find((key) => key.toUpperCase() === "PATH") || "PATH";
  const runtimePaths = profile.packaged
    ? [profile.runtimeRoot, path.join(profile.runtimeRoot, "Library", "bin"), path.join(profile.runtimeRoot, "DLLs")]
    : [path.join(profile.runtimeRoot, "Scripts")];
  const extraPaths = [...runtimePaths, profile.packaged ? path.dirname(profile.ffmpegPath) : ""].filter(Boolean);
  env[pathKey] = [...extraPaths, env[pathKey] || ""].join(path.delimiter);
  Object.assign(env, {
    PYTHONPATH: profile.srcRoot,
    PYTHONUTF8: "1",
    PYTHONIOENCODING: "utf-8",
    PYTHONUNBUFFERED: "1",
    PYTHONDONTWRITEBYTECODE: "1",
    PYTHONNOUSERSITE: "1",
    REVOICE_PACKAGED: "1",
    REVOICE_DATA_DIR: profile.dataDir,
    REVOICE_MODELS_DIR: profile.modelsDir,
    REVOICE_ENGINE_MODE: "real",
    REVOICE_WORKER_MODE: "inline",
    REVOICE_GPU_CONCURRENCY: "1",
    REVOICE_WHISPER_MODEL: profile.whisperModelDir,
    REVOICE_WHISPER_DEVICE: profile.whisperDevice,
    REVOICE_WHISPER_COMPUTE_TYPE: profile.whisperComputeType,
    REVOICE_QWEN_TTS_MODEL: profile.qwenModelDir,
    REVOICE_DESKTOP_MODE: "1",
    REVOICE_DESKTOP_TOKEN: token,
    HF_HOME: path.join(cache, "huggingface"),
    HUGGINGFACE_HUB_CACHE: path.join(cache, "huggingface", "hub"),
    HF_HUB_OFFLINE: "1",
    TRANSFORMERS_OFFLINE: "1",
    TORCH_HOME: path.join(cache, "torch"),
    NUMBA_CACHE_DIR: path.join(cache, "numba"),
    MPLCONFIGDIR: path.join(cache, "matplotlib"),
    XDG_CACHE_HOME: cache,
    TOKENIZERS_PARALLELISM: "false",
  });
  if (profile.ffmpegPath) env.REVOICE_FFMPEG_PATH = profile.ffmpegPath;
  if (profile.testMode && profile.testSaveDir) env.REVOICE_DESKTOP_TEST_SAVE_DIR = profile.testSaveDir;
  return env;
}

module.exports = {
  WHISPER_DIRECTORY,
  QWEN_DIRECTORY,
  resolveProfile,
  ensureProfileDirectories,
  validateRuntimeFiles,
  buildBackendEnvironment,
};
