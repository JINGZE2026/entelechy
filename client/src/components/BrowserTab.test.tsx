import { afterEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import BrowserTab, {
  __resetBrowserTabStates,
  ensureTabState,
  hostTitle,
  pushHistory,
  stepHistory,
  type BrowserHistoryState,
} from "./BrowserTab";
import { checkDomain, normalizeUrl } from "../api";

afterEach(() => {
  __resetBrowserTabStates();
  localStorage.clear();
  vi.restoreAllMocks();
});

describe("browser URL helpers", () => {
  it("normalizes a bare domain to https and a phrase to a search URL", () => {
    expect(normalizeUrl("example.com")).toBe("https://example.com");
    expect(normalizeUrl("https://example.com/docs")).toBe("https://example.com/docs");
    expect(normalizeUrl("新疆财经大学 招生")).toBe(
      `https://www.bing.com/search?q=${encodeURIComponent("新疆财经大学 招生")}`
    );
    expect(normalizeUrl("新疆财经大学 招生", "baidu")).toBe(
      `https://www.baidu.com/s?wd=${encodeURIComponent("新疆财经大学 招生")}`
    );
    expect(normalizeUrl("hello", "google")).toBe("https://www.google.com/search?q=hello");
  });

  it("checks the domain allow/block policy", () => {
    expect(checkDomain("https://bad.test/a", { allowDomains: "", blockDomains: "bad.test" })).toContain(
      "阻止列表"
    );
    expect(checkDomain("https://sub.bad.test/a", { allowDomains: "", blockDomains: "bad.test" })).toContain(
      "阻止列表"
    );
    expect(checkDomain("https://other.test/a", { allowDomains: "good.test", blockDomains: "" })).toContain(
      "允许列表"
    );
    expect(checkDomain("https://good.test/a", { allowDomains: "good.test", blockDomains: "" })).toBeNull();
  });

  it("appends history, drops forward entries and steps within bounds", () => {
    let state: BrowserHistoryState = { entries: [], index: -1, title: "" };
    state = pushHistory(state, "https://a.test");
    state = pushHistory(state, "https://b.test");
    expect(state.index).toBe(1);
    expect(stepHistory(state, -1)?.url).toBe("https://a.test");
    expect(stepHistory(state, 1)).toBeNull();
    expect(stepHistory(state, -2)).toBeNull();

    const moved = stepHistory(state, -1);
    expect(moved).not.toBeNull();
    // 从历史中间继续导航：前进记录被丢弃
    const branched = pushHistory(moved!.state, "https://c.test");
    expect(branched.entries).toEqual(["https://a.test", "https://c.test"]);
    expect(branched.index).toBe(1);
    expect(ensureTabState("helper-tab").index).toBe(-1);
  });

  it("derives a short host title", () => {
    expect(hostTitle("https://www.example.com/a")).toBe("example.com");
    expect(hostTitle("not a url")).toBe("not a url");
  });
});

describe("BrowserTab", () => {
  it("shows a calm empty state outside the desktop app (no fake iframe)", () => {
    const open = vi.spyOn(window, "open").mockImplementation(() => null);
    render(<BrowserTab tabId="t-empty" active initialUrl="example.com" />);

    expect(screen.getByText("内置浏览器仅在桌面应用中可用")).toBeInTheDocument();
    expect(document.querySelector("iframe")).toBeNull();
    expect(screen.getByRole("textbox", { name: "地址栏" })).toHaveValue("https://example.com");
    expect(screen.getByRole("button", { name: "后退" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "前进" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "刷新" })).toBeEnabled();

    // 工具条 + 空态各有一个「在系统浏览器打开」，空态按钮走 window.open
    const external = screen.getAllByRole("button", { name: "在系统浏览器打开" });
    expect(external).toHaveLength(2);
    fireEvent.click(external[1]);
    expect(open).toHaveBeenCalledWith("https://example.com", "_blank", "noopener,noreferrer");
  });

  it("normalizes the initial address and address-bar input, syncing tab metadata", () => {
    const onTabMeta = vi.fn();
    render(<BrowserTab tabId="t-addr" active initialUrl="example.com" onTabMeta={onTabMeta} />);

    const input = screen.getByRole("textbox", { name: "地址栏" });
    expect(input).toHaveValue("https://example.com");
    expect(onTabMeta).toHaveBeenCalledWith({ url: "https://example.com", title: "example.com" });

    onTabMeta.mockClear();
    fireEvent.change(input, { target: { value: "北京 天气" } });
    fireEvent.keyDown(input, { key: "Enter" });

    const expected = `https://www.bing.com/search?q=${encodeURIComponent("北京 天气")}`;
    expect(input).toHaveValue(expected);
    expect(onTabMeta).toHaveBeenCalledWith({ url: expected, title: "bing.com" });
    // 输入框失去焦点后地址保持为归一化后的完整地址
    expect(onTabMeta).toHaveBeenCalledTimes(1);
  });

  it("keeps the query title (no host override) when opened from a search phrase", () => {
    const onTabMeta = vi.fn();
    render(<BrowserTab tabId="t-search" active initialUrl="北京 天气" onTabMeta={onTabMeta} />);
    const expected = `https://www.bing.com/search?q=${encodeURIComponent("北京 天气")}`;
    expect(screen.getByRole("textbox", { name: "地址栏" })).toHaveValue(expected);
    expect(onTabMeta).toHaveBeenCalledWith({ url: expected });
  });

  it("enables back/forward buttons according to the per-tab history", () => {
    render(<BrowserTab tabId="t-hist" active initialUrl="example.com" />);
    const input = screen.getByRole("textbox", { name: "地址栏" });
    const back = screen.getByRole("button", { name: "后退" });
    const forward = screen.getByRole("button", { name: "前进" });

    expect(back).toBeDisabled();
    expect(forward).toBeDisabled();

    fireEvent.change(input, { target: { value: "example.org" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(input).toHaveValue("https://example.org");
    expect(back).toBeEnabled();
    expect(forward).toBeDisabled();

    fireEvent.click(back);
    expect(input).toHaveValue("https://example.com");
    expect(back).toBeDisabled();
    expect(forward).toBeEnabled();

    fireEvent.click(forward);
    expect(input).toHaveValue("https://example.org");
    expect(back).toBeEnabled();
    expect(forward).toBeDisabled();
  });

  it("blocks domains on the block list and keeps the current address", () => {
    localStorage.setItem(
      "entelechy_browser_settings_v1",
      JSON.stringify({ homepage: "", searchEngine: "bing", permission: "ask", allowDomains: "", blockDomains: "blocked.test" })
    );
    const toast = vi.fn();
    render(<BrowserTab tabId="t-block" active initialUrl="example.com" onTabMeta={vi.fn()} toast={toast} />);
    const input = screen.getByRole("textbox", { name: "地址栏" });

    fireEvent.change(input, { target: { value: "blocked.test/page" } });
    fireEvent.keyDown(input, { key: "Enter" });

    expect(toast).toHaveBeenCalledWith(expect.stringContaining("阻止列表"), "err");
    expect(input).toHaveValue("https://example.com");
  });

  it("keeps separate history per workspace tab", () => {
    const { rerender } = render(<BrowserTab tabId="tab-a" active initialUrl="example.com" />);
    const input = screen.getByRole("textbox", { name: "地址栏" });
    fireEvent.change(input, { target: { value: "example.org" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(input).toHaveValue("https://example.org");

    // 切到另一个网页标签：恢复它自己的页面，历史互不干扰
    rerender(<BrowserTab tabId="tab-b" active initialUrl="wikipedia.org" />);
    expect(screen.getByRole("textbox", { name: "地址栏" })).toHaveValue("https://wikipedia.org");
    expect(screen.getByRole("button", { name: "后退" })).toBeDisabled();

    // 切回第一个标签：恢复它上次停留的地址与后退历史
    rerender(<BrowserTab tabId="tab-a" active initialUrl="example.com" />);
    expect(screen.getByRole("textbox", { name: "地址栏" })).toHaveValue("https://example.org");
    expect(screen.getByRole("button", { name: "后退" })).toBeEnabled();
  });
});
