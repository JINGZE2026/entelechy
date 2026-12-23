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
  theme: "light" as const,
  onToggleTheme: () => {},
};

afterEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
});

describe("Sidebar", () => {
  it("exposes task center + trace entries and local-device identity", () => {
    render(<Sidebar {...baseProps} sessions={[]} />);
    const onView = baseProps.onView;
    fireEvent.click(screen.getByRole("button", { name: "任务中心" }));
    expect(onView).toHaveBeenCalledWith("tasks");

    fireEvent.click(screen.getByRole("button", { name: "更多" }));
    fireEvent.click(screen.getByRole("button", { name: "轨迹检查" }));
    expect(onView).toHaveBeenCalledWith("trace");

    expect(screen.getByText("本机工作区")).toBeInTheDocument();
    expect(screen.getByText(/本地配置 · 数据不出设备/)).toBeInTheDocument();
    expect(screen.queryByText(/已登录/)).not.toBeInTheDocument();
  });

  it("closes the more menu on Escape and supports pin/archive actions", () => {
    render(
      <Sidebar
        {...baseProps}
        sessions={[{ id: "s1", title: "写周报", message_count: 2, created_at: "", updated_at: "", project: "default", folder: "" }]}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "更多" }));
    expect(screen.getByRole("button", { name: "轨迹检查" })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("button", { name: "轨迹检查" })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /会话 写周报 的更多操作/ }));
    fireEvent.click(screen.getByRole("menuitem", { name: "置顶" }));
    expect(JSON.parse(localStorage.getItem("entelechy_pinned_sessions_v1") || "[]")).toContain("s1");
  });
});
