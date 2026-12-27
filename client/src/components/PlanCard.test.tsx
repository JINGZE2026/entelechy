import { afterEach, describe, expect, it } from "vitest";
import { act, fireEvent, render, screen } from "@testing-library/react";
import PlanCard from "./PlanCard";
import { setLocale } from "../i18n/strings";
import type { TurnPlan } from "../types";

const PLAN: TurnPlan = {
  task_type: "research",
  goal: "调研并产出带引用的报告",
  milestones: [
    { id: "m1", title: "真实检索", acceptance: ["来源≥5"], status: "done", evidence: "8 个来源" },
    { id: "m2", title: "撰写报告", acceptance: ["report.docx 存在"], status: "pending" },
  ],
  deliverables: [{ name: "研究报告", kind: "docx", path_hint: "report.docx" }],
};

afterEach(() => setLocale("zh-CN"));

describe("PlanCard", () => {
  it("keeps the header quiet by default and expands goal, milestones and progress on click", () => {
    render(<PlanCard plan={PLAN} streaming />);
    const toggle = screen.getByRole("button", { name: /执行计划/ });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByText("执行计划")).toBeTruthy();
    expect(screen.getByText(/里程碑 1\/2/)).toBeTruthy();
    expect(screen.queryByText("真实检索")).toBeNull();
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByText("调研并产出带引用的报告")).toBeTruthy();
    expect(screen.getByText("真实检索")).toBeTruthy();
    expect(screen.getByText("撰写报告")).toBeTruthy();
    expect(screen.getByText(/来源≥5/)).toBeTruthy();
    expect(screen.getByText(/8 个来源/)).toBeTruthy();
    expect(screen.getByText("研究报告")).toBeTruthy();
    expect(screen.getByText("已完成")).toBeTruthy();
    expect(screen.getByText("待执行")).toBeTruthy();
  });

  it("collapses when the run finishes and can be reopened", () => {
    const { rerender } = render(<PlanCard plan={PLAN} streaming />);
    fireEvent.click(screen.getByRole("button", { name: /执行计划/ }));
    expect(screen.getByText("真实检索")).toBeTruthy();
    act(() => rerender(<PlanCard plan={PLAN} streaming={false} />));
    expect(screen.queryByText("真实检索")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /执行计划/ }));
    expect(screen.queryByText("真实检索")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /执行计划/ }));
    expect(screen.getByText("真实检索")).toBeTruthy();
  });

  it("shows unmet acceptance gaps and blocked status", () => {
    render(
      <PlanCard
        plan={{
          ...PLAN,
          gaps: ["report.docx 未生成"],
          milestones: [PLAN.milestones[0], { ...PLAN.milestones[1], status: "blocked" }],
        }}
        streaming={false}
      />
    );
    fireEvent.click(screen.getByRole("button", { name: /执行计划/ }));
    expect(screen.getByText("未满足的验收项")).toBeTruthy();
    expect(screen.getByText("report.docx 未生成")).toBeTruthy();
    expect(screen.getByText("受阻")).toBeTruthy();
  });

  it("localizes to en-US", () => {
    setLocale("en-US");
    render(<PlanCard plan={PLAN} streaming />);
    expect(screen.getByText("Execution plan")).toBeTruthy();
    expect(screen.getByText(/Milestones 1\/2/)).toBeTruthy();
    expect(screen.getByText(/Deep research/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Execution plan/ }));
    expect(screen.getByText("Done")).toBeTruthy();
    expect(screen.getByText("Pending")).toBeTruthy();
  });
});
