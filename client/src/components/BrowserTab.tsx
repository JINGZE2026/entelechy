import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import { logIgnored } from "../lib/log";
import { registerNativeController } from "../lib/nativeBrowserBridge";
import { isTauri, normalizeUrl, checkDomain, loadPrefs, type BrowserPolicy } from "../api";

/**
 * 工作区「网页」标签：对标 Trae / 豆包工作的内置浏览器。
 *  - 顶部 44px 浏览器工具条（前进/后退/刷新/地址胶囊/在系统浏览器打开）；
 *  - 下方原生 webview 铺满（由 Rust `browser_open` 挂在 main 窗口上，覆盖 `.ws-browser__canvas`）；
 *  - 非桌面环境（!isTauri）不渲染假 iframe，只展示安静的居中空态；
 *  - 每个工作区标签的地址与前进/后退历史保存在模块级 Map 中，切换标签可恢复；
 *  - 页面加载事件 `browser-loaded` 回写地址栏、加载动画与标签标题。
 */

export type BrowserTabPatch = { url?: string; title?: string };
type ToastFn = (msg: string, kind?: "ok" | "err" | "info") => void;

/** 单个网页标签的浏览状态（切换标签 / 卸载后仍保留）。 */
export interface BrowserHistoryState {
  entries: string[];
  index: number;
  title: string;
}

const tabStates = new Map<string, BrowserHistoryState>();

function createHistoryState(): BrowserHistoryState {
  return { entries: [], index: -1, title: "" };
}

export function getTabState(id: string): BrowserHistoryState | undefined {
  return tabStates.get(id);
}

export function ensureTabState(id: string): BrowserHistoryState {
  let state = tabStates.get(id);
  if (!state) {
    state = createHistoryState();
    tabStates.set(id, state);
  }
  return state;
}

/** 仅测试用：清空跨标签保留的浏览状态。 */
export function __resetBrowserTabStates(): void {
  tabStates.clear();
}

/** 纯函数：把新地址压入历史（丢弃当前索引之后的“前进”记录）。 */
export function pushHistory(state: BrowserHistoryState, url: string): BrowserHistoryState {
  const entries = state.index >= 0 ? state.entries.slice(0, state.index + 1) : [];
  entries.push(url);
  return { entries, index: entries.length - 1, title: state.title };
}

/** 纯函数：按 delta 在历史中前进/后退；越界返回 null。 */
export function stepHistory(
  state: BrowserHistoryState,
  delta: number
): { state: BrowserHistoryState; url: string } | null {
  const index = state.index + delta;
  if (index < 0 || index >= state.entries.length) return null;
  return { state: { ...state, index }, url: state.entries[index] };
}

/** 网址 → 便于展示的短标题（去掉 www.，非法时退回原文）。 */
export function hostTitle(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "") || url;
  } catch {
    return url || "";
  }
}

