"use strict";

const { spawn, spawnSync } = require("node:child_process");
const { EventEmitter } = require("node:events");
const crypto = require("node:crypto");
const fs = require("node:fs");
const http = require("node:http");
const net = require("node:net");
const path = require("node:path");
const {
  ensureProfileDirectories,
  validateRuntimeFiles,
  buildBackendEnvironment,
} = require("./profile.cjs");

const COOKIE_NAME = "revoice_desktop_session";

class BackendStartupError extends Error {
  constructor(code, detail, logTail = "") {
    super(detail);
    this.name = "BackendStartupError";
    this.code = code;
    this.detail = detail;
    this.logTail = logTail;
  }
}

function delay(milliseconds) {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

function getFreePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}

function requestJson(port, urlPath, token, { timeout = 4000 } = {}) {
  return new Promise((resolve, reject) => {
    const request = http.request(
      {
        host: "127.0.0.1",
        port,
        path: urlPath,
        method: "GET",
        headers: {
          Accept: "application/json",
          Cookie: `${COOKIE_NAME}=${token}`,
        },
      },
      (response) => {
        const chunks = [];
        response.on("data", (chunk) => chunks.push(chunk));
        response.on("end", () => {
          const text = Buffer.concat(chunks).toString("utf8");
          let body = null;
          try {
            body = JSON.parse(text);
          } catch {
            body = text;
          }
          resolve({ status: response.statusCode, body });
        });
      },
    );
    request.setTimeout(timeout, () => request.destroy(new Error("Request timed out")));
    request.once("error", reject);
    request.end();
  });
}

function parseDoctorReport(output) {
  const text = String(output || "");
  const start = text.indexOf("{");
  const end = text.lastIndexOf("}");
  if (start < 0 || end < start) throw new Error("Doctor did not return a JSON report");
  return JSON.parse(text.slice(start, end + 1));
}

class BackendController extends EventEmitter {
  constructor(profile) {
    super();
    this.profile = profile;
    this.token = crypto.randomBytes(32).toString("hex");
    this.port = 0;
    this.child = null;
    this.logStream = null;
    this.stopping = false;
    this.doctorReport = null;
    this.lastExit = null;
  }

  get origin() {
    if (!this.port) throw new Error("Backend is not running");
    return `http://127.0.0.1:${this.port}`;
  }

  getBackendEnvironment() {
    return buildBackendEnvironment(this.profile, this.token);
  }

  readLogTail(maxLines = 45, maxChars = 7000) {
    try {
      if (!fs.existsSync(this.profile.backendLog)) return "";
      const size = fs.statSync(this.profile.backendLog).size;
      const length = Math.min(size, 96 * 1024);
      const handle = fs.openSync(this.profile.backendLog, "r");
      const buffer = Buffer.alloc(length);
      try {
        fs.readSync(handle, buffer, 0, length, size - length);
      } finally {
        fs.closeSync(handle);
      }
      const lines = buffer.toString("utf8").split(/\r?\n/).slice(-maxLines);
      return lines.join("\n").slice(-maxChars).trim();
    } catch {
      return "";
    }
  }

  async runPreflight() {
    if (this.profile.skipPreflight) return null;
    let output = "";
    let errorOutput = "";
    try {
      await new Promise((resolve, reject) => {
        const child = spawn(
          this.profile.pythonExe,
          ["-m", "revoice_lite", "doctor", "--json"],
          {
            cwd: this.profile.home,
            env: this.getBackendEnvironment(),
            windowsHide: true,
            stdio: ["ignore", "pipe", "pipe"],
          },
        );
        let settled = false;
        const finish = (error) => {
          if (settled) return;
          settled = true;
          clearTimeout(timer);
          if (error) reject(error);
          else resolve();
        };
        const timer = setTimeout(() => {
          try {
            spawnSync("taskkill", ["/PID", String(child.pid), "/T", "/F"], { windowsHide: true, stdio: "ignore" });
          } catch {
            // The timeout error below is the useful diagnostic.
          }
          finish(new Error("Preflight timed out after 180 seconds"));
        }, 180000);
        child.stdout.on("data", (chunk) => {
          if (output.length < 4 * 1024 * 1024) output += chunk.toString("utf8");
        });
        child.stderr.on("data", (chunk) => {
          if (errorOutput.length < 128 * 1024) errorOutput += chunk.toString("utf8");
        });
        child.once("error", (error) => finish(error));
        child.once("exit", (code) => {
          if (code === 0) finish();
          else finish(new Error(`Doctor exited with code ${code}: ${errorOutput.trim() || output.trim().slice(-600)}`));
        });
      });
    } catch (error) {
      throw new BackendStartupError(
        "PREFLIGHT_PROCESS",
        `无法运行本地引擎自检：${error.message}`,
        this.readLogTail(),
      );
    }

    let report;
    try {
      report = parseDoctorReport(output);
    } catch (error) {
      throw new BackendStartupError("PREFLIGHT_REPORT", `本地引擎自检结果无法解析：${error.message}`, output.slice(-2000));
    }
    this.doctorReport = report;
    const failed = (report.checks || []).filter((check) => check.required && !check.ok);
    if (!report.ok || failed.length) {
      const names = new Set(failed.map((check) => check.name));
      const messages = failed.map((check) => `${check.name}: ${check.detail}`);
      let code = "PREFLIGHT_FAILED";
      if (["gpu_cuda", "engine_mode"].some((name) => names.has(name)) && names.has("gpu_cuda")) code = "GPU_UNAVAILABLE";
      if (names.has("whisper_model") || names.has("qwen_tts_model")) code = "MODEL_INVALID";
      if (names.has("data_dir_writable") || names.has("database")) code = "DATA_NOT_WRITABLE";
      throw new BackendStartupError(code, messages.join("\n") || "本地引擎未通过启动自检", "");
    }
    return report;
  }

