import { describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import WorkspaceTabBar from "./WorkspaceTabBar";
import NewTabPage from "./NewTabPage";
import type { WorkspaceTab } from "../hooks/useWorkspaceTabs";

const TABS: WorkspaceTab[] = [
  { id: "t-origin", kind: "origin", title: "新疆财经大学招生 PPT", icon: "pen" },
  { id: "t-artifact", kind: "artifact", title: "招生PPT.pptx", icon: "artifact", path: "招生PPT.pptx" },
  { id: "t-new", kind: "newtab", title: "新标签页", icon: "newTab" },
];

describe("WorkspaceTabBar", () => {
  it("renders every tab, marks the active one and closes the clicked tab", () => {
    const onClose = vi.fn();
    render(
      <WorkspaceTabBar
        tabs={TABS}
        activeId="t-new"
        canGoBack={false}
        canGoForward={false}
        onBack={vi.fn()}
        onForward={vi.fn()}
        onSelect={vi.fn()}
        onClose={onClose}
        onNewTab={vi.fn()}
      />
    );

    const tabs = screen.getAllByRole("button", { name: /新疆财经大学招生 PPT|招生PPT\.pptx|新标签页/ });
    // 每张标签 = 标签按钮 + 关闭按钮，按可访问名过滤后只剩 3 个标签按钮
    expect(tabs.filter((el) => el.classList.contains("ws-tab__btn"))).toHaveLength(3);
    expect(tabs.find((el) => el.classList.contains("ws-tab__btn") && el.textContent?.includes("新标签页"))).toHaveAttribute("aria-current", "page");
    expect(screen.getByText("招生PPT.pptx")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "后退" })).toBeDisabled();

    fireEvent.click(screen.getByRole("button", { name: "关闭标签页：招生PPT.pptx" }));
    expect(onClose).toHaveBeenCalledWith("t-artifact");
  });

  it("selects tabs, adds a new tab and toggles the all-tabs menu", () => {
    const onSelect = vi.fn();
    const onNewTab = vi.fn();
    render(
      <WorkspaceTabBar
        tabs={TABS}
        activeId="t-origin"
        canGoBack
        canGoForward
        onBack={vi.fn()}
        onForward={vi.fn()}
        onSelect={onSelect}
        onClose={vi.fn()}
        onNewTab={onNewTab}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: "招生PPT.pptx" }));
    expect(onSelect).toHaveBeenCalledWith("t-artifact");

    fireEvent.click(screen.getByRole("button", { name: "新建标签页" }));
    expect(onNewTab).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "全部标签页" }));
    expect(screen.getAllByRole("menuitem")).toHaveLength(3);
  });
});

describe("NewTabPage", () => {
  it("exposes the three quick entries and submits the address bar", () => {
    const onOpenFolder = vi.fn();
    const onNewFile = vi.fn();
    const onOpenTerminal = vi.fn();
    const onSearch = vi.fn();
    render(
      <NewTabPage
        onOpenFolder={onOpenFolder}
        onNewFile={onNewFile}
        onOpenTerminal={onOpenTerminal}
        onSearch={onSearch}
      />
    );

    expect(screen.getAllByRole("button")).toHaveLength(3);
    expect(screen.queryByRole("button", { name: "打开资料库文件" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "打开项目文件夹" }));
    fireEvent.click(screen.getByRole("button", { name: "新建文件" }));
    fireEvent.click(screen.getByRole("button", { name: "打开终端" }));
    expect(onOpenFolder).toHaveBeenCalledTimes(1);
    expect(onNewFile).toHaveBeenCalledTimes(1);
    expect(onOpenTerminal).toHaveBeenCalledTimes(1);

    const input = screen.getByRole("textbox", { name: "搜索或输入网址" });
    fireEvent.change(input, { target: { value: "新疆财经大学 招生" } });
    fireEvent.submit(input.closest("form") as HTMLFormElement);
    expect(onSearch).toHaveBeenCalledWith("新疆财经大学 招生");
  });
});
