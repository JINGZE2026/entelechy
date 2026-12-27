import { describe, expect, it, vi } from "vitest";
import { act, renderHook } from "@testing-library/react";
import { useWorkbench } from "./useWorkbench";

describe("useWorkbench", () => {
  it("quotes text into chat and returns to the chat view", () => {
    const onOpenChat = vi.fn();
    const { result } = renderHook(() => useWorkbench({ onOpenChat }));
    act(() => result.current.quoteToChat("引用这段内容"));

    expect(onOpenChat).toHaveBeenCalledTimes(1);
    expect(result.current.chatDraft?.text).toBe("引用这段内容");
    expect(typeof result.current.chatDraft?.nonce).toBe("number");
  });

  it("emits a browser request for the web tab without touching the old drawer state", () => {
    localStorage.clear();
    const { result } = renderHook(() => useWorkbench({ onOpenChat: vi.fn() }));
    act(() => result.current.openBrowserInWorkbench("https://example.com"));

    expect(result.current.browserRequest?.url).toBe("https://example.com");
    expect(typeof result.current.browserRequest?.nonce).toBe("number");
    expect(localStorage.getItem("entelechy_drawer_open_v2")).toBeNull();
  });

  it("replaces the draft on a second quote so the composer picks up the latest text", () => {
    vi.useFakeTimers();
    try {
      const onOpenChat = vi.fn();
      const { result } = renderHook(() => useWorkbench({ onOpenChat }));
      act(() => result.current.quoteToChat("第一段"));
      const first = result.current.chatDraft?.nonce;
      vi.advanceTimersByTime(1000);
      act(() => result.current.quoteToChat("第二段"));

      expect(onOpenChat).toHaveBeenCalledTimes(2);
      expect(result.current.chatDraft?.text).toBe("第二段");
      expect(result.current.chatDraft?.nonce).not.toBe(first);
    } finally {
      vi.useRealTimers();
    }
  });
});
