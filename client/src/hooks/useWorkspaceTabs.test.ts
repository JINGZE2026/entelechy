import { describe, expect, it } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { useWorkspaceTabs } from "./useWorkspaceTabs";

function setup(title = "新疆财经大学招生 PPT") {
  return renderHook(({ t }: { t: string }) => useWorkspaceTabs({ title: t, icon: "pen" }), {
    initialProps: { t: title },
  });
}

describe("useWorkspaceTabs", () => {
  it("opens the workspace with the origin page as first tab plus a focused new tab", () => {
    const { result } = setup();
    expect(result.current.open).toBe(false);

    act(() => result.current.openWorkspace());

    expect(result.current.open).toBe(true);
    expect(result.current.tabs.map((tab) => tab.kind)).toEqual(["origin", "newtab"]);
    expect(result.current.tabs[0].title).toBe("新疆财经大学招生 PPT");
    expect(result.current.activeTab?.kind).toBe("newtab");
    expect(result.current.tabs[1].title).toBe("新标签页");
  });

  it("reuses the existing blank new tab instead of opening a second one", () => {
    const { result } = setup();
    act(() => result.current.openWorkspace());
    const newTabId = result.current.activeId;

    act(() => result.current.activateTab(result.current.tabs[0].id));
    act(() => result.current.openNewTab());

    expect(result.current.tabs.filter((tab) => tab.kind === "newtab")).toHaveLength(1);
    expect(result.current.activeId).toBe(newTabId);
  });

  it("navigates the blank new tab in place instead of opening another tab", () => {
    const { result } = setup();
    act(() => result.current.openWorkspace());
    const newTabId = result.current.activeId;

    act(() => result.current.openTabInPlace(newTabId!, {
      kind: "browser", title: "example.com", icon: "globe", url: "https://example.com",
    }));

    expect(result.current.tabs.filter((tab) => tab.kind === "newtab")).toHaveLength(0);
    expect(result.current.tabs.filter((tab) => tab.kind === "browser")).toHaveLength(1);
    expect(result.current.activeId).toBe(newTabId);
    expect(result.current.activeTab?.url).toBe("https://example.com");
  });

  it("focuses an existing browser tab when a new tab navigates to the same URL", () => {
    const { result } = setup();
    act(() => result.current.openWorkspace());
    act(() => result.current.openTab({ kind: "browser", title: "example.com", icon: "globe", url: "https://example.com" }));
    const browserId = result.current.activeId;
    act(() => result.current.openNewTab());
    const newTabId = result.current.activeId;

    act(() => result.current.openTabInPlace(newTabId!, {
      kind: "browser", title: "example.com", icon: "globe", url: "https://example.com",
    }));

    expect(result.current.tabs.filter((tab) => tab.kind === "browser")).toHaveLength(1);
    expect(result.current.activeId).toBe(browserId);
  });

  it("opens an artifact as its own tab and focuses it when opened again", () => {
    const { result } = setup();
    act(() => result.current.openWorkspace());
    act(() => result.current.openArtifactTab("/Users/demo/Downloads/招生PPT.pptx"));

    const artifact = result.current.tabs.find((tab) => tab.kind === "artifact");
    expect(artifact?.title).toBe("招生PPT.pptx");
    expect(artifact?.path).toBe("/Users/demo/Downloads/招生PPT.pptx");
    expect(result.current.activeTab?.kind).toBe("artifact");

    act(() => result.current.activateTab(result.current.tabs[0].id));
    act(() => result.current.openArtifactTab("/Users/demo/Downloads/招生PPT.pptx"));

    expect(result.current.tabs.filter((tab) => tab.kind === "artifact")).toHaveLength(1);
    expect(result.current.activeTab?.kind).toBe("artifact");
  });

  it("closing the active tab activates the right neighbour, then falls back to the left", () => {
    const { result } = setup();
    act(() => result.current.openWorkspace());
    act(() => result.current.openTab({ kind: "terminal", title: "终端", icon: "terminal" }));
    // tabs: origin · newtab · terminal
    const [origin, newtab, terminal] = result.current.tabs;

    act(() => result.current.activateTab(newtab.id));
    act(() => result.current.closeTab(newtab.id));
    expect(result.current.activeId).toBe(terminal.id);

    act(() => result.current.closeTab(terminal.id));
    expect(result.current.activeId).toBe(origin.id);
  });

  it("closing an inactive tab keeps the current tab untouched", () => {
    const { result } = setup();
    act(() => result.current.openWorkspace());
    act(() => result.current.openTab({ kind: "terminal", title: "终端", icon: "terminal" }));
    const [origin, , terminal] = result.current.tabs;

    act(() => result.current.closeTab(origin.id));

    expect(result.current.tabs.map((tab) => tab.kind)).toEqual(["newtab", "terminal"]);
    expect(result.current.activeId).toBe(terminal.id);
  });

  it("closing the last tab exits the workspace so the caller lands back on the origin page", () => {
    const { result } = setup();
    act(() => result.current.openWorkspace());

    act(() => result.current.closeTab(result.current.tabs[0].id));
    expect(result.current.open).toBe(true);
    expect(result.current.activeId).toBe(result.current.tabs[0].id);

    act(() => result.current.closeTab(result.current.tabs[0].id));
    expect(result.current.open).toBe(false);
    expect(result.current.tabs).toEqual([]);
    expect(result.current.activeTab).toBeNull();
  });

  it("supports back and forward across visited tabs and clears forward on a new visit", () => {
    const { result } = setup();
    act(() => result.current.openWorkspace());
    act(() => result.current.openTab({ kind: "terminal", title: "终端", icon: "terminal" }));
    const [, newtab, terminal] = result.current.tabs;

    expect(result.current.canGoBack).toBe(true);
    act(() => result.current.goBack());
    expect(result.current.activeId).toBe(newtab.id);
    expect(result.current.canGoForward).toBe(true);

    act(() => result.current.goForward());
    expect(result.current.activeId).toBe(terminal.id);

    act(() => result.current.goBack());
    act(() => result.current.activateTab(result.current.tabs[0].id));
    expect(result.current.canGoForward).toBe(false);
  });

  it("syncs the origin tab title when the underlying session changes", () => {
    const { result, rerender } = setup("旧任务");
    act(() => result.current.openWorkspace());

    rerender({ t: "新任务" });

    expect(result.current.tabs.find((tab) => tab.kind === "origin")?.title).toBe("新任务");
  });

  it("updates a browser tab's title and url in place (real page title / redirect sync)", () => {
    const { result } = setup();
    act(() => result.current.openWorkspace());
    act(() => result.current.openTab({ kind: "browser", title: "example.com", icon: "globe", url: "example.com" }));
    const browserTab = result.current.tabs.find((tab) => tab.kind === "browser");
    expect(browserTab?.title).toBe("example.com");

    act(() => result.current.updateTab(browserTab!.id, { title: "Example Domain", url: "https://www.example.com/" }));

    const updated = result.current.tabs.find((tab) => tab.id === browserTab!.id);
    expect(updated?.title).toBe("Example Domain");
    expect(updated?.url).toBe("https://www.example.com/");
    // 其它标签与激活状态不受影响
    expect(result.current.tabs.find((tab) => tab.kind === "newtab")?.title).toBe("新标签页");
    expect(result.current.activeId).toBe(browserTab!.id);

    // 只更新标题时地址保留
    act(() => result.current.updateTab(browserTab!.id, { title: "New Title" }));
    expect(result.current.tabs.find((tab) => tab.id === browserTab!.id)?.url).toBe("https://www.example.com/");
    // 未知 id 不产生变化
    const before = result.current.tabs;
    act(() => result.current.updateTab("missing", { title: "x" }));
    expect(result.current.tabs).toBe(before);
  });

  it("leaveWorkspace drops every tab and returns to the origin page", () => {
    const { result } = setup();
    act(() => result.current.openWorkspace());
    act(() => result.current.openArtifactTab("招生PPT.pptx"));

    act(() => result.current.leaveWorkspace());

    expect(result.current.open).toBe(false);
    expect(result.current.tabs).toEqual([]);
  });
});
