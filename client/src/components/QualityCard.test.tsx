import { afterEach, describe, expect, it } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import QualityCard from "./QualityCard";
import { setLocale } from "../i18n/strings";
import type { ExecutionReport, TurnQuality } from "../types";

const QUALITY: TurnQuality = {
  task_type: "research",
  passed: false,
  score: 0.83,
  summary: "5/6",
  items: [
    { id: "deliverable_exists", title: "报告文件已落盘", passed: true, detail: "report.md" },
    { id: "citation_markers", title: "关键论断带编号引用 [n]（≥5）", passed: false, detail: "markers=2", fix_hint: "补充引注" },
  ],
  llm_review: "补充两条可核验来源",
};

const REPORT: ExecutionReport = {
  task_type: "research",
  sources: ["https://example.com/a"],
  deliverables: [{ name: "report.md", path: "/tmp/report.md", kind: "md" }],
  tools: { web_search: 3, file_write: 1 },
  iterations: 4,
  elapsed_s: 42.4,
};

afterEach(() => setLocale("zh-CN"));

describe("QualityCard", () => {
  it("keeps a quiet single-line summary by default and expands rubric, score and report on click", () => {
    render(<QualityCard quality={QUALITY} report={REPORT} />);
    const toggle = screen.getByRole("button", { name: /质量自检/ });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(screen.getByText("质量自检")).toBeTruthy();
    expect(screen.getByText(/待改进/)).toBeTruthy();
    expect(screen.getByText(/5\/6/)).toBeTruthy();
    expect(screen.queryByText("报告文件已落盘")).toBeNull();
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByText("报告文件已落盘")).toBeTruthy();
    expect(screen.getByText("关键论断带编号引用 [n]（≥5）")).toBeTruthy();
    expect(screen.getByText("markers=2")).toBeTruthy();
    expect(screen.getByText("补充两条可核验来源")).toBeTruthy();
    expect(screen.getAllByText("report.md").length).toBeGreaterThan(0);
    const link = screen.getByRole("link", { name: "https://example.com/a" });
    expect(link.getAttribute("href")).toBe("https://example.com/a");
    expect(screen.getByText("web_search ×3")).toBeTruthy();
    expect(screen.getByText(/耗时 42s/)).toBeTruthy();
  });

  it("expands and collapses from the summary row", () => {
    render(<QualityCard quality={QUALITY} report={REPORT} />);
    const toggle = screen.getByRole("button", { name: /质量自检/ });
    expect(screen.queryByText("报告文件已落盘")).toBeNull();
    fireEvent.click(toggle);
    expect(screen.getByText("报告文件已落盘")).toBeTruthy();
    fireEvent.click(toggle);
    expect(screen.queryByText("报告文件已落盘")).toBeNull();
  });

  it("localizes to en-US", () => {
    setLocale("en-US");
    render(<QualityCard quality={{ ...QUALITY, passed: true }} report={REPORT} />);
    expect(screen.getByText("Quality self-check")).toBeTruthy();
    expect(screen.getByText(/Passed/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Quality self-check/ }));
    expect(screen.getByText("Deliverables")).toBeTruthy();
    expect(screen.getByText("Sources")).toBeTruthy();
  });
});