  async start({ readyTimeoutMs = 180000 } = {}) {
    if (this.child) return { origin: this.origin };
    this.stopping = false;
    this.lastExit = null;
    this.doctorReport = null;
    ensureProfileDirectories(this.profile);
    const missing = validateRuntimeFiles(this.profile);
    if (missing.length) {
      throw new BackendStartupError("MISSING_FILES", `缺少本地运行文件：\n${missing.join("\n")}`);
    }

    await this.runPreflight();
    this.port = await getFreePort();
    this.logStream = fs.createWriteStream(this.profile.backendLog, { flags: "a" });
    this.logStream.write(`\n[${new Date().toISOString()}] Starting Revoice Lite local backend on ${this.origin}\n`);
    const child = spawn(
      this.profile.pythonExe,
      ["-m", "revoice_lite", "serve", "--host", "127.0.0.1", "--port", String(this.port)],
      {
        cwd: this.profile.home,
        env: this.getBackendEnvironment(),
        windowsHide: true,
        stdio: ["pipe", "pipe", "pipe"],
      },
    );
    this.child = child;
    child.stdout.on("data", (chunk) => {
      this.logStream?.write(chunk);
      this.emit("log", String(chunk).slice(-2000));
    });
    child.stderr.on("data", (chunk) => {
      this.logStream?.write(chunk);
      this.emit("log", String(chunk).slice(-2000));
    });
    child.stdin.on("error", () => {
      // A short-lived preflight or startup failure may close the pipe before we write.
    });
    child.once("error", (error) => {
      this.lastExit = { code: null, signal: null, error: error.message };
      this.emit("exit", this.lastExit);
    });
    child.once("exit", (code, signal) => {
      if (this.child === child) this.child = null;
      this.lastExit = { code, signal };
      this.logStream?.end();
      this.logStream = null;
      this.emit("exit", this.lastExit);
    });

    const startedAt = Date.now();
    while (Date.now() - startedAt < readyTimeoutMs) {
      if (!this.child || this.lastExit) {
        const suffix = this.lastExit?.error ? ` (${this.lastExit.error})` : "";
        throw new BackendStartupError(
          "BACKEND_EXITED",
          `本地服务在就绪前退出${suffix}`,
          this.readLogTail(),
        );
      }
      try {
        const health = await requestJson(this.port, "/api/health", this.token, { timeout: 2500 });
        if (health.status === 200 && health.body?.status === "ok" && health.body?.desktop_mode === true) {
          return { origin: this.origin, health: health.body };
        }
      } catch {
        // The listener is not ready yet; keep polling until the deadline.
      }
      await delay(300);
    }
    await this.stop();
    throw new BackendStartupError("BACKEND_TIMEOUT", "本地服务启动超时", this.readLogTail());
  }

  async requestJson(urlPath, options) {
    return requestJson(this.port, urlPath, this.token, options);
  }

  async health() {
    if (!this.child) return null;
    try {
      const response = await requestJson(this.port, "/api/health", this.token, { timeout: 1800 });
      return response.status === 200 ? response.body : null;
    } catch {
      return null;
    }
  }

  async getActiveTaskCount() {
    if (!this.child) return 0;
    try {
      const response = await requestJson(this.port, "/api/tasks", this.token, { timeout: 1800 });
      const tasks = Array.isArray(response.body) ? response.body : response.body?.items || response.body?.tasks || [];
      return tasks.filter((task) => ["queued", "running", "pending", "cancelling"].includes(String(task.status || "").toLowerCase())).length;
    } catch {
      return 0;
    }
  }

  async stop(graceMs = 7000) {
    const child = this.child;
    this.stopping = true;
    if (!child || child.exitCode !== null) {
      this.child = null;
      this.logStream?.end();
      this.logStream = null;
      return;
    }
    let exited = false;
    let resolveExit;
    const exitPromise = new Promise((resolve) => {
      resolveExit = resolve;
    });
    child.once("exit", () => {
      exited = true;
      resolveExit();
    });
    try {
      child.stdin.end();
    } catch {
      // Fall through to the bounded wait and process-tree fallback.
    }
    await Promise.race([exitPromise, delay(graceMs)]);
    if (!exited) {
      try {
        spawnSync("taskkill", ["/PID", String(child.pid), "/T", "/F"], {
          windowsHide: true,
          stdio: "ignore",
          timeout: 10000,
        });
      } catch {
        // Process cleanup is best-effort during application shutdown.
      }
      await Promise.race([exitPromise, delay(1500)]);
    }
    if (this.child === child) this.child = null;
    this.logStream?.end();
    this.logStream = null;
  }
}

module.exports = {
  BackendController,
  BackendStartupError,
  COOKIE_NAME,
  getFreePort,
  parseDoctorReport,
  requestJson,
};
