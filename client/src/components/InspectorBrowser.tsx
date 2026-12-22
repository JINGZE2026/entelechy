import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import { logIgnored } from "../lib/log";
import {
  tauriInvoke,
  isTauri,
  getBrowserStatus,
  browserInstall,
  getBrowserPolicy,
  saveBrowserPolicy,
  type BrowserStatus,
} from "../api";

type ToastFn = (msg: string, kind?: "ok" | "err" | "info") => void;

const QUICK_LINKS = ["example.com", "wikipedia.org", "github.com", "baidu.com"];

type BrowserTab = {
  id: string;
  title: string;
  url: string;
  history: string[];
  index: number;
};

function makeTab(): BrowserTab {
  return {
    id: `tab_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
    title: "新标签页",
    url: "",
    history: [],
    index: -1,
  };
}

function storageKey(sessionId?: string | null): string {
  return `entelechy_browser_tabs_v1:${sessionId || "default"}`;
}

function loadTabs(sessionId?: string | null): BrowserTab[] {
  try {
    const raw = window.localStorage.getItem(storageKey(sessionId));
    if (!raw) return [makeTab()];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed) || parsed.length === 0) return [makeTab()];
    const valid = parsed
      .filter((item) => item && typeof item.id === "string")
      .slice(0, 8)
      .map((item) => ({
        id: String(item.id),
        title: typeof item.title === "string" ? item.title : "新标签页",
        url: typeof item.url === "string" ? item.url : "",
        history: Array.isArray(item.history) ? item.history.filter((u: unknown) => typeof u === "string") : [],
        index: typeof item.index === "number" ? item.index : -1,
      }));
    return valid.length ? valid : [makeTab()];
  } catch (err) {
    logIgnored("load_browser_tabs", err);
    return [makeTab()];
  }
}

type SearchEngine = "bing" | "baidu" | "google";
type BrowserPermission = "ask" | "read_only" | "allow";

type BrowserPrefs = {
  homepage: string;
  searchEngine: SearchEngine;
  permission: BrowserPermission;
  allowDomains: string;
  blockDomains: string;
};

const PREFS_KEY = "entelechy_browser_settings_v1";
const DEFAULT_PREFS: BrowserPrefs = {
  homepage: "",
  searchEngine: "bing",
  permission: "ask",
  allowDomains: "",
  blockDomains: "",
};
const SEARCH_ENDPOINTS: Record<SearchEngine, string> = {
  bing: "https://www.bing.com/search?q=",
  baidu: "https://www.baidu.com/s?wd=",
  google: "https://www.google.com/search?q=",
};

function loadPrefs(): BrowserPrefs {
  try {
    const raw = window.localStorage.getItem(PREFS_KEY);
    if (!raw) return { ...DEFAULT_PREFS };
    const parsed = JSON.parse(raw);
    return {
      homepage: typeof parsed.homepage === "string" ? parsed.homepage : "",
      searchEngine: ["bing", "baidu", "google"].includes(parsed.searchEngine) ? parsed.searchEngine : "bing",
      permission: ["ask", "read_only", "allow"].includes(parsed.permission) ? parsed.permission : "ask",
      allowDomains: typeof parsed.allowDomains === "string" ? parsed.allowDomains : "",
      blockDomains: typeof parsed.blockDomains === "string" ? parsed.blockDomains : "",
    };
  } catch (err) {
    logIgnored("load_browser_prefs", err);
    return { ...DEFAULT_PREFS };
  }
}

function normalizeUrl(raw: string, engine: SearchEngine = "bing"): string {
  const u = raw.trim();
  if (/^https?:\/\//i.test(u)) return u;
  // Treat whitespace or bare words as search queries; otherwise assume a host.
  if (/\s/.test(u) || !/[./]/.test(u)) {
    return `${SEARCH_ENDPOINTS[engine] || SEARCH_ENDPOINTS.bing}${encodeURIComponent(u)}`;
  }
  return `https://${u}`;
}

function parseDomainList(value: string): string[] {
  return value.split(/[\n,，\s]+/).map((s) => s.trim().replace(/^www\./i, "").toLowerCase()).filter(Boolean);
}

/** Domain policy guard for the in-app browser shell (block list + optional allow list). */
function checkDomain(url: string, prefs: BrowserPrefs): string | null {
  try {
    const host = new URL(url).hostname.replace(/^www\./i, "").toLowerCase();
    const blocked = parseDomainList(prefs.blockDomains);
    if (blocked.some((d) => host === d || host.endsWith(`.${d}`))) {
      return `域名 ${host} 在阻止列表中，已拦截`;
    }
    const allow = parseDomainList(prefs.allowDomains);
    if (allow.length > 0 && !allow.some((d) => host === d || host.endsWith(`.${d}`))) {
      return `域名 ${host} 不在允许列表中，已拦截`;
    }
    return null;
  } catch {
    return null;
  }
}

function hostTitle(url: string): string {
  try {
    const u = new URL(url);
    return u.hostname.replace(/^www\./, "") || url;
  } catch {
    return url || "新标签页";
  }
}

export default function InspectorBrowser({
  toast,
  sessionId,
  request,
}: {
  toast: ToastFn;
  sessionId?: string | null;
  request?: { url: string; nonce: number } | null;
}) {
  const [tabs, setTabs] = useState<BrowserTab[]>(() => loadTabs(sessionId));
  const [activeId, setActiveId] = useState<string>(() => tabs[0].id);
  const [urlInput, setUrlInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [prefs, setPrefs] = useState<BrowserPrefs>(() => loadPrefs());
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [status, setStatus] = useState<BrowserStatus | null>(null);
  const [statusLoading, setStatusLoading] = useState(false);
  const [installing, setInstalling] = useState(false);
  const canvasRef = useRef<HTMLDivElement>(null);
  const native = isTauri();
  const loadedOnceRef = useRef(false);
  const prefsRef = useRef(prefs);
  prefsRef.current = prefs;

  const active = useMemo(
    () => tabs.find((t) => t.id === activeId) || tabs[0],
    [tabs, activeId]
  );

  // Restore the per-conversation tab workspace when switching sessions.
  useEffect(() => {
    const loaded = loadTabs(sessionId);
    setTabs(loaded);
    setActiveId(loaded[0].id);
    setUrlInput(loaded[0].url);
  }, [sessionId]);

  useEffect(() => {
    setUrlInput(active?.url || "");
  }, [active?.id, active?.url]);

  // External requests (e.g. BrowserToolCard "在工作台打开") open a fresh tab.
  useEffect(() => {
    if (!request?.url) return;
    const full = normalizeUrl(request.url, prefsRef.current.searchEngine);
    const blocked = checkDomain(full, prefsRef.current);
    if (blocked) {
      toast(blocked, "err");
      return;
    }
    const nt = makeTab();
    nt.url = full;
    nt.title = hostTitle(full);
    nt.history = [full];
    nt.index = 0;
    setTabs((prev) => [...prev, nt]);
    setActiveId(nt.id);
    setUrlInput(full);
  }, [request?.nonce, request?.url, toast]);

  useEffect(() => {
    try {
      window.localStorage.setItem(storageKey(sessionId), JSON.stringify(tabs.slice(0, 8)));
    } catch (err) {
      logIgnored("persist_browser_tabs", err);
    }
  }, [tabs, sessionId]);

  const policySyncedRef = useRef(false);

  // Backend policy is the single source of truth for Agent tools; seed it once
  // from the local UI cache when no backend policy exists yet.
  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const remote = await getBrowserPolicy();
        if (cancelled) return;
        if (remote.configured) {
          setPrefs((cur) => ({
            homepage: remote.homepage ?? cur.homepage,
            searchEngine: remote.searchEngine ?? cur.searchEngine,
            permission: remote.permission ?? cur.permission,
            allowDomains: remote.allowDomains ?? cur.allowDomains,
            blockDomains: remote.blockDomains ?? cur.blockDomains,
          }));
        } else {
          await saveBrowserPolicy(prefsRef.current);
        }
        policySyncedRef.current = true;
      } catch (err) {
        logIgnored("sync_browser_policy", err);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    try {
      window.localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
    } catch (err) {
      logIgnored("persist_browser_prefs", err);
    }
    if (!policySyncedRef.current) return;
    const timer = window.setTimeout(() => {
      saveBrowserPolicy(prefs).catch((err) => logIgnored("save_browser_policy", err));
    }, 350);
    return () => window.clearTimeout(timer);
  }, [prefs]);

  const refreshStatus = useCallback(async () => {
    setStatusLoading(true);
    try {
      setStatus(await getBrowserStatus());
    } catch (err) {
      logIgnored("browser_status", err);
      setStatus(null);
    } finally {
      setStatusLoading(false);
    }
  }, []);

  useEffect(() => {
    if (settingsOpen) void refreshStatus();
  }, [settingsOpen, refreshStatus]);

  const installBrowser = async () => {
    setInstalling(true);
    try {
      const res = await browserInstall();
      toast(res.message || (res.ok ? "浏览器引擎已安装" : "安装未完成"), res.ok ? "ok" : "err");
      await refreshStatus();
    } catch (err: any) {
      toast(`安装失败：${String(err?.message || err)}`, "err");
    } finally {
      setInstalling(false);
    }
  };

  const bounds = useCallback(() => {
    const el = canvasRef.current;
    if (!el) return null;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return null;
    return { x: r.x, y: r.y, w: r.width, h: r.height };
  }, []);

  // Pre-create the webview (loads about:blank) as soon as the panel mounts,
  // so subsequent navigations only swap the URL — no cold-start penalty.
  useEffect(() => {
    if (!native) return;
    const b = bounds();
    if (!b) return;
    tauriInvoke("open_browser", { url: "about:blank", ...b });
  }, [bounds, native]);

  // Keep bounds in sync + listen for page-load events.
  useEffect(() => {
    if (!native) return;
    let unlisten: (() => void) | null = null;
    let timer: ReturnType<typeof setTimeout> | null = null;

    (async () => {
      const { listen } = await import("@tauri-apps/api/event");
      unlisten = await listen("browser-loaded", () => {
        if (loadedOnceRef.current) setLoading(false);
        loadedOnceRef.current = true;
      });
    })();

    // Debounce resize: drag-triggered callbacks can fire dozens of times per
    // second; only reposition every ~150 ms.
    const sync = () => {
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => {
        const b = bounds();
        if (b) tauriInvoke("set_browser_bounds", b);
      }, 150);
    };
    const ro = new ResizeObserver(sync);
    if (canvasRef.current) ro.observe(canvasRef.current);
    window.addEventListener("resize", sync);

    return () => {
      if (timer) clearTimeout(timer);
      ro.disconnect();
      window.removeEventListener("resize", sync);
      if (unlisten) unlisten();
      tauriInvoke("close_browser", {});
    };
  }, [bounds, native]);

  // Navigate the native webview whenever the active tab (or its URL) changes.
  const activeIdForNav = active?.id;
  const activeUrlForNav = active?.url;
  useEffect(() => {
    if (!native || !activeIdForNav) return;
    setLoading(true);
    tauriInvoke("navigate_browser", { url: activeUrlForNav || "about:blank" }).catch((err) => {
      logIgnored("navigate_browser", err);
      setLoading(false);
    });
    const safety = setTimeout(() => setLoading(false), 1200);
    return () => clearTimeout(safety);
  }, [native, activeIdForNav, activeUrlForNav]);

  const updateActive = (fn: (tab: BrowserTab) => BrowserTab) => {
    if (!active) return;
    setTabs((prev) => prev.map((t) => (t.id === active.id ? fn(t) : t)));
  };

  const go = (raw?: string) => {
    const input = (raw ?? urlInput).trim();
    if (!input) return;
    const full = normalizeUrl(input, prefs.searchEngine);
    const blocked = checkDomain(full, prefs);
    if (blocked) {
      toast(blocked, "err");
      return;
    }
    const title = hostTitle(full);
    setUrlInput(full);
    updateActive((tab) => {
      const history = tab.index >= 0 ? tab.history.slice(0, tab.index + 1) : [];
      history.push(full);
      return { ...tab, url: full, title, history, index: history.length - 1 };
    });
    if (!native) {
      toast("原生浏览器仅在桌面应用内可用", "err");
    }
  };

  const step = (delta: number) => {
    if (!active) return;
    const nextIndex = active.index + delta;
    if (nextIndex < 0 || nextIndex >= active.history.length) return;
    const nextUrl = active.history[nextIndex];
    setUrlInput(nextUrl);
    setTabs((prev) =>
      prev.map((t) =>
        t.id === active.id
          ? { ...t, url: nextUrl, index: nextIndex, title: hostTitle(nextUrl) }
          : t
      )
    );
  };

  const reload = () => {
    if (!active?.url) return;
    if (!native) return;
    setLoading(true);
    tauriInvoke("browser_nav", { action: "reload" }).catch((err) => {
      logIgnored("reload_browser", err);
      setLoading(false);
    });
    setTimeout(() => setLoading(false), 1200);
  };

  const addTab = () => {
    const nt = makeTab();
    setTabs((prev) => [...prev, nt]);
    setActiveId(nt.id);
    setUrlInput("");
  };

  const closeTab = (id: string) => {
    const idx = tabs.findIndex((t) => t.id === id);
    const rest = tabs.filter((t) => t.id !== id);
    if (rest.length === 0) {
      const nt = makeTab();
      setTabs([nt]);
      setActiveId(nt.id);
      setUrlInput("");
      return;
    }
    setTabs(rest);
    if (id === activeId) {
      const next = rest[Math.min(idx, rest.length - 1)];
      setActiveId(next.id);
      setUrlInput(next.url);
    }
  };

  const switchTab = (id: string) => {
    setActiveId(id);
    const tab = tabs.find((t) => t.id === id);
    if (tab) setUrlInput(tab.url);
  };

  const openExternal = () => {
    if (!active?.url) {
      toast("请先打开一个网页", "info");
      return;
    }
    if (native) {
      tauriInvoke("open_external_url", { url: active.url }).catch((err) => {
        logIgnored("open_external_url", err);
        toast("无法在系统浏览器打开该链接", "err");
      });
    } else {
      window.open(active.url, "_blank", "noopener,noreferrer");
    }
  };

  const canBack = Boolean(active && active.index > 0);
  const canForward = Boolean(active && active.history.length > 0 && active.index < active.history.length - 1);

  return (
    <div className="ib-panel">
      <div className="ib-tabs" role="tablist" aria-label="浏览器标签页">
        {tabs.map((tab) => (
          <div key={tab.id} className={`ib-tab${tab.id === active?.id ? " is-active" : ""}`}>
            <button
              type="button"
              role="tab"
              aria-selected={tab.id === active?.id}
              className="ib-tab__btn"
              onClick={() => switchTab(tab.id)}
              title={tab.url || tab.title}
            >
              <Icon name="globe" size={12} />
              <span>{tab.url ? hostTitle(tab.url) : tab.title}</span>
            </button>
            <button
              type="button"
              className="ib-tab__close"
              aria-label="关闭标签页"
              title="关闭标签页"
              onClick={() => closeTab(tab.id)}
            >
              <Icon name="x" size={11} />
            </button>
          </div>
        ))}
        <button type="button" className="ib-tab__new" aria-label="新建标签页" title="新建标签页" onClick={addTab}>
          <Icon name="plus" size={13} />
        </button>
        <button
          type="button"
          className={`ib-settings-btn${settingsOpen ? " is-on" : ""}`}
          aria-label="浏览器设置"
          title="浏览器设置"
          onClick={() => setSettingsOpen((o) => !o)}
        >
          <Icon name="settings" size={13} />
        </button>
      </div>

      <div className="ib-chrome">
        <div className="ib-nav">
          <span className="ib-lights"><i className="r" /><i className="y" /><i className="g" /></span>
          <button type="button" className="ib-navbtn" onClick={() => step(-1)} disabled={!canBack} title="后退" aria-label="后退">
            <Icon name="arrowLeft" size={14} />
          </button>
          <button type="button" className="ib-navbtn" onClick={() => step(1)} disabled={!canForward} title="前进" aria-label="前进">
            <Icon name="arrowRight" size={14} />
          </button>
          <button type="button" className="ib-navbtn" onClick={reload} disabled={!active?.url} title="刷新" aria-label="刷新">
            <Icon name="refresh" size={13} />
          </button>
          <input
            className="ib-url"
            placeholder="搜索或输入网址…"
            value={urlInput}
            onChange={(e) => setUrlInput(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && go()}
            spellCheck={false}
            aria-label="地址栏"
          />
          <button type="button" className="ib-go" onClick={() => go()} title="打开" aria-label="打开" disabled={loading}>
            {loading ? <Icon name="spinner" size={13} className="spin" /> : <Icon name="arrowRight" size={13} />}
          </button>
          <button type="button" className="ib-navbtn" onClick={openExternal} title="在系统浏览器打开" aria-label="在系统浏览器打开">
            <Icon name="externalLink" size={13} />
          </button>
        </div>
      </div>

      {settingsOpen && (
        <div className="ib-settings" aria-label="浏览器设置">
          <div className="ib-settings__row">
            <span className="ib-settings__label">引擎状态</span>
            <div className="ib-settings__status">
              <span className={`ib-settings__badge${status?.available && status?.browser_installed ? " is-ok" : " is-warn"}`}>
                {statusLoading ? "检测中…" : status ? (status.available ? (status.browser_installed ? "就绪" : "需安装 Chromium") : "不可用") : "未知"}
              </span>
              {status && (
                <span className="ib-settings__msg" title={status.message}>
                  {status.message || (status.browser_installed ? "Chromium 已安装" : "尚未安装 Chromium")}
                </span>
              )}
              <button type="button" className="wbp-iconbtn" onClick={() => void refreshStatus()} disabled={statusLoading} title="刷新状态" aria-label="刷新浏览器状态">
                <Icon name="refresh" size={12} className={statusLoading ? "spin" : ""} />
              </button>
            </div>
          </div>
          {status && (!status.available || !status.browser_installed) && (
            <button type="button" className="btn primary ib-settings__install" onClick={() => void installBrowser()} disabled={installing}>
              <Icon name="download" size={13} /> {installing ? "正在安装 Chromium…" : "一键安装 Chromium"}
            </button>
          )}
          <div className="ib-settings__grid">
            <label>
              <span>默认主页</span>
              <input
                value={prefs.homepage}
                onChange={(e) => setPrefs((p) => ({ ...p, homepage: e.target.value }))}
                placeholder="https://example.com"
                spellCheck={false}
              />
            </label>
            <label>
              <span>搜索引擎</span>
              <select value={prefs.searchEngine} onChange={(e) => setPrefs((p) => ({ ...p, searchEngine: e.target.value as SearchEngine }))}>
                <option value="bing">Bing</option>
                <option value="baidu">百度</option>
                <option value="google">Google</option>
              </select>
            </label>
            <label>
              <span>自动化权限策略</span>
              <select value={prefs.permission} onChange={(e) => setPrefs((p) => ({ ...p, permission: e.target.value as BrowserPermission }))}>
                <option value="ask">每次操作确认</option>
                <option value="read_only">只读自动允许</option>
                <option value="allow">全部允许（谨慎）</option>
              </select>
            </label>
            <label>
              <span>允许域名（留空不限制）</span>
              <input
                value={prefs.allowDomains}
                onChange={(e) => setPrefs((p) => ({ ...p, allowDomains: e.target.value }))}
                placeholder="example.com, docs.example.com"
                spellCheck={false}
              />
            </label>
            <label>
              <span>阻止域名</span>
              <input
                value={prefs.blockDomains}
                onChange={(e) => setPrefs((p) => ({ ...p, blockDomains: e.target.value }))}
                placeholder="blocked.test, ads.example"
                spellCheck={false}
              />
            </label>
          </div>
          <div className="ib-settings__hint">域名允许/阻止列表对工作台浏览器导航立即生效；自动化权限策略会保存到本机，供后续与 Agent 浏览动作联动。</div>
        </div>
      )}

      {/* ---- canvas: native webview overlays this region ---- */}
      <div className="ib-canvas" ref={canvasRef}>
        {!native && (
          <div className="ib-quickstart">
            <span className="ib-qs-ic"><Icon name="globe" size={20} /></span>
            <strong>浏览器工作台</strong>
            <p>桌面应用内使用 Tauri 原生 WebView 渲染真实网页；网页端预览仅展示浏览器壳。</p>
            <div className="ib-quicklinks">
              {prefs.homepage && (
                <button type="button" className="ib-quicklink ib-quicklink--home" onClick={() => { setUrlInput(prefs.homepage); go(prefs.homepage); }}>
                  打开主页
                </button>
              )}
              {QUICK_LINKS.map((link) => (
                <button
                  key={link}
                  type="button"
                  className="ib-quicklink"
                  onClick={() => { setUrlInput(link); go(link); }}
                >
                  {link}
                </button>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
