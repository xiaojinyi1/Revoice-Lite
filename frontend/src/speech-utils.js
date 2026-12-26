export const SPEECH_PREVIEW_CHARS = 200;

export function speechCharCount(text) {
  return Array.from(String(text ?? "")).length;
}

export function speechFormState({ voiceId = "", text = "", maxChars = 10000, busy = false } = {}) {
  const chars = speechCharCount(text);
  const empty = String(text ?? "").trim().length === 0;
  const overLimit = chars > maxChars;
  const canSubmit = !busy && Boolean(voiceId) && !empty && !overLimit;
  return { chars, empty, overLimit, canSubmit };
}

export function speechHistoryPreview(text, maxChars = SPEECH_PREVIEW_CHARS) {
  const source = String(text ?? "");
  const points = Array.from(source);
  const truncated = points.length > maxChars;
  return {
    preview: truncated ? `${points.slice(0, maxChars).join("")}…` : source,
    truncated,
  };
}
