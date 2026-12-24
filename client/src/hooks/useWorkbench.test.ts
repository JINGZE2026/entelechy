import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { useWorkbench } from "./useWorkbench";

describe("useWorkbench", () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it("defaults to artifacts and restores the tab persisted for each session", () => {
    localStorage.setItem("entelechy_workbench_tab_v1:s1", "files");
    const { result } = renderHook(() =>
      useWorkbench({ sessionId: "s1", onOpenChat: vi.fn(), onOpenWorkbench: vi.fn() })
    );
    expect(result.current.workbenchTab).toBe("files");
  });

  it("falls back to artifacts for unknown persisted values", () => {
    localStorage.setItem("entelechy_workbench_tab_v1:default", "bogus");
    const { result } = renderHook(() =>
      useWorkbench({ sessionId: null, onOpenChat: vi.fn(), onOpenWorkbench: vi.fn() })
    );
    expect(result.current.workbenchTab).toBe("artifacts");
  });

  it("persists tab changes per session", () => {
    const { result } = renderHook(() =>
      useWorkbench({ sessionId: "s2", onOpenChat: vi.fn(), onOpenWorkbench: vi.fn() })
    );
    act(() => result.current.changeWorkbenchTab("changes"));
    expect(result.current.workbenchTab).toBe("changes");
    expect(localStorage.getItem("entelechy_workbench_tab_v1:s2")).toBe("changes");
    expect(localStorage.getItem("entelechy_workbench_tab_v1:default")).toBeNull();
  });

  it("opens the browser tab, requests the drawer and emits a URL request", () => {
    const onOpenWorkbench = vi.fn();
    const { result } = renderHook(() =>
      useWorkbench({ sessionId: "s3", onOpenChat: vi.fn(), onOpenWorkbench })
    );
    act(() => result.current.openBrowserInWorkbench("https://example.com"));

    expect(result.current.workbenchTab).toBe("browser");
    expect(localStorage.getItem("entelechy_workbench_tab_v1:s3")).toBe("browser");
    expect(localStorage.getItem("entelechy_drawer_open_v2")).toBe("1");
    expect(onOpenWorkbench).toHaveBeenCalledTimes(1);
    expect(result.current.browserRequest?.url).toBe("https://example.com");
    expect(typeof result.current.browserRequest?.nonce).toBe("number");
  });

  it("opens the artifacts tab and requests the drawer from inline deliverable cards", () => {
    const onOpenWorkbench = vi.fn();
    const { result } = renderHook(() =>
      useWorkbench({ sessionId: "s4", onOpenChat: vi.fn(), onOpenWorkbench })
    );
    act(() => result.current.openArtifactsInWorkbench());

    expect(result.current.workbenchTab).toBe("artifacts");
    expect(localStorage.getItem("entelechy_workbench_tab_v1:s4")).toBe("artifacts");
    expect(localStorage.getItem("entelechy_drawer_open_v2")).toBe("1");
    expect(onOpenWorkbench).toHaveBeenCalledTimes(1);
  });

  it("quotes text into chat and returns to the chat view", () => {
    const onOpenChat = vi.fn();
    const { result } = renderHook(() =>
      useWorkbench({ sessionId: null, onOpenChat, onOpenWorkbench: vi.fn() })
    );
    act(() => result.current.quoteToChat("引用这段内容"));

    expect(onOpenChat).toHaveBeenCalledTimes(1);
    expect(result.current.chatDraft?.text).toBe("引用这段内容");
    expect(typeof result.current.chatDraft?.nonce).toBe("number");
  });
});
