import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import ActivityStream from "./ActivityStream";
import type { Turn } from "../types";

function makeTurn(over: Partial<Turn> = {}): Turn {
  return { id: "t1", role: "assistant", content: "", steps: [], streaming: true, ...over };
}

const SEARCH_TURN = makeTurn({
  steps: [
    { kind: "action", tool: "web_search", args: { query: "新疆财经大学 2025 招生简章" }, phase: "executing" },
    { kind: "observation", text: JSON.stringify({ results: [{ title: "招生简章" }, { title: "专业目录" }] }), phase: "executing" },
  ],
});

const MULTI_TURN = makeTurn({
  steps: [
    { kind: "action", tool: "web_search", args: { query: "新疆财经大学 2025 招生简章" }, phase: "executing" },
    { kind: "observation", text: JSON.stringify({ results: [{ title: "招生简章" }] }), phase: "executing" },
    { kind: "action", tool: "web_search", args: { query: "新疆财经大学 专业目录" }, phase: "executing" },
    { kind: "observation", text: JSON.stringify({ results: [{ title: "专业目录" }] }), phase: "executing" },
    { kind: "action", tool: "web_search", args: { query: "新疆财经大学 录取分数线" }, phase: "executing" },
    { kind: "observation", text: JSON.stringify({ results: [{ title: "分数线" }] }), phase: "executing" },
  ],
});

describe("ActivityStream", () => {
  it("shows one quiet humanized line per step and hides raw args/results until expanded", () => {
    render(<ActivityStream turn={SEARCH_TURN} streaming />);
    // Trae 式简洁：≤2 步的简单动作不再套一层组头
    expect(screen.queryByText("检索资料")).not.toBeInTheDocument();
    expect(screen.getByText("搜索「新疆财经大学 2025 招生简章」")).toBeInTheDocument();
    expect(screen.getByText("参考 2 篇资料")).toBeInTheDocument();

    // Raw payload is opt-in.
    expect(screen.queryByText("参数")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /展开或收起：搜索/ }));
    expect(screen.getByText("参数")).toBeInTheDocument();
    expect(screen.getByText("结果")).toBeInTheDocument();
    expect(screen.getByText(/"query": "新疆财经大学 2025 招生简章"/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /展开或收起：搜索/ }));
    expect(screen.queryByText("参数")).not.toBeInTheDocument();
  });

  it("collapses whole phase groups from the header for 3+ steps", () => {
    render(<ActivityStream turn={MULTI_TURN} streaming />);
    expect(screen.getByText("搜索「新疆财经大学 2025 招生简章」")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /检索资料/ }));
    expect(screen.queryByText("搜索「新疆财经大学 2025 招生简章」")).not.toBeInTheDocument();
    expect(screen.getByText("检索资料")).toBeInTheDocument();
  });

  it("renders inline approval with specific impact + allow once / project / deny", () => {
    const auth = {
      tool: "web_fetch",
      arguments: { url: "https://www.xjufe.edu.cn/xbzs.htm" },
      status: "pending" as const,
      request_id: "req-1",
    };
    const onApprove = vi.fn();
    const turn = makeTurn({
      steps: [{ kind: "approval", tool: "web_fetch", args: auth.arguments, request_id: "req-1", phase: "authorization" }],
      authorization: auth,
      authorizations: [auth],
    });
    render(<ActivityStream turn={turn} streaming={false} onApprove={onApprove} />);
    // 审批组不再套多余组头，直接展示审批卡
    expect(screen.queryByText("等待确认")).not.toBeInTheDocument();
    expect(screen.getAllByText("等待你确认").length).toBeGreaterThan(0);
    expect(screen.getByText("读取网页 www.xjufe.edu.cn/xbzs.htm")).toBeInTheDocument();
    expect(screen.getByText(/将访问外部网站 www.xjufe.edu.cn/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "查看大纲与参数" }));
    expect(screen.getByText(/"url": "https:\/\/www.xjufe.edu.cn\/xbzs.htm"/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "本项目总是允许" }));
    expect(onApprove).toHaveBeenCalledWith(auth, "allowed_project");
    fireEvent.click(screen.getByRole("button", { name: "允许一次" }));
    expect(onApprove).toHaveBeenCalledWith(auth, "allowed_once");
    fireEvent.click(screen.getByRole("button", { name: "拒绝" }));
    expect(onApprove).toHaveBeenCalledWith(auth, "denied");
  });

  it("keeps only a quiet line for thoughts with expandable text", () => {
    const turn = makeTurn({
      steps: [{ kind: "thought", text: "先梳理目标，再检索资料", phase: "understanding" }],
    });
    render(<ActivityStream turn={turn} streaming={false} />);
    expect(screen.getAllByText("思考过程").length).toBeGreaterThan(0);
    expect(screen.queryByText("先梳理目标，再检索资料")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /展开或收起：思考过程/ }));
    expect(screen.getByText("先梳理目标，再检索资料")).toBeInTheDocument();
  });
});