/** 输入是否像地址（带协议的 URL 或含点号的裸主机）；搜索词不算。 */
export function looksLikeAddress(raw: string): boolean {
  const value = raw.trim();
  if (!value) return false;
  if (/^https?:\/\//i.test(value)) return true;
  return !/\s/.test(value) && /[./]/.test(value);
}

async function invokeNative(cmd: string, args?: Record<string, unknown>): Promise<void> {
  const { invoke } = await import("@tauri-apps/api/core");
  await invoke(cmd, args);
}

/**
 * 串行化原生调用：离开网页标签的 `browser_close` 与再次进入的 `browser_open`
 * 可能紧挨着触发，串行队列保证 IPC 按调用顺序执行（先关后开，不会把刚创建的
 * webview 关掉，也不会因 label 已存在而空白）。
 */
let nativeQueue: Promise<unknown> = Promise.resolve();
function enqueueNative(cmd: string, args?: Record<string, unknown>): Promise<void> {
  const run = nativeQueue.then(() => invokeNative(cmd, args));
  nativeQueue = run.catch(() => undefined);
  return run;
}

type BrowserLoadedEvent = { url?: string; title?: string; phase?: string };

export interface BrowserTabProps {
  /** 当前激活的工作区网页标签 id；工作区切到其它类型标签时为 null。 */
  tabId: string | null;
  /** 网页标签是否正在显示（切到非网页标签时应关闭原生 webview）。 */
  active: boolean;
  /** 标签初始地址或搜索词（仅在首次打开该标签时使用）。 */
  initialUrl?: string;
  /** 把真实页面地址 / 标题同步回工作区标签（标题栏标签文案）。 */
  onTabMeta?: (patch: BrowserTabPatch) => void;
  toast?: ToastFn;
}

export default function BrowserTab({ tabId, active, initialUrl = "", onTabMeta, toast }: BrowserTabProps) {
  const native = isTauri();
  const [prefs] = useState<BrowserPolicy>(() => loadPrefs());
  const prefsRef = useRef(prefs);
  prefsRef.current = prefs;

  const [urlInput, setUrlInput] = useState("");
  const [pageUrl, setPageUrl] = useState("");
  const [loading, setLoading] = useState(false);
  const [historyVersion, setHistoryVersion] = useState(0);
  const bumpHistory = useCallback(() => setHistoryVersion((v) => v + 1), []);

  const canvasRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const pageUrlRef = useRef(pageUrl);
  pageUrlRef.current = pageUrl;
  const goRef = useRef<(raw?: string) => void>(() => undefined);
  const tabIdRef = useRef(tabId);
  tabIdRef.current = tabId;
  const activeRef = useRef(active);
  activeRef.current = active;
  const initialUrlRef = useRef(initialUrl);
  initialUrlRef.current = initialUrl;
  const onTabMetaRef = useRef(onTabMeta);
  onTabMetaRef.current = onTabMeta;
  const toastRef = useRef(toast);
  toastRef.current = toast;

  /** 已被打开 / 导航到的地址，避免 tab 切换与生命周期两个副作用重复导航。 */
  const lastRequestedRef = useRef("");
  /** 本次加载是否由我们主动发起（true 时把重定向结果写回当前历史项，而不是追加新项）。 */
  const expectLoadRef = useRef(false);
  const safetyRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const syncMeta = useCallback((patch: BrowserTabPatch) => {
    onTabMetaRef.current?.(patch);
  }, []);

  const startLoading = useCallback(() => {
    setLoading(true);
    if (safetyRef.current) clearTimeout(safetyRef.current);
    // 兜底：页面长时间未触发 finished（错误页 / 下载）时别让进度条永远转。
    safetyRef.current = setTimeout(() => setLoading(false), 15000);
  }, []);

  const stopLoading = useCallback(() => {
    if (safetyRef.current) {
      clearTimeout(safetyRef.current);
      safetyRef.current = null;
    }
    setLoading(false);
  }, []);

  const rect = useCallback(() => {
    const el = canvasRef.current;
    if (!el) return null;
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) return null;
    return { x: r.left, y: r.top, w: r.width, h: r.height };
  }, []);

  /** 读取某标签的当前地址；首次进入时把 initialUrl 归一化后记入历史。 */
  const targetForTab = useCallback((id: string, raw: string): string => {
    const state = ensureTabState(id);
    const existing = state.index >= 0 ? state.entries[state.index] : "";
    if (existing) return existing;
    const input = raw.trim();
    if (!input) return "";
    const full = normalizeUrl(input, prefsRef.current.searchEngine);
    const blocked = checkDomain(full, prefsRef.current);
    if (blocked) {
      toastRef.current?.(blocked, "err");
      return "";
    }
    const next = pushHistory(state, full);
    state.entries = next.entries;
    state.index = next.index;
    state.title = hostTitle(full);
    return full;
  }, []);

  const history = useMemo(() => {
    void historyVersion;
    return tabId ? getTabState(tabId) : undefined;
  }, [tabId, historyVersion]);
  const canBack = Boolean(history && history.index > 0);
  const canForward = Boolean(history && history.index >= 0 && history.index < history.entries.length - 1);

  // ---- 1. 切换标签（或首次挂载）：把地址栏 / 状态同步为该标签的页面 ----
  useEffect(() => {
    if (!tabId) return;
    const hadTitle = Boolean(getTabState(tabId)?.title);
    const target = targetForTab(tabId, initialUrlRef.current);
    const state = ensureTabState(tabId);
    const current = target || (state.index >= 0 ? state.entries[state.index] : "");
    setPageUrl(current);
    setUrlInput(current);
    if (target) {
      // 首次进入：地址输入立即把标签标题归一化为域名，搜索词保留工作区给出的查询标题；
      // 已有真实页面标题的标签在切换回来时只同步地址，不覆盖标题。
      if (!hadTitle && looksLikeAddress(initialUrlRef.current)) {
        syncMeta({ url: target, title: hostTitle(target) });
      } else {
        syncMeta({ url: target });
      }
    }
    bumpHistory();
  }, [tabId, targetForTab, syncMeta, bumpHistory]);

  // ---- 2. 监听原生加载事件：停止转圈、同步地址栏与重定向后的 URL / 标题 ----
  useEffect(() => {
    if (!native) return;
    let disposed = false;
    let unlisten: (() => void) | null = null;

    const onLoaded = (payload: BrowserLoadedEvent) => {
      const phase = payload?.phase;
      if (phase === "started") {
        startLoading();
        return;
      }
      if (phase !== "finished") return;
      stopLoading();
      const id = tabIdRef.current;
      if (!id) return;
      const state = ensureTabState(id);
      const rawUrl = (payload.url || "").trim();
      const settled = rawUrl && rawUrl !== "about:blank" ? rawUrl : state.index >= 0 ? state.entries[state.index] : "";
      const title = (payload.title || "").trim();
      if (settled) {
        if (expectLoadRef.current) {
          // 我们主动发起的导航：重定向后的最终地址覆盖当前历史项。
          expectLoadRef.current = false;
          if (state.index >= 0) state.entries[state.index] = settled;
        } else if (state.index < 0 || state.entries[state.index] !== settled) {
          // 页面内点击链接 / 表单提交：追加一条历史。
          const next = pushHistory(state, settled);
          state.entries = next.entries;
          state.index = next.index;
        }
        state.title = title || hostTitle(settled);
        if (tabIdRef.current === id) {
          setPageUrl(settled);
          if (document.activeElement !== inputRef.current) setUrlInput(settled);
        }
        syncMeta({ url: settled, title: state.title });
        bumpHistory();
      } else if (title) {
        state.title = title;
        syncMeta({ title });
      }
    };

    void (async () => {
      try {
        const { listen } = await import("@tauri-apps/api/event");
        const off = await listen<BrowserLoadedEvent>("browser-loaded", (event) => onLoaded(event.payload || {}));
        if (disposed) off();
        else unlisten = off;
      } catch (err) {
        logIgnored("browser_loaded_listen", err);
      }
    })();

    return () => {
      disposed = true;
      if (unlisten) unlisten();
    };
  }, [native, startLoading, stopLoading, syncMeta, bumpHistory]);

  // ---- 3. 进入 / 离开网页标签：创建（或复用）原生 webview；离开即关闭 ----
  useEffect(() => {
    if (!native || !active) return;
    let raf = 0;
    let attempts = 0;
    let stopped = false;

    const open = () => {
      if (stopped) return;
      const id = tabIdRef.current;
      if (!id) return;
      const target = targetForTab(id, initialUrlRef.current);
      if (!target) return;
      const box = rect();
      if (!box) {
        // 布局尚未稳定（刚切到网页标签）：等下一帧再量，最多重试 10 帧。
        attempts += 1;
        if (attempts <= 10) raf = requestAnimationFrame(open);
        return;
      }
      expectLoadRef.current = true;
      lastRequestedRef.current = target;
      startLoading();
      enqueueNative("browser_open", { url: target, ...box }).catch((err) => {
        logIgnored("browser_open", err);
        stopLoading();
        toastRef.current?.("内置浏览器打开失败", "err");
      });
    };
    open();

    return () => {
      stopped = true;
      cancelAnimationFrame(raf);
      lastRequestedRef.current = "";
      expectLoadRef.current = false;
      stopLoading();
      void enqueueNative("browser_close", {}).catch((err) => logIgnored("browser_close", err));
    };
  }, [native, active, targetForTab, rect, startLoading, stopLoading]);

  // ---- 4. 在两个网页标签之间切换：webview 保持存活，只导航到另一个标签的地址 ----
  useEffect(() => {
    if (!native || !active || !tabId) return;
    const target = targetForTab(tabId, initialUrlRef.current);
    if (!target) return;
    if (lastRequestedRef.current === target) return;
    expectLoadRef.current = true;
    lastRequestedRef.current = target;
    startLoading();
    enqueueNative("browser_navigate", { url: target }).catch((err) => {
      logIgnored("browser_navigate", err);
      stopLoading();
    });
  }, [native, active, tabId, targetForTab, startLoading, stopLoading]);

  // ---- 5. 原生 webview 位置 / 尺寸跟随画布（侧栏收起展开、窗口缩放等布局变化） ----
  useEffect(() => {
    if (!native || !active) return;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const sync = () => {
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => {
        const box = rect();
        if (box) void enqueueNative("browser_set_bounds", box).catch((err) => logIgnored("browser_set_bounds", err));
      }, 120);
    };
    const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(sync) : null;
    if (observer && canvasRef.current) observer.observe(canvasRef.current);
    window.addEventListener("resize", sync);
    sync();
    return () => {
      if (timer) clearTimeout(timer);
      observer?.disconnect();
      window.removeEventListener("resize", sync);
    };
  }, [native, active, rect]);

  useEffect(() => {
    return () => {
      if (safetyRef.current) clearTimeout(safetyRef.current);
    };
  }, []);

  // ---- 用户动作：地址栏回车 / 前进后退 / 刷新 / 系统浏览器打开 ----
  const go = (raw?: string) => {
    const input = (raw ?? urlInput).trim();
    if (!input) return;
    const full = normalizeUrl(input, prefsRef.current.searchEngine);
    const blocked = checkDomain(full, prefsRef.current);
    if (blocked) {
      toastRef.current?.(blocked, "err");
      setUrlInput(pageUrl);
      inputRef.current?.blur();
      return;
    }
    const id = tabIdRef.current;
    if (!id) return;
    const state = ensureTabState(id);
    const next = pushHistory(state, full);
    state.entries = next.entries;
    state.index = next.index;
    state.title = hostTitle(full);
    setPageUrl(full);
    setUrlInput(full);
    syncMeta({ url: full, title: state.title });
    bumpHistory();
    inputRef.current?.blur();
    if (native && activeRef.current) {
      expectLoadRef.current = true;
      lastRequestedRef.current = full;
      startLoading();
      enqueueNative("browser_navigate", { url: full }).catch((err) => {
        logIgnored("browser_navigate", err);
        stopLoading();
      });
    }
  };

  const step = (delta: number) => {
    const id = tabIdRef.current;
    if (!id) return;
    const state = ensureTabState(id);
    const moved = stepHistory(state, delta);
    if (!moved) return;
    state.index = moved.state.index;
    state.title = hostTitle(moved.url);
    const url = moved.url;
    setPageUrl(url);
    setUrlInput(url);
    syncMeta({ url, title: state.title });
    bumpHistory();
    if (native && activeRef.current) {
      expectLoadRef.current = true;
      lastRequestedRef.current = url;
      startLoading();
      enqueueNative("browser_navigate", { url }).catch((err) => {
        logIgnored("browser_navigate", err);
        stopLoading();
      });
    }
  };

  const reload = () => {
    if (!pageUrl) return;
    if (!native || !activeRef.current) return;
    expectLoadRef.current = true;
    startLoading();
    enqueueNative("browser_nav", { action: "reload" }).catch((err) => {
      logIgnored("browser_reload", err);
      stopLoading();
    });
  };

  goRef.current = go;

  // ---- 6. 前端中继：把当前激活网页标签的控制句柄暴露给 Agent 工具链路 ----
  useEffect(() => {
    if (!native || !active || !tabId) return;
    registerNativeController({
      tabId,
      navigate: (url: string) => goRef.current(url),
      currentUrl: () => pageUrlRef.current,
    });
    return () => registerNativeController(null);
  }, [native, active, tabId]);

  const openExternal = () => {
    const target = pageUrl || urlInput.trim();
    if (!target) {
      toastRef.current?.("请先打开一个网页", "info");
      return;
    }
    if (native) {
      enqueueNative("open_external_url", { url: target }).catch((err) => {
        logIgnored("open_external_url", err);
        toastRef.current?.("无法在系统浏览器打开该链接", "err");
      });
      return;
    }
    window.open(target, "_blank", "noopener,noreferrer");
  };

  return (
    <div className="ws-browser">
      <div className="ws-browser__chrome">
        <button
          type="button"
          className="ws-browser__btn"
          onClick={() => step(-1)}
          disabled={!canBack}
          title="后退"
          aria-label="后退"
        >
          <Icon name="arrowLeft" size={16} />
        </button>
        <button
          type="button"
          className="ws-browser__btn"
          onClick={() => step(1)}
          disabled={!canForward}
          title="前进"
          aria-label="前进"
        >
          <Icon name="arrowRight" size={16} />
        </button>
        <button
          type="button"
          className={`ws-browser__btn ws-browser__reload${loading ? " is-loading" : ""}`}
          onClick={reload}
          disabled={!pageUrl}
          title="刷新"
          aria-label="刷新"
        >
          <Icon name="refresh" size={15} />
        </button>
        <form
          className="ws-browser__pill"
          onSubmit={(e) => {
            e.preventDefault();
            go();
          }}
        >
          <span className="ws-browser__pill-ic" aria-hidden="true">
            <Icon name={pageUrl.startsWith("https://") ? "lock" : "globe"} size={14} />
          </span>
          <input
            ref={inputRef}
            className="ws-browser__url"
            value={urlInput}
            onChange={(e) => setUrlInput(e.target.value)}
            onFocus={(e) => e.currentTarget.select()}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                go();
              } else if (e.key === "Escape") {
                e.preventDefault();
                setUrlInput(pageUrl);
                e.currentTarget.blur();
              }
            }}
            placeholder="搜索或输入网址"
            aria-label="地址栏"
            spellCheck={false}
            autoComplete="off"
          />
        </form>
        <button
          type="button"
          className="ws-browser__btn"
          onClick={openExternal}
          title="在系统浏览器打开"
          aria-label="在系统浏览器打开"
        >
          <Icon name="externalLink" size={15} />
        </button>
        {loading && <div className="ws-browser__progress" aria-hidden="true" />}
      </div>
      {/* 原生 webview 覆盖这块画布；非桌面环境只显示空态，不渲染假 iframe。 */}
      <div className="ws-browser__canvas" ref={canvasRef}>
        {!native && (
          <div className="ws-browser__empty">
            <span className="ws-browser__empty-ic">
              <Icon name="globe" size={24} />
            </span>
            <strong className="ws-browser__empty-title">内置浏览器仅在桌面应用中可用</strong>
            <p className="ws-browser__empty-sub">{pageUrl || "在桌面端输入网址或搜索内容，即可在标签页内浏览真实网页。"}</p>
            <button type="button" className="ws-browser__empty-btn" onClick={openExternal}>
              <Icon name="externalLink" size={14} />
              在系统浏览器打开
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
