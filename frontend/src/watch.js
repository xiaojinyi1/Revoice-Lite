import { api } from "./api.js";

export const TERMINAL_TASK_STATUSES = new Set(["succeeded", "failed", "cancelled", "interrupted"]);

export function isTerminalTask(task) {
  return Boolean(task && TERMINAL_TASK_STATUSES.has(task.status));
}

/**
 * Poll a background task until it reaches a terminal state.
 * Returns a stop function that must be called when the page unmounts.
 */
export function watchTask(taskId, { onDone, onError, intervalMs = 1000 } = {}) {
  let stopped = false;
  let timer = null;

  async function tick() {
    if (stopped) return;
    try {
      const task = await api.getTask(taskId);
      if (stopped) return;
      if (isTerminalTask(task)) {
        if (typeof onDone === "function") {
          try {
            await onDone(task);
          } catch (error) {
            if (typeof onError === "function") onError(error);
          }
        }
        return;
      }
    } catch (error) {
      if (stopped) return;
      if (error?.status === 404 || error?.status === 400) {
        if (typeof onError === "function") onError(error);
        return;
      }
    }
    timer = globalThis.setTimeout(() => void tick(), intervalMs);
  }

  timer = globalThis.setTimeout(() => void tick(), intervalMs);
  return () => {
    stopped = true;
    if (timer) globalThis.clearTimeout(timer);
  };
}
