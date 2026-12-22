import type { Turn } from "../types";

export type TaskVerification = { tool?: string; success: boolean; detail?: string };

export type TaskSummary = {
  actions: number;
  observations: number;
  errors: number;
  approvals: number;
  pendingAuth: number;
  verification: TaskVerification[];
  deliverables: string[];
  failed: boolean;
};

/** Facts derived only from what actually happened in a turn (no synthetic phases). */
export function summarizeTurn(turn?: Turn): TaskSummary {
  const steps = turn?.steps || [];
  const actions = steps.filter((s) => s.kind === "action").length;
  const observations = steps.filter((s) => s.kind === "observation").length;
  const errors = steps.filter((s) => s.kind === "error").length;
  const allAuth = turn?.authorizations?.length
    ? turn.authorizations
    : turn?.authorization
      ? [turn.authorization]
      : [];
  const pendingAuth = allAuth.filter((a) => a.status === "pending").length;
  const verification = turn?.verification || [];
  const deliverables = turn?.deliverables || [];
  const failed = turn?.phase === "failed" || errors > 0;
  return {
    actions,
    observations,
    errors,
    approvals: allAuth.length,
    pendingAuth,
    verification,
    deliverables,
    failed,
  };
}

/**
 * A plain Q&A (no tools, no approvals, no verification, no deliverables) has no
 * elapsed/activity line. Only real activity — or explicitly active task phases
 * — earns the WorkBuddy-style "已处理 12s" inline meta.
 */
export function hasTaskActivity(turn?: Turn): boolean {
  if (!turn || turn.role !== "assistant") return false;
  const s = summarizeTurn(turn);
  if (s.actions || s.observations || s.approvals || s.verification.length || s.deliverables.length || s.failed) {
    return true;
  }
  return Boolean(
    turn.phase &&
      ["understanding", "planning", "executing", "verifying", "delivering", "authorization", "waiting", "paused", "budget_exceeded", "cancelled"].includes(turn.phase),
  );
}

export function formatTaskDuration(ms: number): string {
  const sec = Math.max(1, Math.round(ms / 1000));
  if (sec < 60) return `${sec}s`;
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return s ? `${m}m${s}s` : `${m}m`;
}

/** Start of the run when timestamps exist (first phase timestamp, else turn.ts). */
export function turnStartMs(turn?: Turn): number | null {
  const stamp = turn?.phaseHistory?.[0]?.at || turn?.ts;
  if (!stamp) return null;
  const ms = Date.parse(stamp);
  return Number.isFinite(ms) ? ms : null;
}

/** Elapsed time from phase-history timestamps for a finished turn. */
export function turnDuration(turn?: Turn): string {
  const hist = turn?.phaseHistory || [];
  if (hist.length < 2) return "";
  const start = Date.parse(hist[0].at);
  const end = Date.parse(hist[hist.length - 1].at);
  if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) return "";
  return formatTaskDuration(end - start);
}

/** WorkBuddy-style live activity line under the assistant's tool stream. */
export function liveActivityCopy(turn?: Turn): string {
  if (!turn?.streaming) return "";
  if (turn.content) return "正在组织回答…";
  const steps = turn.steps || [];
  const lastAction = [...steps].reverse().find((s) => s.kind === "action");
  const tool = lastAction?.tool || "";
  if (/web_search|search/i.test(tool)) return "正在检索资料…";
  if (/make_pptx|make_docx|make_xlsx|document|file/i.test(tool)) return "正在整理文件…";
  if (/code|exec|terminal|shell|bash/i.test(tool)) return "正在执行命令…";
  switch (turn.phase) {
    case "understanding":
      return "正在理解任务…";
    case "planning":
      return "正在规划步骤…";
    case "authorization":
    case "waiting":
      return "等待你确认…";
    case "verifying":
      return "正在核对结果…";
    case "delivering":
      return "正在整理交付物…";
    case "executing":
      return "正在执行操作…";
    default:
      return "正在处理任务…";
  }
}
