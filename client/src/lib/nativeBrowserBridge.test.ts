import { describe, expect, it, vi } from "vitest";
import {
  __resetNativeBridgeForTest,
  executeNativeOp,
  normalizeUrlForCompare,
  parseEvalRaw,
  type LoadWaiter,
  type NativeBridgeRuntime,
  type NativeBrowserController,
  type NativeBrowserHost,
} from "./nativeBrowserBridge";

function waiter(): LoadWaiter {
  return { promise: Promise.resolve({ url: "https://example.com/", phase: "finished" }), cancel: vi.fn() };
}

function controller(overrides: Partial<NativeBrowserController> = {}): NativeBrowserController {
  return {
    tabId: "tab-1",
    navigate: vi.fn(),
    currentUrl: () => "https://example.com/",
    ...overrides,
  };
}

function runtime(overrides: Partial<NativeBridgeRuntime> = {}): NativeBridgeRuntime {
  return {
    host: null,
    controller: null,
    waitForController: vi.fn(async () => null),
    evalJson: vi.fn(async () => null),
    waitForLoad: vi.fn(() => waiter()),
    ...overrides,
  };
}

describe("nativeBrowserBridge helpers", () => {
  it("parses double-encoded eval results from the Rust webview", () => {
    const page = { url: "https://example.com/", title: "Example", text: "hi", links: [] };
    expect(parseEvalRaw(JSON.stringify(JSON.stringify(page)))).toEqual(page);
    expect(parseEvalRaw(JSON.stringify("42"))).toBe(42);
    expect(parseEvalRaw("not json")).toBe("not json");
  });

  it("normalizes urls for load matching (ignores trailing slash, hash and case)", () => {
    expect(normalizeUrlForCompare("https://Example.com/")).toBe("https://example.com");
    expect(normalizeUrlForCompare("https://example.com#top")).toBe("https://example.com");
    expect(normalizeUrlForCompare("https://example.com/docs/")).toBe("https://example.com/docs");
    expect(normalizeUrlForCompare("")).toBe("");
  });
});

describe("executeNativeOp", () => {
  it("navigates an existing browser tab through its controller and extracts the page", async () => {
    const ctrl = controller();
    const host: NativeBrowserHost = {
      ensureBrowserTab: vi.fn(() => ({ created: false })),
      activateExistingBrowserTab: vi.fn(() => true),
      closeBrowserTabs: vi.fn(),
    };
    const evalJson = vi.fn(async () => ({
      url: "https://example.com/",
      title: "Example Domain",
      text: "hello",
      links: ["https://example.com/a"],
      html_length: 321,
    }));
    const rt = runtime({ host, controller: ctrl, evalJson });
    const out = await executeNativeOp({ id: "1", op: "navigate", args: { url: "https://example.com" } }, rt);
    expect(out.ok).toBe(true);
    expect(host.ensureBrowserTab).toHaveBeenCalledWith("https://example.com");
    expect(ctrl.navigate).toHaveBeenCalledWith("https://example.com");
    expect(out.result).toEqual({
      url: "https://example.com/",
      title: "Example Domain",
      text: "hello",
      links: ["https://example.com/a"],
      html_length: 321,
    });
  });

  it("lets a newly created browser tab load its initial url without navigating twice", async () => {
    const ctrl = controller();
    const host: NativeBrowserHost = {
      ensureBrowserTab: vi.fn(() => ({ created: true })),
      activateExistingBrowserTab: vi.fn(() => true),
      closeBrowserTabs: vi.fn(),
    };
    const evalJson = vi.fn(async () => ({
      url: "https://example.com/",
      title: "New Tab",
      text: "body",
      links: [],
      html_length: 10,
    }));
    const rt = runtime({
      host,
      controller: ctrl,
      waitForController: vi.fn(async () => ctrl),
      evalJson,
    });
    const out = await executeNativeOp({ id: "2", op: "navigate", args: { url: "https://example.com" } }, rt);
    expect(out.ok).toBe(true);
    expect(ctrl.navigate).not.toHaveBeenCalled();
    expect((out.result as any).title).toBe("New Tab");
  });

  it("reports an error when the browser tab never becomes ready", async () => {
    const host: NativeBrowserHost = {
      ensureBrowserTab: vi.fn(() => ({ created: false })),
      activateExistingBrowserTab: vi.fn(() => true),
      closeBrowserTabs: vi.fn(),
    };
    const rt = runtime({ host, waitForController: vi.fn(async () => null) });
    const out = await executeNativeOp({ id: "3", op: "navigate", args: { url: "https://example.com" } }, rt);
    expect(out.ok).toBe(false);
    expect(out.error).toContain("网页标签未就绪");
  });

  it("evaluates JS in the active browser tab", async () => {
    const ctrl = controller();
    const evalJson = vi.fn(async () => ({ ok: true, result: 42 }));
    const out = await executeNativeOp(
      { id: "4", op: "eval", args: { script: "(() => JSON.stringify({ok:true,result:42}))()" } },
      runtime({ controller: ctrl, evalJson })
    );
    expect(out).toEqual({ ok: true, result: { ok: true, result: 42 } });
    expect(evalJson).toHaveBeenCalledOnce();
  });

  it("activates an existing browser tab for eval and errors when none exists", async () => {
    const host: NativeBrowserHost = {
      ensureBrowserTab: vi.fn(() => ({ created: false })),
      activateExistingBrowserTab: vi.fn(() => false),
      closeBrowserTabs: vi.fn(),
    };
    const out = await executeNativeOp(
      { id: "5", op: "eval", args: { script: "1" } },
      runtime({ host })
    );
    expect(out.ok).toBe(false);
    expect(out.error).toContain("没有打开的网页标签");
    expect(host.activateExistingBrowserTab).toHaveBeenCalled();
  });

  it("closes browser tabs and rejects unknown ops", async () => {
    const host: NativeBrowserHost = {
      ensureBrowserTab: vi.fn(() => ({ created: false })),
      activateExistingBrowserTab: vi.fn(() => true),
      closeBrowserTabs: vi.fn(),
    };
    const closed = await executeNativeOp({ id: "6", op: "close" }, runtime({ host }));
    expect(closed.ok).toBe(true);
    expect(host.closeBrowserTabs).toHaveBeenCalledOnce();

    const unknown = await executeNativeOp({ id: "7", op: "scroll" }, runtime({ host }));
    expect(unknown.ok).toBe(false);
    expect(unknown.error).toContain("未知的浏览器中继操作");
  });

  it("turns runtime failures into a structured error instead of throwing", async () => {
    const ctrl = controller();
    const out = await executeNativeOp(
      { id: "8", op: "eval", args: { script: "bad()" } },
      runtime({
        controller: ctrl,
        evalJson: vi.fn(async () => {
          throw new Error("webview eval failed");
        }),
      })
    );
    expect(out).toEqual({ ok: false, error: "webview eval failed" });
  });

  it("leaves module-level registries reset between tests", () => {
    __resetNativeBridgeForTest();
  });
});
