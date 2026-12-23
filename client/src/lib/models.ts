import type { StringKey } from "../i18n/strings";

/**
 * Lightweight, name-based capability hints for the model picker. These are
 * heuristics derived from the model id (no fabricated context sizes); they
 * help users tell fast/cheap models from reasoning or long-context ones.
 */
export function modelCapabilityKeys(model: string): StringKey[] {
  const m = (model || "").toLowerCase();
  const keys: StringKey[] = [];
  if (/flash|mini|nano|turbo|haiku|lite|fast/.test(m)) keys.push("model.cap.fast");
  if (/pro|opus|max|sonnet|reason|thinking|r1|k3|v4/.test(m) && !/mini|nano|lite/.test(m)) {
    keys.push("model.cap.reasoning");
  }
  if (/long|kimi|qwen-long|128k|200k|1m/.test(m)) keys.push("model.cap.long");
  if (keys.length === 0) keys.push("model.cap.general");
  return keys;
}
