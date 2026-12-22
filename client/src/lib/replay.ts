import type { SessionRunRecord, Step, TaskPhase, Turn } from "../types";
import { uuid } from "./id";

export const RUN_STATUS_PHASE: Record<string, TaskPhase> = {
  queued: "understanding",
  running: "executing",
  waiting_approval: "authorization",
  paused: "paused",
  cancelling: "cancelled",
  cancelled: "cancelled",
  succeeded: "completed",
  failed: "failed",
  budget_exceeded: "budget_exceeded",
  unknown: "unknown",
};

export type ReplayAuthorization = NonNullable<Turn["authorization"]>;

export function replayApprovalStatus(
  run: SessionRunRecord,
  approval: SessionRunRecord["approvals"][number]
): ReplayAuthorization["status"] {
  const decision = approval.decision || "";
  if (decision === "allowed_once" || decision.startsWith("allowed")) return "approved";
  if (decision === "denied") return "denied";
  if (decision === "expired") return "expired";
  if (decision === "unavailable") return "needs_review";
  return run.status === "waiting_approval" ? "pending" : "needs_review";
}

/** Rebuild Turn[] from canonical run records so history replays tools, approvals and phases. */
export function turnsFromRuns(runs: SessionRunRecord[]): Turn[] {
  const out: Turn[] = [];
  for (const run of runs) {
    const createdIso = run.created_at ? new Date(run.created_at * 1000).toISOString() : undefined;
    if (run.task) {
      out.push({ id: uuid(), role: "user", content: run.task, steps: [], ts: createdIso });
    }
    const steps: Step[] = [];
    for (const tool of run.tools || []) {
      steps.push({ kind: "action", tool: tool.tool_name, args: tool.arguments || null });
      switch (tool.status) {
        case "succeeded":
          steps.push({ kind: "observation", text: tool.result_preview || "ok" });
          break;
        case "failed":
          steps.push({ kind: "error", text: tool.error || "工具执行失败" });
          break;
        case "unknown":
          steps.push({ kind: "error", text: tool.error || "执行结果未知，需核查" });
          break;
        case "denied":
          steps.push({
            kind: "observation",
            text:
              tool.error === "expired"
                ? "approval_expired"
                : tool.error === "unavailable"
                ? "approval_unavailable"
                : "user_denied",
          });
          break;
        case "waiting_approval":
          steps.push({ kind: "observation", text: "等待授权" });
          break;
        case "executing":
        case "proposed":
        case "ready":
          steps.push({ kind: "observation", text: tool.status === "executing" ? "执行中…" : "未执行" });
          break;
        case "cancelled":
          steps.push({ kind: "error", text: "已取消" });
          break;
        default:
          steps.push({ kind: "observation", text: tool.status || "" });
      }
    }
    let errorText = run.error || "";
    if (!errorText && run.status === "cancelled") errorText = run.termination_reason || "任务已取消";
    if (!errorText && run.status === "budget_exceeded") errorText = "预算已耗尽，任务已暂停";
    if (!errorText && run.status === "failed") errorText = "任务失败";
    if (errorText) steps.push({ kind: "error", text: errorText });

    const authorizations: ReplayAuthorization[] = (run.approvals || []).map((approval) => {
      const status = replayApprovalStatus(run, approval);
      return {
        tool: approval.tool_name,
        arguments: approval.arguments || null,
        status,
        scope: approval.scope === "project" ? "project" : "once",
        reason: status === "pending" ? "此操作需要你的授权" : undefined,
        request_id: approval.request_id,
        run_id: run.run_id,
      };
    });

    const finishedIso = run.finished_at
      ? new Date(run.finished_at * 1000).toISOString()
      : run.updated_at
      ? new Date(run.updated_at * 1000).toISOString()
      : undefined;
    const deliverableNames = (run.deliverables || [])
      .map((d) => (typeof d === "string" ? d : d.name || d.title || ""))
      .filter(Boolean);
    out.push({
      id: uuid(),
      role: "assistant",
      content: run.answer || "",
      deliverables: deliverableNames.length ? deliverableNames : undefined,
      steps,
      ts: finishedIso || createdIso,
      phase: RUN_STATUS_PHASE[run.status] || "unknown",
      plan: run.plan ?? undefined,
      quality: run.quality_report ?? undefined,
      executionReport: run.execution_report ?? undefined,
      phaseHistory: (run.phase_history || []).map((item) => ({
        phase: (item.phase as TaskPhase) || "unknown",
        detail: item.detail,
        at: item.at || finishedIso || new Date().toISOString(),
      })),
      authorizations: authorizations.length ? authorizations : undefined,
    });
  }
  return out;
}
