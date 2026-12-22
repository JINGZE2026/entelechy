import { describe, expect, it } from "vitest";
import { replayApprovalStatus, turnsFromRuns } from "./replay";
import type { SessionRunRecord } from "../types";

function run(overrides: Partial<SessionRunRecord> = {}): SessionRunRecord {
  return {
    run_id: "run_1",
    session_id: "sess_1",
    status: "succeeded",
    task: "分析报告",
    answer: "最终答案",
    created_at: 1797500000,
    finished_at: 1797500100,
    phase: "completed",
    phase_history: [
      { phase: "understanding", detail: "正在理解任务", at: "2026-12-18T09:00:00+08:00" },
      { phase: "completed", detail: "任务已完成", at: "2026-12-18T09:01:40+08:00" },
    ],
    tools: [],
    approvals: [],
    ...overrides,
  };
}

describe("turnsFromRuns", () => {
  it("rebuilds user task, tool steps, phases and answer", () => {
    const turns = turnsFromRuns([
      run({
        tools: [
          {
            invocation_id: "i1",
            tool_name: "file_read",
            arguments: { path: "report.md" },
            status: "succeeded",
            result_preview: '{"lines": 120}',
          },
          {
            invocation_id: "i2",
            tool_name: "file_write",
            arguments: { path: "x.txt" },
            status: "failed",
            error: "permission denied",
          },
        ],
      }),
    ]);
    expect(turns).toHaveLength(2);
    expect(turns[0]).toMatchObject({ role: "user", content: "分析报告" });
    const assistant = turns[1];
    expect(assistant.role).toBe("assistant");
    expect(assistant.content).toBe("最终答案");
    expect(assistant.phase).toBe("completed");
    expect(assistant.phaseHistory).toHaveLength(2);
    expect(assistant.steps.map((s) => s.kind)).toEqual([
      "action",
      "observation",
      "action",
      "error",
    ]);
    expect(assistant.steps[0]).toMatchObject({ tool: "file_read", args: { path: "report.md" } });
    expect(assistant.steps[1]).toMatchObject({ text: '{"lines": 120}' });
    expect(assistant.steps[3]).toMatchObject({ text: "permission denied" });
  });

  it("maps approval decisions to replay authorization states", () => {
    const waiting = run({ status: "waiting_approval" });
    expect(replayApprovalStatus(waiting, { request_id: "a", tool_name: "file_write" })).toBe("pending");
    expect(
      replayApprovalStatus(waiting, { request_id: "a", tool_name: "file_write", decision: "allowed_once" })
    ).toBe("approved");
    expect(
      replayApprovalStatus(waiting, { request_id: "a", tool_name: "file_write", decision: "denied" })
    ).toBe("denied");
    expect(
      replayApprovalStatus(waiting, { request_id: "a", tool_name: "file_write", decision: "expired" })
    ).toBe("expired");
    expect(
      replayApprovalStatus(waiting, { request_id: "a", tool_name: "file_write", decision: "unavailable" })
    ).toBe("needs_review");
    expect(
      replayApprovalStatus(run({ status: "failed" }), { request_id: "a", tool_name: "file_write" })
    ).toBe("needs_review");

    const turns = turnsFromRuns([
      run({
        approvals: [
          { request_id: "apr_1", tool_name: "file_write", arguments: { path: "x" }, decision: "denied", scope: "once" },
          { request_id: "apr_2", tool_name: "artifact_export", decision: "allowed_once", scope: "project" },
        ],
      }),
    ]);
    expect(turns[1].authorizations).toHaveLength(2);
    expect(turns[1].authorizations?.[0]).toMatchObject({ status: "denied", scope: "once" });
    expect(turns[1].authorizations?.[1]).toMatchObject({ status: "approved", scope: "project" });
  });

  it("surfaces run errors and terminal phases", () => {
    const turns = turnsFromRuns([
      run({
        status: "cancelled",
        answer: "",
        termination_reason: "user_cancelled",
        error: null,
        tools: [
          { invocation_id: "i1", tool_name: "file_write", status: "denied", error: "expired" },
        ],
      }),
    ]);
    const assistant = turns[1];
    expect(assistant.phase).toBe("cancelled");
    expect(assistant.steps).toContainEqual({ kind: "observation", text: "approval_expired" });
    expect(assistant.steps).toContainEqual({ kind: "error", text: "user_cancelled" });
  });

  it("carries the execution plan into the assistant turn", () => {
    const plan = {
      task_type: "research",
      goal: "调研并产出带引用的报告",
      milestones: [{ id: "m1", title: "真实检索", status: "done" as const, evidence: "8 个来源" }],
      gaps: [],
    };
    const turns = turnsFromRuns([run({ plan })]);
    expect(turns[1].plan).toEqual(plan);
    expect(turnsFromRuns([run()])[1].plan).toBeUndefined();
  });

  it("carries quality report and execution report into the assistant turn", () => {
    const quality = {
      task_type: "research",
      passed: true,
      score: 1,
      summary: "5/5",
      items: [{ id: "sections", title: "章节完整", passed: true }],
    };
    const report = { task_type: "research", sources: ["https://a.example"], tools: { web_search: 2 } };
    const turns = turnsFromRuns([run({ quality_report: quality, execution_report: report })]);
    expect(turns[1].quality).toEqual(quality);
    expect(turns[1].executionReport).toEqual(report);
    expect(turnsFromRuns([run()])[1].quality).toBeUndefined();
  });
});
