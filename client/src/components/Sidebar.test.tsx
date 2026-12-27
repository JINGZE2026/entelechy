import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import Sidebar from "./Sidebar";

const baseProps = {
  version: "1.8.0",
  activeId: null,
  projects: ["default"],
  activeProject: "default",
  onSelect: () => {},
  onNew: () => {},
  onSelectProject: () => {},
  onNewProject: () => {},
  onDelete: () => {},
  view: "chat" as const,
  onView: vi.fn(),
  onToggleSidebar: () => {},
  onSettings: () => {},
};

afterEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
});

describe("Sidebar", () => {
  it("exposes more entries without workbench / trace and keeps the local account row", () => {
    render(<Sidebar {...baseProps} sessions={[]} />);
    const onView = baseProps.onView;
    expect(screen.queryByRole("button", { name: "工作台" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "资料库" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "更多" }));
    expect(screen.getByRole("button", { name: "记忆中心" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "消息网关" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "文件浏览" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "代码工作台" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "轨迹检查" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "消息网关" }));
    expect(onView).toHaveBeenCalledWith("gateway");

    // 后端默认项目 id "default" 在界面统一显示为「默认」
    expect(screen.queryByText("default")).not.toBeInTheDocument();
    expect(screen.getAllByText("默认").length).toBeGreaterThan(0);

    expect(screen.getByText("登录 / 注册")).toBeInTheDocument();
    expect(screen.getByText(/本地模式 · 隐私优先/)).toBeInTheDocument();
    expect(screen.queryByText(/已登录/)).not.toBeInTheDocument();
    expect(screen.queryByPlaceholderText("搜索任务…")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "搜索任务…" }));
    expect(screen.getByPlaceholderText("搜索任务…")).toBeInTheDocument();
  });

  it("closes the more menu on Escape and supports pin/archive actions", () => {
    render(
      <Sidebar
        {...baseProps}
        sessions={[{ id: "s1", title: "写周报", message_count: 2, created_at: "", updated_at: "", project: "default", folder: "" }]}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "更多" }));
    expect(screen.getByRole("button", { name: "消息网关" })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("button", { name: "消息网关" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /会话 写周报 的更多操作/ }));
    fireEvent.click(screen.getByRole("menuitem", { name: "置顶" }));
    expect(JSON.parse(localStorage.getItem("entelechy_pinned_sessions_v1") || "[]")).toContain("s1");
  });
});
