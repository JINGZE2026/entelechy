import { describe, expect, it } from "vitest";
import { formatTaskDuration, hasTaskActivity, liveActivityCopy, summarizeTurn, turnDuration, turnStartMs } from "./taskSummary";
import type { Turn } from "../types";

const step = (over: Record<string, unknown>) => over as unknown as Turn["steps"][number];
const turn = (over: Partial<Turn> = {}): Turn => ({
  id: "t1",
  role: "assistant",
  content: "hello",
  steps: [],
  ...over,
});

describe("taskSummary", () => {
  it("keeps plain Q&A free of task meta lines", () => {
    const plain = turn({ phase: "completed" });
    expect(hasTaskActivity(plain)).toBe(false);
    expect(hasTaskActivity(turn({ phase: "completed", steps: [step({ kind: "thought", text: "thinking" })] }))).toBe(false);
  });

  it("counts real tool activity for the inline elapsed line", () => {
    const active = turn({
      phase: "completed",
      steps: [step({ kind: "action", tool: "web_search" }), step({ kind: "observation", text: "3 results" })],
    });
    expect(hasTaskActivity(active)).toBe(true);
    const facts = summarizeTurn(active);
    expect(facts.actions).toBe(1);
    expect(facts.observations).toBe(1);
  });

  it("keeps pending approvals as real task activity", () => {
    const waiting = turn({
      phase: "waiting",
      authorization: { tool: "export_pptx", status: "pending" } as NonNullable<Turn["authorization"]>,
    });
    expect(hasTaskActivity(waiting)).toBe(true);
    expect(summarizeTurn(waiting).pendingAuth).toBe(1);
  });

  it("derives duration and start time from phase history only when timestamps exist", () => {
    expect(formatTaskDuration(18_200)).toBe("18s");
    expect(formatTaskDuration(75_000)).toBe("1m15s");
    expect(turnDuration(turn({ phase: "completed" }))).toBe("");
    const timed = turn({
      phase: "completed",
      phaseHistory: [
        { phase: "understanding", at: "2026-12-21T10:00:00.000Z" },
        { phase: "completed", at: "2026-12-21T10:00:18.000Z" },
      ],
    });
    expect(turnDuration(timed)).toBe("18s");
    expect(turnStartMs(timed)).toBe(Date.parse("2026-12-21T10:00:00.000Z"));
  });

  it("shows a WorkBuddy-style live activity line only while streaming", () => {
    expect(liveActivityCopy(turn({ phase: "completed" }))).toBe("");
    expect(
      liveActivityCopy(
        turn({ streaming: true, phase: "executing", content: "", steps: [step({ kind: "action", tool: "web_search" })] }),
      ),
    ).toBe("正在检索资料…");
    expect(liveActivityCopy(turn({ streaming: true, phase: "executing", content: "部分回答" }))).toBe("正在组织回答…");
    expect(liveActivityCopy(turn({ streaming: true, phase: "understanding", content: "" }))).toBe("正在理解任务…");
  });
});
