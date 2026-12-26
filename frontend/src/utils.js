export function esc(value) {
  if (value === null || value === undefined) return "";
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function numeric(value, fallback = 0) {
  const number = Number(value);
  return Number.isFinite(number) ? number : fallback;
}

export function formatTime(ms) {
  const total = Math.max(0, Math.round(numeric(ms)));
  const hours = Math.floor(total / 3600000);
  const minutes = Math.floor((total % 3600000) / 60000);
  const seconds = Math.floor((total % 60000) / 1000);
  const millis = total % 1000;
  const msPart = String(millis).padStart(3, "0");
  if (hours > 0) {
    return `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}.${msPart}`;
  }
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}.${msPart}`;
}

export function formatDuration(ms) {
  const seconds = Math.max(0, numeric(ms)) / 1000;
  if (seconds < 10) return `${seconds.toFixed(2)}s`;
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const minutes = Math.floor(seconds / 60);
  const rest = Math.round(seconds % 60);
  return `${minutes}m ${String(rest).padStart(2, "0")}s`;
}

export function formatSeconds(ms) {
  return `${(Math.max(0, numeric(ms)) / 1000).toFixed(2)}`;
}

export function formatBytes(bytes) {
  let value = Math.max(0, numeric(bytes));
  const units = ["B", "KB", "MB", "GB", "TB"];
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  const digits = index === 0 ? 0 : value >= 100 ? 0 : value >= 10 ? 1 : 2;
  return `${value.toFixed(digits)} ${units[index]}`;
}

export function formatDate(value, locale = "zh-CN") {
  if (!value) return "—";
  const date = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  try {
    return new Intl.DateTimeFormat(locale, {
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    }).format(date);
  } catch {
    return date.toISOString();
  }
}

export function formatPercent(value) {
  const ratio = numeric(value);
  if (ratio >= 0 && ratio <= 1) return `${Math.round(ratio * 100)}%`;
  return `${Math.round(ratio)}%`;
}

export function clamp(value, min, max) {
  const number = numeric(value, min);
  return Math.min(max, Math.max(min, number));
}

export function toNumber(value, fallback = 0) {
  return numeric(value, fallback);
}

export function truthy(value) {
  return value === true || value === "true" || value === 1 || value === "1";
}

export function shortId(value, length = 8) {
  const text = value === null || value === undefined ? "" : String(value);
  return text.length > length ? `${text.slice(0, length)}…` : text;
}

export function uniqueBy(items, keyFn) {
  const seen = new Set();
  const result = [];
  for (const item of items || []) {
    const key = keyFn(item);
    if (seen.has(key)) continue;
    seen.add(key);
    result.push(item);
  }
  return result;
}

export function parseJsonObject(text, fallback = null) {
  if (text === null || text === undefined || String(text).trim() === "") return fallback;
  try {
    const parsed = JSON.parse(text);
    if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) return parsed;
    return fallback;
  } catch {
    return fallback;
  }
}
