import en from "./locales/en.js";
import zhCN from "./locales/zh-CN.js";
import ja from "./locales/ja.js";

export const DEFAULT_LOCALE = "zh-CN";
export const FALLBACK_LOCALE = "en";
export const SUPPORTED_LOCALES = ["zh-CN", "en", "ja"];
export const LOCALES = {
  "zh-CN": zhCN,
  en,
  ja,
};
export const LANGUAGE_STORAGE_KEY = "revoice.uiLanguage";

let currentLocale = DEFAULT_LOCALE;

export function isSupportedLocale(locale) {
  return typeof locale === "string" && SUPPORTED_LOCALES.includes(locale);
}

export function getLanguage() {
  return currentLocale;
}

export function normalizeLocale(locale, fallback = DEFAULT_LOCALE) {
  return isSupportedLocale(locale) ? locale : fallback;
}

function readStoredLocale() {
  try {
    if (typeof localStorage === "undefined") return null;
    return localStorage.getItem(LANGUAGE_STORAGE_KEY);
  } catch {
    return null;
  }
}

function writeStoredLocale(locale) {
  try {
    if (typeof localStorage === "undefined") return;
    localStorage.setItem(LANGUAGE_STORAGE_KEY, locale);
  } catch {
    // Storage can be unavailable in private modes; the backend still remembers.
  }
}

export function initI18n(locale) {
  const chosen = isSupportedLocale(locale) ? locale : normalizeLocale(readStoredLocale());
  currentLocale = chosen;
  applyDocumentLanguage();
  return currentLocale;
}

export function setLanguage(locale, { persist = true } = {}) {
  if (!isSupportedLocale(locale)) {
    throw new Error(`Unsupported locale: ${locale}`);
  }
  currentLocale = locale;
  if (persist) writeStoredLocale(locale);
  applyDocumentLanguage();
  return currentLocale;
}

function applyDocumentLanguage() {
  if (typeof document !== "undefined" && document.documentElement) {
    document.documentElement.lang = currentLocale;
  }
}

export function hasTranslation(locale, key) {
  const table = LOCALES[locale];
  return Boolean(table && Object.prototype.hasOwnProperty.call(table, key));
}

function interpolate(template, vars) {
  if (!vars) return template;
  return template.replace(/\{(\w+)\}/g, (match, name) => {
    if (Object.prototype.hasOwnProperty.call(vars, name) && vars[name] !== undefined && vars[name] !== null) {
      return String(vars[name]);
    }
    return match;
  });
}

export function lookup(key, lang = currentLocale) {
  const order = [normalizeLocale(lang), FALLBACK_LOCALE, DEFAULT_LOCALE];
  for (const locale of order) {
    if (hasTranslation(locale, key)) return LOCALES[locale][key];
  }
  return null;
}

export function t(key, vars = undefined, lang = currentLocale) {
  const value = lookup(key, lang);
  if (value === null) return key;
  return interpolate(value, vars);
}

export function localizeError(error, lang = currentLocale) {
  const code = error && typeof error === "object" ? error.code : undefined;
  if (code && hasTranslation(normalizeLocale(lang), `errors.${code}`)) {
    return t(`errors.${code}`, undefined, lang);
  }
  if (code && hasTranslation(FALLBACK_LOCALE, `errors.${code}`)) {
    return t(`errors.${code}`, undefined, FALLBACK_LOCALE);
  }
  if (error && typeof error === "object" && typeof error.message === "string" && error.message.trim()) {
    return error.message;
  }
  if (typeof error === "string" && error.trim()) return error;
  return t("errors.UNKNOWN", undefined, lang);
}

export function validateLocales() {
  const issues = [];
  const base = LOCALES[FALLBACK_LOCALE];
  const baseKeys = new Set(Object.keys(base));
  for (const locale of SUPPORTED_LOCALES) {
    const table = LOCALES[locale];
    if (!table || typeof table !== "object") {
      issues.push(`${locale}: locale table is missing`);
      continue;
    }
    const keys = new Set(Object.keys(table));
    for (const key of baseKeys) {
      if (!keys.has(key)) issues.push(`${locale}: missing key "${key}"`);
    }
    for (const key of keys) {
      if (!baseKeys.has(key)) issues.push(`${locale}: extra key "${key}"`);
      if (typeof table[key] !== "string" || !table[key].trim()) {
        issues.push(`${locale}: empty translation for "${key}"`);
      }
    }
  }
  return issues;
}
