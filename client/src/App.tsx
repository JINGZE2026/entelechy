import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { invoke } from "@tauri-apps/api/core";
import { open as openDialog } from "@tauri-apps/plugin-dialog";
import Sidebar from "./components/Sidebar";
import ChatPanel from "./components/ChatPanel";
import type { RunMetrics } from "./components/RunMetricsBar";
import TopBar, { type ModelInfo } from "./components/TopBar";
import CommandPalette, { type Cmd } from "./components/CommandPalette";
import ConfirmDialog from "./components/ConfirmDialog";
import { ToastProvider, useToast } from "./components/Toast";
import Splash from "./components/Splash";
import Rail, { getRailItems, type ViewId } from "./components/Rail";
import WorkspaceTabBar from "./components/WorkspaceTabBar";
import NewTabPage from "./components/NewTabPage";
import ArtifactPreview from "./components/ArtifactPreview";
import BrowserTab from "./components/BrowserTab";
import FilesTab from "./components/workbench/FilesTab";
import TerminalTab from "./components/workbench/TerminalTab";
import { t as tr, tf, useLocale } from "./i18n/strings";
import { Icon } from "./lib/icons";
import { uuid } from "./lib/id";
import { turnsFromRuns } from "./lib/replay";
import { logIgnored } from "./lib/log";
import { setNativeBrowserHost, startNativeBrowserBridge } from "./lib/nativeBrowserBridge";
import { narrativeFromPlan } from "./lib/activity";
import { useTheme } from "./hooks/useTheme";
import { useWorkbench } from "./hooks/useWorkbench";
import { useWorkspaceTabs } from "./hooks/useWorkspaceTabs";
import { useUpdateCheck } from "./hooks/useUpdateCheck";
import { useStreamBatch } from "./hooks/useStreamBatch";
import * as api from "./api";
import type { PendingApproval } from "./api";
import type {
  BackgroundTask,
  BackgroundTaskEvent,
  ConfigResp,
  ConnState,
  CostResp,
  MessageItem,
  SessionItem,
  SkillItem,
  StreamEvent,
  ToolInfo,
  Turn,
  TurnFailure,
} from "./types";

// Deep-research intent: explicit phrases or the suggestion card (`research:`).
const RESEARCH_RE = /深度研究|深度调研|调研报告|研究报告|研究一下|做个?研究|research/i;

/** 网页标签标题：域名优先，搜索词等退回原文（过长截断）。 */
function browserTabTitle(input: string): string {
  const raw = input.trim();
  if (!raw) return tr("ws.tab.browser");
  if (!/\s/.test(raw) && raw.includes(".")) {
    try {
      const parsed = new URL(/^[a-z][a-z0-9+.-]*:\/\//i.test(raw) ? raw : `https://${raw}`);
      const host = parsed.hostname.replace(/^www\./, "");
      if (host) return host;
    } catch {
      /* 非法 URL：退回原始文本 */
    }
  }
  return raw.length > 16 ? `${raw.slice(0, 15)}…` : raw;
}

function classifyFailure(err: unknown): TurnFailure {
  if (err instanceof api.ApiError) {
    if (err.kind === "auth" || err.status === 401 || err.status === 403) {
      return { kind: "auth", message: err.message, status: err.status, base: err.base };
    }
    if (err.kind === "network" || err.kind === "timeout") {
      return { kind: err.kind, message: err.message, base: err.base };
    }
    return { kind: "other", message: err.message, base: err.base };
  }
  const anyErr = err as { message?: string } | null;
  return { kind: "other", message: String(anyErr?.message || err) };
}

// Heavy panels are code-split and loaded on demand.
const SettingsPanel = lazy(() => import("./components/SettingsPanel"));
const ResearchOutlineModal = lazy(() => import("./components/ResearchOutlineModal"));
const AutomationsPanel = lazy(() => import("./components/AutomationsPanel"));
const SkillsPanel = lazy(() => import("./components/SkillsPanel"));
const GatewayPanel = lazy(() => import("./components/GatewayPanel"));
const EvolutionPanel = lazy(() => import("./components/EvolutionPanel"));
const TaskCenterPanel = lazy(() => import("./components/TaskCenterPanel"));
const TracePanel = lazy(() => import("./components/TracePanel"));

function Shell() {
  const toast = useToast();
  // Re-render the shell (top bar, rail, sidebar, palette entries) on locale change.
  useLocale();
  const railItems = getRailItems();

  // Render the workspace immediately in the desktop shell. The sidecar uses
  // a stable loopback port by default; Rust may replace it with a configured
  // URL once the backend is ready. Keeping a usable base here prevents a
  // full-screen splash from masking the product while the sidecar boots.
  const [apiBase, setApiBase] = useState<string>(() =>
    api.isTauri() ? "http://127.0.0.1:18755" : api.getApiBase()
  );
  const [conn, setConn] = useState<ConnState>("unknown");
  const [needsSetup, setNeedsSetup] = useState(false);
  const [connError, setConnError] = useState<string | null>(null);
  const backendConfirmed = useRef(false);
  const [backendReady, setBackendReady] = useState(false);
  const [sessions, setSessions] = useState<SessionItem[]>([]);
  const [checkpoints, setCheckpoints] = useState<api.CheckpointMeta[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [activeProject, setActiveProject] = useState<string>("default");
  const [projectFolders, setProjectFolders] = useState<Record<string, string>>({});
  const activeProjectFolder = projectFolders[activeProject] || "";
  const [turns, setTurns] = useState<Turn[]>([]);
  const [, setRunMetrics] = useState<RunMetrics | null>(null);
  const [pendingApprovals, setPendingApprovals] = useState<PendingApproval[]>([]);
  const [activeRuns, setActiveRuns] = useState<api.ActiveRun[]>([]);
  // 运行中继续输入的消息队列：当前任务结束后按顺序自动发送（Trae 式排队）。
  const [queuedTasks, setQueuedTasks] = useState<string[]>([]);
  const [activeRunId, setActiveRunId] = useState<string | null>(null);
  const lastRunSeqRef = useRef(0);
  const [busy, setBusy] = useState(false);
  const [mode, setMode] = useState<"task" | "chat">("task");

  const [config, setConfig] = useState<ConfigResp | null>(null);
  const [permission, setPermission] = useState<api.PermissionStatus | null>(null);
  // 右侧抽屉收敛为顶部标签工作区后，沙箱/信任/工具/成本不再有右侧面板消费，
  // 这里只保留拉取，避免后续需要时重新接线。
  const [, setSandbox] = useState<api.SandboxStatus | null>(null);
  const [, setWorkspaceTrust] = useState<api.WorkspaceTrustStatus | null>(null);
  const [pendingPermission, setPendingPermission] = useState<api.PermissionStatus["mode"] | null>(null);
  const [setupDismissed, setSetupDismissed] = useState(false);
  const [, setTools] = useState<ToolInfo[]>([]);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [, setCost] = useState<CostResp | null>(null);
  const [models, setModels] = useState<api.ModelProviderInfo[]>([]);

  const { theme, setTheme, toggleTheme } = useTheme();
  const [paletteOpen, setPaletteOpen] = useState(false);
  // Boot is intentionally non-blocking. The top bar communicates connection
  // state while the user can already inspect the workspace and compose work.
  const [booting, setBooting] = useState(false);
  // Single source of truth for which capability occupies the main region.
  // Previously each capability was an independent floating modal ("popup soup")
  // — now the rail switches this view and the main region renders it full-height.
  const [view, setView] = useState<ViewId>("chat");
  const [sidebarOpen, setSidebarOpen] = useState<boolean>(() => {
    // Narrow windows start collapsed so the task surface stays visible; the
    // sidebar then opens as an overlay drawer from the window bar.
    if (window.matchMedia("(max-width: 860px)").matches) return false;
    const saved = localStorage.getItem("entelechy_sidebar_open_v4");
    return saved === null ? true : saved === "1";
  });
  const [showSettings, setShowSettings] = useState(false);

  // 顶部标签工作区：进入标签前所在的页面（首页 / 任务执行页 / 其他视图）登记为
  // origin 标签；关闭最后一个标签即退出标签工作区，回到这个原页面。
  const originTitle = useMemo(() => {
    if (view !== "chat") return railItems.find((item) => item.id === view)?.label ?? tr("app.view.chat");
    return sessions.find((s) => s.id === activeId)?.title || tr("rail.chat.label");
  }, [view, railItems, sessions, activeId]);
  const {
    tabs: wsTabs,
    activeId: wsActiveId,
    activeTab: wsActiveTab,
    open: wsOpen,
    canGoBack: wsCanGoBack,
    canGoForward: wsCanGoForward,
    openWorkspace,
    openNewTab,
    openTab,
    openTabInPlace,
    openArtifactTab,
    activateTab: activateWorkspaceTab,
    updateTab: updateWorkspaceTab,
    closeTab: closeWorkspaceTab,
    goBack: workspaceGoBack,
    goForward: workspaceGoForward,
    leaveWorkspace,
  } = useWorkspaceTabs({ title: originTitle, icon: "pen" });

  // P1-4 前端中继：让 Agent 的浏览器工具直接驱动桌面端 WKWebView「网页」标签。
  const wsTabsRef = useRef({ tabs: wsTabs, activeId: wsActiveId });
  wsTabsRef.current = { tabs: wsTabs, activeId: wsActiveId };
  useEffect(() => {
    const findBrowserTab = () => {
      const { tabs, activeId } = wsTabsRef.current;
      return tabs.find((tab) => tab.kind === "browser" && tab.id === activeId)
        || tabs.find((tab) => tab.kind === "browser");
    };
    setNativeBrowserHost({
      ensureBrowserTab: (url: string) => {
        const existing = findBrowserTab();
        if (existing) {
          if (wsTabsRef.current.activeId !== existing.id) activateWorkspaceTab(existing.id);
          return { created: false };
        }
        const spec = { kind: "browser" as const, title: browserTabTitle(url), icon: "globe", url };
        const active = wsTabsRef.current.tabs.find((tab) => tab.id === wsTabsRef.current.activeId);
        if (active?.kind === "newtab") openTabInPlace(active.id, spec);
        else openTab(spec);
        return { created: true };
      },
      activateExistingBrowserTab: () => {
        const existing = findBrowserTab();
        if (!existing) return false;
        if (wsTabsRef.current.activeId !== existing.id) activateWorkspaceTab(existing.id);
        return true;
      },
      closeBrowserTabs: () => {
        const ids = wsTabsRef.current.tabs.filter((tab) => tab.kind === "browser").map((tab) => tab.id);
        ids.forEach((id) => closeWorkspaceTab(id));
      },
    });
    return () => setNativeBrowserHost(null);
  }, [openTab, openTabInPlace, activateWorkspaceTab, closeWorkspaceTab]);

  useEffect(() => {
    if (!api.isTauri()) return;
    return startNativeBrowserBridge();
  }, []);

  const goChat = useCallback(() => {
    setView("chat");
    leaveWorkspace();
  }, [leaveWorkspace]);
  // 侧栏 / 导航切换能力视图时退出标签工作区，避免标签与视图各说各话。
  const openView = useCallback((next: ViewId) => {
    leaveWorkspace();
    setView(next);
  }, [leaveWorkspace]);
  const startWindowDrag = useCallback((event: React.MouseEvent<HTMLDivElement>) => {
    if (event.button !== 0 || !api.isTauri()) return;
    getCurrentWindow().startDragging().catch(() => {});
  }, []);
  const toggleSidebar = useCallback(() => {
    setSidebarOpen((open) => {
      const next = !open;
      localStorage.setItem("entelechy_sidebar_open_v4", next ? "1" : "0");
      return next;
    });
  }, []);
  const closeSidebarOnNarrow = useCallback(() => {
    if (!window.matchMedia("(max-width: 860px)").matches) return;
    setSidebarOpen(false);
    localStorage.setItem("entelechy_sidebar_open_v4", "0");
  }, []);

  // 对话内产物卡：带文件名 → 以产物标签打开。
  const handleOpenArtifacts = useCallback(
    (name?: string) => {
      if (name) openArtifactTab(name);
    },
    [openArtifactTab]
  );
  // 新标签页「新建文件」：在项目文件夹创建空 Markdown 文件，再以产物标签打开。
  const createNewFile = useCallback(async () => {
    const folder = activeProjectFolder;
    const base = tr("ws.newFile.untitled");
    let taken: string[] = [];
    try {
      const tree = await api.getFsTree(folder || "", 1);
      taken = (tree.tree[0]?.children ?? []).map((node) => node.name);
    } catch {
      /* 列目录失败不阻塞创建：退回首个文件名，由写入结果决定成败 */
    }
    let name = `${base}.md`;
    for (let i = 2; taken.includes(name); i += 1) name = `${base}-${i}.md`;
    const path = folder ? `${folder.replace(/[\\/]+$/, "")}/${name}` : name;
    try {
      await api.writeFile(path, "");
      openArtifactTab(name, path);
    } catch (err: any) {
      toast(tf("app.toast.newFileFailed", { error: String(err?.message || err) }), "err");
    }
  }, [activeProjectFolder, openArtifactTab, toast]);

  const {
    browserRequest,
    chatDraft,
    openBrowserInWorkbench,
    quoteToChat,
  } = useWorkbench({ onOpenChat: goChat });

  // 工具卡「在工作台打开」→ 以网页标签打开。
  useEffect(() => {
    if (!browserRequest) return;
    openTab({ kind: "browser", title: browserTabTitle(browserRequest.url), icon: "globe", url: browserRequest.url });
  }, [browserRequest, openTab]);
  // Keep the visible release label sourced from the native package metadata;
  // update checks run through the shared hook with timeout and re-entry guard.
  const {
    currentVersion,
    latestVersion,
    updateInfo,
    checkingUpdate,
    installingUpdate,
    checkUpdate,
    installUpdate,
  } = useUpdateCheck(toast);

  // A fresh launch always opens the primary task surface. Navigation state is
  // intentionally session-local so a low-frequency view cannot trap the user
  // away from the main agent workflow after an update or restart.
  useEffect(() => {
    setView("chat");
    setMode("task");
  }, []);

  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    const onShortcut = (event: KeyboardEvent) => {
      if (!(event.metaKey || event.ctrlKey)) return;
      if (event.key.toLowerCase() === "b" && !event.shiftKey) {
        event.preventDefault();
        toggleSidebar();
      } else if (event.key.toLowerCase() === "b" && event.shiftKey) {
        event.preventDefault();
        openWorkspace();
      }
    };
    window.addEventListener("keydown", onShortcut);
    return () => window.removeEventListener("keydown", onShortcut);
  }, [openWorkspace, toggleSidebar]);

  // Tauri: adopt the bundled backend's URL once it reports ready.
  // We both listen for the event and poll the Rust state, because the
  // backend can finish starting before the webview listener is registered.
  useEffect(() => {
    if (!api.isTauri()) {
      // 浏览器/dev 模式没有 Tauri 的 backend-ready 事件：直接视为就绪，
      // 否则轮询待确认/活动任务、权限与 checkpoint 等 effect 永远不会启动。
      setBooting(false);
      setBackendReady(true);
      return;
    }
    let unsub: (() => void) | undefined;
    let resolved = false;
    let interval: any;

    const adopt = (url: string) => {
      if (resolved) return;
      resolved = true;
      backendConfirmed.current = true;
      setBackendReady(true);
      api.setApiBase(url);
      setApiBase(url);
      setConn("online");
      setNeedsSetup(false);
      setConnError(null);
      setBooting(false);
    };

    (async () => {
      // Poll immediately and every second until Rust reports a URL.
      const probe = async () => {
        if (resolved) return;
        try {
          const u = await api.getTauriBaseUrl();
          if (u) adopt(u);
        } catch (err) {
          logIgnored("app", err);
        }
      };
      await probe();
      interval = setInterval(probe, 1000);

      try {
        const { listen } = await import("@tauri-apps/api/event");
        unsub = await listen("backend-ready", (e: any) => {
          adopt(e.payload as string);
        });
        await listen("backend-error", (e: any) => {
          if (resolved) return;
          resolved = true;
          backendConfirmed.current = false;
          setBackendReady(false);
          setConnError(typeof e.payload === "string" ? e.payload : tr("app.backend.startFailed"));
          setConn("offline");
          setBooting(false);
        });
      } catch (err) {
        logIgnored("app", err);
      }
    })();

    const giveUp = setTimeout(() => {
      if (!resolved) {
        resolved = true;
        setConnError(tr("app.backend.timeout"));
        setConn("offline");
        setBooting(false);
      }
    }, 60000);

    return () => {
      unsub?.();
      clearInterval(interval);
      clearTimeout(giveUp);
    };
  }, []);

  // Keep the UI release label aligned with the desktop bundle. The sidecar can
  // be upgraded independently and must not overwrite the client version.

  const model: ModelInfo | null = useMemo(
    () => (config ? { provider: config.llm.provider, model: config.llm.model, base_url: config.llm.base_url } : null),
    [config]
  );

  const refreshSessions = useCallback(async () => {
    try {
      const items = await api.getHistory();
      setSessions(items);
      setProjectFolders((prev) => {
        const next = { ...prev };
        for (const item of items) {
          if (item.folder) next[item.project || "default"] = item.folder;
        }
        return next;
      });
    } catch (err) {
      logIgnored("app", err);
    }
  }, []);

  const refreshPendingApprovals = useCallback(async () => {
    try {
      const data = await api.getPendingApprovals();
      const list = data.approvals || [];
      setPendingApprovals(list);
      if (list.length) {
        const byId = new Map(list.map((p) => [p.request_id, p]));
        setTurns((prev) => prev.map((turn) => {
          let changed = false;
          const mergeOne = (a: NonNullable<Turn["authorization"]> | null | undefined) => {
            if (!a?.request_id) return a;
            const p = byId.get(a.request_id);
            if (!p) return a;
            const preview = p.preview ?? a.preview ?? null;
            const args = a.arguments ?? p.arguments ?? null;
            if (preview === a.preview && args === a.arguments) return a;
            changed = true;
            return { ...a, preview, arguments: args };
          };
          const authorization = mergeOne(turn.authorization);
          const authorizations = turn.authorizations?.map((a) => mergeOne(a) || a);
          return changed ? { ...turn, authorization, authorizations } : turn;
        }));
      }
    } catch (err) {
      logIgnored("app", err);
    }
  }, []);

  const refreshActiveRuns = useCallback(async () => {
    try {
      const data = await api.getActiveRuns();
      setActiveRuns(data.runs || []);
    } catch (err) {
      logIgnored("app", err);
    }
  }, []);

  useEffect(() => {
    if (!backendReady) return;
    void refreshPendingApprovals();
    void refreshActiveRuns();
    // 只在切换会话时刷新待审批，会让"等待确认"长时间不可见；这里全局轮询（3s）+
    // 窗口重新可见时立即刷新，保证任何视图都能及时看到等待确认/执行中状态。
    const timer = window.setInterval(() => {
      void refreshPendingApprovals();
      void refreshActiveRuns();
    }, 3000);
    const onVisible = () => {
      if (document.visibilityState === "visible") {
        void refreshPendingApprovals();
        void refreshActiveRuns();
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [backendReady, activeId, refreshPendingApprovals, refreshActiveRuns]);

  const refreshCheckpoints = useCallback(async () => {
    try {
      setCheckpoints(await api.getCheckpoints());
    } catch {
      setCheckpoints([]);
    }
  }, []);

  const refreshPermission = useCallback(async () => {
    try {
      setPermission(await api.getPermissions());
    } catch {
      setPermission(null);
    }
  }, []);

  useEffect(() => {
    refreshCheckpoints();
    refreshPermission();
  }, [backendReady, refreshCheckpoints, refreshPermission]);

  // Keep permission counters and the audit preview live while a task runs.
  useEffect(() => {
    if (!backendReady || !api.isTauri()) return;
    let alive = true;
    const tick = async () => {
      try {
        const stats = await api.getTaskQueueStats();
        if (!alive) return;
        const text = stats.active > 0
          ? tf("app.tray.running", { count: stats.active })
          : stats.failed > 0
            ? tf("app.tray.failed", { count: stats.failed })
            : tr("app.tray.idle");
        await invoke("set_tray_status", { text }).catch(() => {});
      } catch (err) {
        logIgnored("app", err);
      }
    };
    void tick();
    const timer = window.setInterval(() => void tick(), 30000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [backendReady]);

  useEffect(() => {
    if (!backendReady) return;
    const interval = window.setInterval(refreshPermission, busy ? 1000 : 5000);
    return () => window.clearInterval(interval);
  }, [backendReady, busy, refreshPermission]);

  const applyPermissionMode = useCallback(async (mode: api.PermissionStatus["mode"]) => {
    try {
      await api.setPermissionMode(mode);
      await refreshPermission();
      toast(tr("app.toast.permissionUpdated"), "ok");
    } catch (err: any) {
      toast(tf("app.toast.permissionUpdateFailed", { error: String(err?.message || err) }), "err");
    }
  }, [refreshPermission, toast]);

  // Fully autonomous mode skips every confirmation — require an explicit ack.
  const changePermissionMode = useCallback(async (mode: api.PermissionStatus["mode"]) => {
    if (mode === "full_auto" && permission?.mode !== "full_auto") {
      setPendingPermission(mode);
      return;
    }
    await applyPermissionMode(mode);
  }, [applyPermissionMode, permission?.mode]);

  const confirmFullAuto = useCallback(async () => {
    const mode = pendingPermission;
    setPendingPermission(null);
    if (mode) await applyPermissionMode(mode);
  }, [applyPermissionMode, pendingPermission]);

  const refreshStatus = useCallback(async () => {
    try {
      setConfig(await api.getConfig());
    } catch (err) {
      logIgnored("app", err);
    }
    try {
      const detail = await api.getLLMConfig();
      if (typeof detail?.has_api_key === "boolean") setNeedsSetup(!detail.has_api_key);
    } catch (err) {
      logIgnored("app", err);
    }
    try {
      const t = await api.getTools();
      setTools(t.tools || []);
    } catch (err) {
      logIgnored("app", err);
    }
    try {
      setSkills(await api.getSkills());
    } catch (err) {
      logIgnored("app", err);
    }
    try {
      setCost(await api.getCost());
    } catch (err) {
      logIgnored("app", err);
    }
    try {
      setModels((await api.getModels()).providers || []);
    } catch (err) {
      logIgnored("app", err);
    }
  }, []);

  const refreshSafety = useCallback(async () => {
    try {
      setSandbox(await api.getSandboxStatus());
    } catch (err) {
      logIgnored("app.sandbox", err);
    }
    try {
      setWorkspaceTrust(await api.getWorkspaceTrust(activeProjectFolder));
    } catch (err) {
      logIgnored("app.workspaceTrust", err);
    }
  }, [activeProjectFolder]);

  useEffect(() => {
    if (conn !== "online") return;
    void refreshSafety();
  }, [conn, refreshSafety, busy]);

  const checkConn = useCallback(async () => {
    if (!apiBase) return;
    try {
      const h = await api.getHealth();
      setConn(
        h.status === "healthy" || h.status === "ok" || h.status === "online"
          ? "online"
          : "offline"
      );
      setNeedsSetup(!!h.needs_setup);
      setConnError(null);
    } catch (e: any) {
      setConnError(String(e?.message || e));
      // backend-ready proves the port is open (Rust-verified). A failed fetch
      // here is a transient/optimistic probe, not a dead backend — keep "online".
      if (!backendConfirmed.current) {
        setConn("offline");
        setNeedsSetup(false);
      }
    }
  }, [apiBase]);

  // Manual reconnect: re-resolve the bundled backend URL (in case it changed)
  // and re-probe. Used by the connection pill in the top bar.
  const reconnect = useCallback(async () => {
    if (api.isTauri()) {
      const u = await api.getTauriBaseUrl();
      if (u) {
        backendConfirmed.current = true;
        api.setApiBase(u);
        setApiBase(u);
      }
    }
    checkConn();
  }, [checkConn]);

  useEffect(() => {
    if (!apiBase) return;
    api.setApiBase(apiBase);
    checkConn();
    refreshSessions();
    refreshStatus();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiBase]);

  const loadSession = useCallback(async (id: string) => {
    setActiveId(id);
    const selected = sessions.find((session) => session.id === id);
    if (selected) {
      setActiveProject(selected.project || "default");
      if (selected.folder) {
        setProjectFolders((prev) => ({ ...prev, [selected.project || "default"]: selected.folder }));
      }
    }
    try {
      let ts: Turn[] = [];
      let usedCanonical = false;
      try {
        const canonical = await api.getSessionRuns(id);
        if (canonical.runs && canonical.runs.length > 0) {
          ts = turnsFromRuns(canonical.runs);
          usedCanonical = true;
        }
      } catch {
        // Canonical projection unavailable → fall back to the legacy transcript.
      }
      if (!usedCanonical) {
        try {
          const msgs: MessageItem[] = await api.getSession(id);
          ts = msgs.map((m) => ({
            id: uuid(),
            role: m.role === "user" ? "user" : "assistant",
            content: m.content,
            deliverables: m.deliverables?.map((d) => d.name || d.title || "").filter(Boolean) as string[] | undefined,
            steps: [],
            ts: m.timestamp,
          }));
        } catch {
          ts = [];
        }
      }
      setTurns(ts);
      // Restore background-task cards after the session messages have loaded;
      // this avoids a race where task hydration is overwritten by setTurns.
      const tasks = await api.listBackgroundTasks(id);
      for (const task of tasks) {
        setBgTasks((prev) => ({ ...prev, [task.id]: prev[task.id] || { task, events: [] } }));
        setTurns((prev) => prev.some((turn) => turn.bgTaskId === task.id)
          ? prev
          : [...prev, { id: uuid(), role: "assistant", content: "", steps: [], ts: new Date(task.created_at * 1000).toISOString(), bgTaskId: task.id }]);
      }
    } catch {
      setTurns([]);
    }
  }, [sessions]);

  const restoreCheckpoint = useCallback(async (checkpoint: api.CheckpointMeta) => {
    try {
      const restored = await api.restoreCheckpoint(checkpoint.id, checkpoint.session_id);
      setView("chat");
      setActiveId(restored.session_id);
      await loadSession(restored.session_id);
      await refreshCheckpoints();
      toast(tr("app.toast.taskRestored"), "ok");
    } catch (err: any) {
      toast(tf("app.toast.restoreFailed", { error: String(err?.message || err) }), "err");
    }
  }, [loadSession, refreshCheckpoints, toast]);

  const newSession = useCallback((project?: string) => {
    setView("chat");
    setMode("task");
    if (project !== undefined) setActiveProject(project);
    setActiveId(null);
    setTurns([]);
  }, []);

  const deleteSession = useCallback(
    async (id: string) => {
      // Optimistic removal so the row disappears instantly, then reconcile.
      setSessions((prev) => prev.filter((s) => s.id !== id));
      try {
        await api.deleteSession(id);
        toast(tr("app.toast.sessionDeleted"), "ok");
      } catch {
        toast(tr("app.toast.deleteFailed"), "err");
        refreshSessions();
        return;
      }
      if (activeId === id) {
        setActiveId(null);
        setTurns([]);
      }
      refreshSessions();
    },
    [activeId, refreshSessions, toast]
  );

  const patchLast = useCallback((fn: (t: Turn) => Turn) => {
    setTurns((prev) => {
      if (prev.length === 0) return prev;
      const copy = prev.slice();
      copy[copy.length - 1] = fn(copy[copy.length - 1]);
      return copy;
    });
  }, []);

  const handleStreamEvent = useCallback(
    (e: StreamEvent) => {
      if (e.run_id) setActiveRunId(e.run_id);
      if (typeof e.seq === "number") {
        lastRunSeqRef.current = Math.max(lastRunSeqRef.current, e.seq);
      }
      switch (e.type) {
        case "thought":
          patchLast((t) => ({ ...t, steps: [...t.steps, { kind: "thought", text: e.content || "", phase: t.phase, at: new Date().toISOString() }] }));
          break;
        case "action":
          patchLast((t) => ({
            ...t,
            steps: [...t.steps, { kind: "action", tool: e.tool || "", args: e.arguments, phase: t.phase, at: new Date().toISOString() }],
          }));
          break;
        case "observation":
          patchLast((t) => ({
            ...t,
            steps: [...t.steps, { kind: "observation", text: e.content || "", cached: !!e.cached, phase: t.phase, at: new Date().toISOString() }],
          }));
          break;
        case "answer":
          patchLast((t) => ({ ...t, content: e.content || "" }));
          break;
        case "error":
          patchLast((t) => ({
            ...t,
            steps: [...t.steps, { kind: "error", text: e.content || "", phase: "failed", at: new Date().toISOString() }],
            phase: "failed",
          }));
          break;
        case "phase":
          if (e.phase) {
            const at = new Date().toISOString();
            patchLast((t) => {
              const nextAuth: NonNullable<Turn["authorization"]> | null = e.requires_confirmation && e.tool
                ? {
                    tool: e.tool,
                    arguments: e.arguments || null,
                    status: "pending",
                    reason: e.detail || tr("app.approval.reasonDefault"),
                    request_id: e.request_id,
                    run_id: e.run_id,
                    seq: e.seq,
                    preview: e.preview || null,
                  }
                : null;
              let authorizations = t.authorizations ? [...t.authorizations] : [];
              let steps = t.steps;
              if (nextAuth) {
                const idx = authorizations.findIndex((a) => a.request_id && a.request_id === nextAuth.request_id);
                authorizations = idx >= 0 ? authorizations.map((a, i) => (i === idx ? { ...a, ...nextAuth } : a)) : [...authorizations, nextAuth];
                if (!steps.some((s) => s.kind === "approval" && s.request_id && s.request_id === nextAuth.request_id)) {
                  steps = [...steps, { kind: "approval", tool: e.tool || "", args: e.arguments || null, text: e.detail || "", request_id: e.request_id, phase: "authorization", at }];
                }
              }
              return {
                ...t,
                phase: e.phase,
                phaseHistory: [
                  ...(t.phaseHistory || []),
                  { phase: e.phase!, detail: e.detail || undefined, at },
                ],
                verification: e.phase === "verifying" && e.success != null
                  ? [...(t.verification || []), { tool: e.tool || undefined, success: !!e.success, detail: e.detail || undefined }]
                  : t.verification,
                authorization: nextAuth || t.authorization,
                ...(nextAuth ? { authorizations } : {}),
                steps,
              };
            });
            if (e.phase === "authorization") void refreshPendingApprovals();
          }
          break;
        case "plan":
          if (e.event === "plan_created" && e.plan) {
            const plan = e.plan;
            const planSentence = narrativeFromPlan(plan);
            patchLast((t) => ({ ...t, plan, narrative: planSentence || t.narrative }));
          } else if (e.event === "plan_progress" && e.milestone_id) {
            const mid = e.milestone_id;
            const status = e.status as "done" | "blocked" | "skipped" | undefined;
            const evidence = e.evidence;
            patchLast((t) => {
              if (!t.plan) return t;
              return {
                ...t,
                plan: {
                  ...t.plan,
                  milestones: t.plan.milestones.map((m) =>
                    m.id === mid
                      ? { ...m, status: status || m.status, evidence: evidence ?? m.evidence }
                      : m
                  ),
                },
              };
            });
          } else if (e.event === "plan_gate") {
            const gaps = e.gaps ?? [];
            patchLast((t) => (t.plan ? { ...t, plan: { ...t.plan, gaps } } : t));
          }
          break;
        case "quality":
          if (e.event === "quality_report" && e.report) {
            const report = e.report;
            patchLast((t) => ({ ...t, quality: report }));
          }
          break;
        case "metrics":
          if (e.event === "context_compressed") {
            setRunMetrics((prev) => ({ ...(prev || {}), compressions: (prev?.compressions || 0) + 1 }));
          } else {
            setRunMetrics((prev) => ({
              ...(prev || {}),
              iteration: e.iteration ?? prev?.iteration,
              inputTokens: e.input_tokens ?? prev?.inputTokens,
              outputTokens: e.output_tokens ?? prev?.outputTokens,
              totalTokens: e.total_tokens ?? prev?.totalTokens,
              costUsd: e.cost_usd ?? prev?.costUsd,
              elapsedS: e.elapsed_s ?? prev?.elapsedS,
            }));
          }
          break;
        case "done":
          if (e.quality) {
            const quality = e.quality;
            patchLast((t) => ({ ...t, quality }));
          }
          if (e.execution_report) {
            const report = e.execution_report;
            patchLast((t) => ({ ...t, executionReport: report }));
          }
          if (Array.isArray(e.deliverables) && e.deliverables.length) {
            const names = (e.deliverables as unknown[])
              .map((d) => (typeof d === "string" ? d : ((d as { name?: string }).name || "")))
              .filter(Boolean);
            if (names.length) patchLast((t) => ({ ...t, deliverables: names }));
          }
          if (e.session_id) {
            setActiveId(e.session_id);
            refreshSessions();
          }
          void refreshPendingApprovals();
          break;
      }
    },
    [patchLast, refreshSessions, refreshPendingApprovals]
  );

  // Coalesce high-frequency SSE events (one render per ~33ms instead of one
  // per token/event) while preserving arrival order.
  const { enqueueStreamEvent, flushStreamEvents } = useStreamBatch(handleStreamEvent);

  const followRunEvents = useCallback(
    async (runId: string, afterSeq: number) => {
      setBusy(true);
      lastRunSeqRef.current = Math.max(lastRunSeqRef.current, afterSeq);
      const controller = new AbortController();
      abortRef.current = controller;
      setTurns((prev) => {
        const last = prev[prev.length - 1];
        if (last && last.role === "assistant") {
          return prev.map((t, i) => (i === prev.length - 1 ? { ...t, streaming: true, phase: t.phase || "understanding" } : t));
        }
        return [
          ...prev,
          { id: uuid(), role: "assistant", content: "", steps: [], streaming: true, phase: "understanding", ts: new Date().toISOString() },
        ];
      });
      try {
        await api.streamRunEvents(runId, afterSeq, enqueueStreamEvent, controller.signal);
      } catch (err: any) {
        flushStreamEvents();
        if (!controller.signal.aborted) {
          patchLast((t) => ({
            ...t,
            steps: [...t.steps, { kind: "error", text: String(err?.message || err) }],
          }));
        }
      } finally {
        flushStreamEvents();
        patchLast((t) => ({ ...t, streaming: false }));
        setBusy(false);
        if (abortRef.current === controller) abortRef.current = null;
        refreshSessions();
        void refreshPendingApprovals();
      }
    },
    [enqueueStreamEvent, flushStreamEvents, patchLast, refreshSessions, refreshPendingApprovals]
  );

  const pauseActiveRun = useCallback(async () => {
    if (!activeRunId) return;
    try {
      const res = await api.pauseRun(activeRunId);
      if (res.status === "paused") {
        patchLast((t) => ({ ...t, phase: "paused" }));
        toast(tr("app.toast.taskPaused"), "info");
      } else {
        toast(tr("app.toast.pauseRequested"), "info");
      }
    } catch (err: any) {
      toast(tf("app.toast.pauseFailed", { error: String(err?.message || err) }), "err");
    }
  }, [activeRunId, patchLast, toast]);

  const resumeActiveRun = useCallback(async () => {
    if (!activeRunId) return;
    try {
      await api.resumeRun(activeRunId);
      toast(tr("app.toast.taskResumed"), "ok");
      await followRunEvents(activeRunId, lastRunSeqRef.current);
    } catch (err: any) {
      toast(tf("app.toast.restoreFailed", { error: String(err?.message || err) }), "err");
    }
  }, [activeRunId, followRunEvents, toast]);

  const handleApprovePermission = useCallback(
    async (
      auth: NonNullable<Turn["authorization"]>,
      decision: "allowed_once" | "allowed_project" | "denied"
    ) => {
      const allowed = decision !== "denied";
      const scope: "once" | "project" = decision === "allowed_project" ? "project" : "once";
      const patchAuth = (status: NonNullable<Turn["authorization"]>["status"], scopeValue?: "once" | "project") => {
        const apply = (a: NonNullable<Turn["authorization"]> | null | undefined) => {
          if (!a) return a;
          const match = auth.request_id ? a.request_id === auth.request_id : a.tool === auth.tool;
          return match ? { ...a, status, scope: scopeValue || a.scope } : a;
        };
        setTurns((prev) => prev.map((t) => ({
          ...t,
          authorization: apply(t.authorization),
          authorizations: t.authorizations?.map((a) => apply(a) || a),
        })));
      };
      if (!auth.request_id) {
        try {
          await api.approvePermission(auth.tool, scope, activeId);
          patchAuth(allowed ? "approved" : "denied", scope);
          await refreshPermission();
          toast(tr("app.toast.toolApproved"), "ok");
        } catch (err: any) {
          toast(tf("app.toast.toolApproveFailed", { error: String(err?.message || err) }), "err");
        }
        return;
      }
      try {
        // "Always allow for this project" persists a tool rule first, then
        // lets this specific pending request proceed once.
        if (decision === "allowed_project" && auth.tool) {
          await api.approvePermission(auth.tool, "project", activeId);
        }
        // Status comes from the backend decision, never optimistic approval.
        const res = await api.decideApproval(auth.request_id, allowed ? "allowed_once" : "denied", "local-ui");
        const statusMap: Record<string, NonNullable<Turn["authorization"]>["status"]> = {
          allowed_once: "approved",
          denied: "denied",
          expired: "expired",
          unavailable: "needs_review",
        };
        const nextStatus = statusMap[res.decision] || "needs_review";
        patchAuth(nextStatus, scope);
        setPendingApprovals((prev) => prev.filter((p) => p.request_id !== auth.request_id));
        await refreshPermission();
        toast(allowed ? tr("app.toast.approved") : tr("app.toast.denied"), "ok");
        if (auth.run_id && nextStatus !== "needs_review") {
          await followRunEvents(auth.run_id, auth.seq || 0);
        } else {
          void refreshPendingApprovals();
        }
      } catch (err: any) {
        toast(tf("app.toast.approvalFailed", { error: String(err?.message || err) }), "err");
        void refreshPendingApprovals();
      }
    },
    [activeId, followRunEvents, refreshPermission, refreshPendingApprovals, toast]
  );

  const handleBatchApprovePermission = useCallback(
    async (ids: string[], decision: "allowed_once" | "denied") => {
      if (!ids.length) return;
      try {
        const res = await api.batchDecideApprovals(
          ids.map((request_id) => ({ request_id, decision })),
          "local-ui"
        );
        const okIds = new Set(res.results.filter((r) => r.ok).map((r) => r.request_id));
        const nextStatus = decision === "allowed_once" ? "approved" : "denied";
        const apply = (a: NonNullable<Turn["authorization"]> | null | undefined) => {
          if (!a?.request_id || !okIds.has(a.request_id)) return a;
          return { ...a, status: nextStatus as NonNullable<Turn["authorization"]>["status"] };
        };
        setTurns((prev) => prev.map((turn) => ({
          ...turn,
          authorization: apply(turn.authorization),
          authorizations: turn.authorizations?.map((a) => apply(a) || a),
        })));
        setPendingApprovals((prev) => prev.filter((p) => !okIds.has(p.request_id)));
        await refreshPermission();
        if (res.failed > 0) {
          toast(tf("app.toast.batchPartial", { ok: String(res.succeeded), failed: String(res.failed) }), "err");
        } else {
          toast(tf("app.toast.batchDone", { count: String(res.succeeded) }), "ok");
        }
        const runIds = [...new Set(res.results.filter((r) => r.ok && r.run_id).map((r) => r.run_id as string))];
        if (runIds.length) {
          void Promise.all(runIds.map((rid) => followRunEvents(rid, 0))).catch((err) => logIgnored("app", err));
        } else {
          void refreshPendingApprovals();
        }
      } catch (err: any) {
        toast(tf("app.toast.approvalFailed", { error: String(err?.message || err) }), "err");
        void refreshPendingApprovals();
      }
    },
    [followRunEvents, refreshPermission, refreshPendingApprovals, toast]
  );

  const handleNotifyApproval = useCallback(
    async (auth: NonNullable<Turn["authorization"]>) => {
      if (!auth.request_id) return;
      try {
        await api.notifyApproval(auth.request_id);
        toast(tr("app.toast.approvalNotified"), "ok");
      } catch (err: any) {
        toast(tf("app.toast.approvalNotifyFailed", { error: String(err?.message || err) }), "err");
      }
    },
    [toast]
  );

  // --- Research outline editor: confirm/edit facets before running -------------
  const [researchOutline, setResearchOutline] = useState<{
    topic: string;
    facets: string;
    loading: boolean;
    error?: string | null;
  } | null>(null);

  const planResearchOutline = useCallback(async (topic: string) => {
    setResearchOutline({ topic, facets: "", loading: true, error: null });
    try {
      const r = await api.planResearch(topic);
      setResearchOutline({
        topic,
        facets: (r.facets || []).join("\n"),
        loading: false,
        error: null,
      });
    } catch {
      setResearchOutline({
        topic,
        facets: tr("app.research.defaultFacets"),
        loading: false,
        error: tr("app.research.replanFailed"),
      });
    }
  }, []);

  // --- Inline deep research (runs inside the chat flow, no modal) -----------
  const runResearch = useCallback(
    async (topic: string, facets?: string[]) => {
      if (busy) return;
      setBusy(true);
      const now = new Date().toISOString();
      const userTurn: Turn = { id: uuid(), role: "user", content: topic, steps: [], ts: now };
      const cardId = uuid();
      const cardTurn: Turn = {
        id: cardId,
        role: "assistant",
        content: "",
        steps: [],
        streaming: true,
        ts: now,
        research: {
          topic,
          facets: [],
          duration: 0,
          url: "",
          running: true,
          phase: "plan",
          detail: tr("app.research.planning"),
        },
      };
      setTurns((prev) => [...prev, userTurn, cardTurn]);
      const controller = new AbortController();
      abortRef.current = controller;
      try {
        await api.streamResearch({
          topic,
          sessionId: activeId,
          facets,
          signal: controller.signal,
          onProgress: (ev) => {
            setTurns((prev) =>
              prev.map((t) =>
                t.id === cardId && t.research
                  ? { ...t, research: { ...t.research, phase: ev.phase, detail: ev.detail } }
                  : t
              )
            );
          },
          onDone: (r) => {
            setTurns((prev) =>
              prev.map((t) =>
                t.id === cardId
                  ? {
                      ...t,
                      content: r.report || "",
                      streaming: false,
                      research: {
                        topic,
                        facets: r.facets || [],
                        duration: r.duration || 0,
                        url: r.url || "",
                        success: r.success,
                        running: false,
                        sources: r.sources || [],
                        citationAudit: r.citation_audit,
                        sourceSummary: r.source_summary,
                        evidenceLedger: r.evidence_ledger,
                        reportComplete: r.report_complete,
                        docx: r.docx,
                        pptx: r.pptx,
                      },
                    }
                  : t
              )
            );
          },
        });
      } catch (err: any) {
        setTurns((prev) =>
          prev.map((t) =>
            t.id === cardId
              ? {
                  ...t,
                  content: tf("app.research.failed", { error: String(err?.message || err) }),
                  streaming: false,
                  research: { ...t.research!, running: false },
                }
              : t
          )
        );
      } finally {
        setBusy(false);
        abortRef.current = null;
        refreshSessions();
        refreshCheckpoints();
        refreshStatus();
      }
    },
    [busy, activeId, refreshSessions, refreshCheckpoints, refreshStatus]
  );

  // --- Background tasks (parallel sub-agents, non-blocking) -----------------
  const [bgTasks, setBgTasks] = useState<Record<string, { task: BackgroundTask; events: BackgroundTaskEvent[] }>>({});
  const bgStreamsRef = useRef(new Set<string>());

  const connectBgTask = useCallback(async (task: BackgroundTask) => {
    if (bgStreamsRef.current.has(task.id)) return;
    bgStreamsRef.current.add(task.id);
    setBgTasks((prev) => ({ ...prev, [task.id]: prev[task.id] || { task, events: [] } }));
    try {
      await api.streamBackgroundTask({
        taskId: task.id,
        onEvent: (ev) => {
          setBgTasks((prev) => {
            const entry = prev[task.id] || { task, events: [] };
            if (ev.seq != null && entry.events.some((item) => item.seq === ev.seq)) return prev;
            let updated = entry.task;
            if (ev.type === "status") updated = { ...updated, state: ev.state || updated.state, current_step: ev.state || updated.current_step };
            if (ev.type === "progress") updated = { ...updated, progress: ev.progress ?? ev.percent ?? updated.progress, current_step: ev.step || ev.phase || ev.detail || updated.current_step };
            if (ev.type === "retry") updated = { ...updated, state: "queued", attempts: Math.max(updated.attempts ?? 0, (ev.attempt ?? 1) - 1) };
            if (ev.type === "done") updated = { ...updated, state: "succeeded", result: (ev as any).result ?? updated.result };
            if (ev.type === "error") updated = { ...updated, state: "failed", error: ev.content || updated.error };
            const keepEvent = ev.type !== "status" && ev.type !== "done";
            return { ...prev, [task.id]: { task: updated, events: keepEvent ? [...entry.events, ev] : entry.events } };
          });
        },
      });
    } catch (err: any) {
      if (err?.name !== "AbortError") {
        setBgTasks((prev) => prev[task.id] ? { ...prev, [task.id]: { ...prev[task.id], task: { ...prev[task.id].task, error: String(err?.message || err) } } } : prev);
      }
    } finally {
      bgStreamsRef.current.delete(task.id);
    }
  }, []);

  // Rehydrate persisted tasks for the active conversation after a restart.
  useEffect(() => {
    if (!backendReady || !activeId) return;
    let cancelled = false;
    api.listBackgroundTasks(activeId).then((tasks) => {
      if (cancelled) return;
      for (const task of tasks) {
        setBgTasks((prev) => ({ ...prev, [task.id]: prev[task.id] || { task, events: [] } }));
        setTurns((prev) => prev.some((turn) => turn.bgTaskId === task.id)
          ? prev
          : [...prev, { id: uuid(), role: "assistant", content: "", steps: [], ts: new Date(task.created_at * 1000).toISOString(), bgTaskId: task.id }]);
        if (task.state === "queued" || task.state === "running") void connectBgTask(task);
      }
    }).catch(() => {});
    return () => { cancelled = true; };
  }, [activeId, backendReady, connectBgTask]);

  const cancelBgTask = useCallback((taskId: string) => {
    api.cancelBackgroundTask(taskId).then((ok) => {
      if (!ok) return;
      setBgTasks((prev) => prev[taskId] ? { ...prev, [taskId]: { ...prev[taskId], task: { ...prev[taskId].task, state: "cancelled" } } } : prev);
    }).catch(() => {});
  }, []);

  const pauseBgTask = useCallback(async (taskId: string) => {
    try {
      const task = await api.pauseBackgroundTask(taskId);
      setBgTasks((prev) => prev[taskId] ? { ...prev, [taskId]: { ...prev[taskId], task } } : prev);
    } catch (err: any) {
      toast(tf("app.toast.bgPauseFailed", { error: String(err?.message || err) }), "err");
    }
  }, [toast]);

  const resumeBgTask = useCallback(async (taskId: string) => {
    try {
      const task = await api.resumeBackgroundTask(taskId);
      setBgTasks((prev) => prev[taskId] ? { ...prev, [taskId]: { ...prev[taskId], task } } : prev);
      void connectBgTask(task);
    } catch (err: any) {
      toast(tf("app.toast.bgResumeFailed", { error: String(err?.message || err) }), "err");
    }
  }, [connectBgTask, toast]);

  const retryBgTask = useCallback(async (taskId: string) => {
    try {
      const task = await api.retryBackgroundTask(taskId);
      setBgTasks((prev) => ({ ...prev, [taskId]: { task, events: prev[taskId]?.events || [] } }));
      void connectBgTask(task);
    } catch (err: any) {
      toast(tf("app.toast.bgRetryFailed", { error: String(err?.message || err) }), "err");
    }
  }, [connectBgTask, toast]);

  const runBackgroundTask = useCallback(
    async (prompt: string, title?: string) => {
      const now = new Date().toISOString();
      const userTurn: Turn = { id: uuid(), role: "user", content: tf("app.bgTask.userPrefix", { prompt }), steps: [], ts: now };
      const cardId = uuid();
      const cardTurn: Turn = { id: cardId, role: "assistant", content: "", steps: [], ts: now, streaming: true };
      setTurns((prev) => [...prev, userTurn, cardTurn]);
      try {
        const task = await api.spawnBackgroundTask({
          sessionId: activeId,
          prompt,
          title: title || prompt.slice(0, 30) || tr("app.bgTask.defaultTitle"),
        });
        setTurns((prev) => prev.map((t) => (t.id === cardId ? { ...t, bgTaskId: task.id } : t)));
        setBgTasks((prev) => ({ ...prev, [task.id]: { task, events: [] } }));
        await connectBgTask(task);
        refreshSessions();
      } catch (err: any) {
        setTurns((prev) =>
          prev.map((t) =>
            t.id === cardId
              ? { ...t, content: tf("app.bgTask.spawnFailed", { error: String(err?.message || err) }), streaming: false }
              : t
          )
        );
      }
    },
    [activeId, refreshSessions, connectBgTask]
  );

  const send = useCallback(
    async (text: string, fileIds?: string[], opts?: { skipUserTurn?: boolean }) => {
      const trimmed = text.trim();
      if (!trimmed) return;
      if (needsSetup) {
        toast(tr("chat.noKeyToast"), "info");
        setShowSettings(true);
        return;
      }
      if (busy) {
        // 运行中继续输入：进入队列，当前任务结束后自动发送。
        setQueuedTasks((prev) => [...prev, trimmed]);
        toast(tf("chat.queuedToast", { count: queuedTasks.length + 1 }), "info");
        return;
      }
      // `/bg <task>` dispatches a background sub-agent and keeps chatting.
      if (text.startsWith("/bg ")) {
        const body = text.slice(4).trim();
        if (body) return runBackgroundTask(body);
      }
      if (RESEARCH_RE.test(text)) {
        void planResearchOutline(text.trim());
        return;
      }
      setBusy(true);
      setRunMetrics(null);
      setActiveRunId(null);
      lastRunSeqRef.current = 0;
      const now = new Date().toISOString();
      const userTurn: Turn = { id: uuid(), role: "user", content: text, steps: [], ts: now };
      const assistantTurn: Turn = {
        id: uuid(),
        role: "assistant",
        content: "",
        steps: [],
        streaming: true,
        phase: "understanding",
        phaseHistory: [{ phase: "understanding", at: now }],
        narrative: undefined,
        ts: now,
      };
      setTurns((prev) => (opts?.skipUserTurn ? [...prev, assistantTurn] : [...prev, userTurn, assistantTurn]));

      const controller = new AbortController();
      abortRef.current = controller;
      try {
        const { sessionId: returnedSessionId } = await api.streamRun({
          task: text,
          sessionId: activeId,
          mode,
          project: activeProject,
          folder: activeProjectFolder,
          fileIds,
          signal: controller.signal,
          onEvent: enqueueStreamEvent,
        });
        // Fallback: ensure the session id is captured even if the `done`
        // event's onEvent handler didn't fire/propagate it, so the next turn
        // reuses the same session instead of starting a brand-new one.
        if (returnedSessionId) setActiveId(returnedSessionId);
      } catch (err: any) {
        flushStreamEvents();
        patchLast((t) => ({
          ...t,
          phase: "failed",
          failure: classifyFailure(err),
        }));
      } finally {
        flushStreamEvents();
        patchLast((t) => ({ ...t, streaming: false }));
        setBusy(false);
        abortRef.current = null;
        refreshSessions();
        refreshCheckpoints();
        refreshStatus();
        void refreshPendingApprovals();
      }
    },
    [busy, queuedTasks.length, needsSetup, activeId, activeProject, activeProjectFolder, mode, patchLast, enqueueStreamEvent, flushStreamEvents, refreshSessions, refreshCheckpoints, refreshStatus, refreshPendingApprovals, planResearchOutline, runBackgroundTask, toast]
  );

  const cancelQueuedTask = useCallback((index: number) => {
    setQueuedTasks((prev) => prev.filter((_, i) => i !== index));
  }, []);

  // 当前任务结束（busy=false）后，自动发送队列中下一条消息。
  useEffect(() => {
    if (busy || !backendReady || queuedTasks.length === 0) return;
    const [next, ...rest] = queuedTasks;
    setQueuedTasks(rest);
    void send(next);
  }, [busy, backendReady, queuedTasks, send]);

  const retryLast = useCallback(() => {
    if (busy) return;
    const lastUser = [...turns].reverse().find((turn) => turn.role === "user");
    if (!lastUser) return;
    // Drop the failed assistant reply only; the user's task stays in place.
    setTurns((prev) => {
      const copy = prev.slice();
      while (copy.length && copy[copy.length - 1].role === "assistant") copy.pop();
      return copy;
    });
    void send(lastUser.content, undefined, { skipUserTurn: true });
  }, [busy, turns, send]);

  const stop = useCallback(async () => {
    const runId = activeRunId;
    abortRef.current?.abort();
    const last = turns[turns.length - 1];
    const runActive = Boolean(
      busy || (last && last.role === "assistant" && (
        last.streaming || last.phase === "authorization" || last.phase === "waiting" || last.phase === "budget_exceeded" ||
        last.phase === "executing" || last.phase === "planning" || last.phase === "verifying" || last.phase === "delivering"
      )),
    );
    if (runId && runActive) {
      try {
        await api.cancelRun(runId);
        toast(tr("app.toast.runCancelled"), "info");
        setBusy(false);
        patchLast((t) => ({ ...t, streaming: false, phase: "cancelled" }));
        return;
      } catch {
        // Fall through: aborting the SSE stream is still useful on failure.
      }
    }
    toast(tr("app.toast.disconnected"), "info");
  }, [activeRunId, busy, turns, patchLast, toast]);

  const selectModel = useCallback(
    async (provider: string, m: string) => {
      const info = models.find((item) => item.provider === provider);
      if (info && info.has_key === false) {
        toast(tr("model.menu.configureFirst"), "info");
        setShowSettings(true);
        return;
      }
      try {
        const cfg = await api.setLLM(provider, m);
        setConfig((prev) => (prev ? { ...prev, llm: { ...prev.llm, ...cfg } } : prev));
        toast(tf("app.toast.modelSwitched", { model: m }), "ok");
        refreshStatus();
      } catch {
        toast(tr("app.toast.modelSwitchFailed"), "err");
      }
    },
    [models, refreshStatus, toast]
  );

  const saveConfig = useCallback(async () => {
    try {
      await api.saveConfig();
      toast(tr("app.toast.configSaved"), "ok");
      refreshStatus();
      checkConn();
    } catch {
      toast(tr("app.toast.configSaveFailed"), "err");
    }
  }, [toast, refreshStatus, checkConn]);

  // ---- shortcuts ----
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((o) => !o);
      } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "n") {
        e.preventDefault();
        newSession();
      } else if ((e.metaKey || e.ctrlKey) && e.key === ",") {
        e.preventDefault();
        setShowSettings(true);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [newSession]);

  // 标签页快捷键：⌘T 新建标签 · ⌘W 关闭当前标签 · ⌘1..9 切换标签。
  useEffect(() => {
    const onTabKey = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || e.altKey || e.shiftKey) return;
      const key = e.key.toLowerCase();
      if (key === "t") {
        e.preventDefault();
        openNewTab();
      } else if (key === "w") {
        if (!wsOpen || !wsActiveId) return;
        e.preventDefault();
        closeWorkspaceTab(wsActiveId);
      } else if (/^[1-9]$/.test(e.key)) {
        if (!wsOpen) return;
        const target = wsTabs[Number(e.key) - 1];
        if (!target) return;
        e.preventDefault();
        activateWorkspaceTab(target.id);
      }
    };
    window.addEventListener("keydown", onTabKey);
    return () => window.removeEventListener("keydown", onTabKey);
  }, [wsOpen, wsActiveId, wsTabs, openNewTab, closeWorkspaceTab, activateWorkspaceTab]);

  const commands: Cmd[] = useMemo(
    () => [
      { id: "new", name: tr("app.cmd.new.name"), desc: tr("app.cmd.new.desc"), icon: "plus", key: "⌘N", run: () => { newSession(); setPaletteOpen(false); } },
      { id: "theme", name: tr("app.cmd.theme.name"), desc: theme === "dark" ? tr("app.cmd.theme.toLight") : tr("app.cmd.theme.toDark"), icon: theme === "dark" ? "sun" : "moon", run: () => { toggleTheme(); setPaletteOpen(false); } },
      { id: "mode", name: mode === "task" ? tr("app.cmd.mode.toChat") : tr("app.cmd.mode.toTask"), desc: tr("app.cmd.mode.desc"), icon: "sliders", run: () => { setMode((m) => (m === "task" ? "chat" : "task")); setPaletteOpen(false); } },
      { id: "reconnect", name: tr("app.cmd.reconnect.name"), icon: "refresh", run: () => { checkConn(); refreshStatus(); toast(tr("app.toast.reconnected"), "info"); setPaletteOpen(false); } },
      { id: "sidebar", name: tr("app.cmd.sidebar.name"), desc: tr("app.cmd.sidebar.desc"), icon: "panelLeft", key: "⌘B", run: () => { toggleSidebar(); setPaletteOpen(false); } },
      { id: "newtab", name: tr("app.cmd.newtab.name"), desc: tr("app.cmd.newtab.desc"), icon: "panelRight", key: "⌘⇧B", run: () => { openWorkspace(); setPaletteOpen(false); } },
      // Every capability is reachable from the rail; the palette mirrors them
      // so keyboard-first users get the same set without hunting through menus.
      ...railItems.map((it) => ({
        id: `view:${it.id}`,
        name: tf("app.cmd.view.name", { label: it.label }),
        desc: it.hint,
        icon: it.icon,
        run: () => { setView(it.id); setPaletteOpen(false); },
      })),
      { id: "settings", name: tr("app.cmd.settings.name"), icon: "settings", key: "⌘,", run: () => { setShowSettings(true); setPaletteOpen(false); } },
    ],
    [theme, mode, newSession, checkConn, refreshStatus, toast, toggleTheme, toggleSidebar, openWorkspace, railItems]
  );

  const activeRail = railItems.find((r) => r.id === view);
  const isChat = view === "chat";
  const activeSession = useMemo(
    () => (activeId ? sessions.find((s) => s.id === activeId) || null : null),
    [sessions, activeId]
  );

  useEffect(() => {
    document.title = activeSession?.title ? `${activeSession.title} · Entelechy` : "Entelechy";
  }, [activeSession?.title]);

  const latestAssistant = [...turns].reverse().find((t) => t.role === "assistant");
  // A run stays "active" while it is streaming OR parked at a control point
  // (waiting for approval / paused / an unresolved last action) — so the
  // composer keeps showing Stop instead of flipping back to Send.
  const lastStep = latestAssistant?.steps[latestAssistant.steps.length - 1];
  const hasPendingApproval = Boolean(
    latestAssistant && (latestAssistant.authorization?.status === "pending" || latestAssistant.authorizations?.some((a) => a.status === "pending")),
  );
  const unresolvedAction = Boolean(lastStep && lastStep.kind === "action");
  const runParked = Boolean(
    latestAssistant && !latestAssistant.failure && (
      latestAssistant.phase === "authorization" || latestAssistant.phase === "waiting" ||
      latestAssistant.phase === "paused" || latestAssistant.phase === "budget_exceeded" ||
      hasPendingApproval || unresolvedAction
    ),
  );
  const chatRunning = busy || runParked;
  // 网页标签：只要工作区里还有网页标签就保持 BrowserTab 挂载（原生 webview 跨标签存活），
  // 切到其它类型标签时以 is-inactive 隐藏并关闭原生层。
  const browserTab = wsOpen && wsActiveTab?.kind === "browser" ? wsActiveTab : null;
  const hasBrowserTab = wsOpen && wsTabs.some((tab) => tab.kind === "browser");

  return (
    <div className="app">
      <div className="windowbar__drag-region" data-tauri-drag-region onMouseDown={startWindowDrag} aria-hidden="true" />
      <TopBar
        version={currentVersion}
        conn={conn}
        needsSetup={needsSetup}
        connError={connError}
        model={model}
        models={models}
        viewLabel={isChat ? activeSession?.title || tr("rail.chat.label") : activeRail?.label ?? tr("app.view.chat")}
        viewHint={activeRail?.hint}
        project={activeProject}
        folder={activeProjectFolder}
        onRefreshConn={reconnect}
        onSelectModel={selectModel}
        onOpenPalette={() => setPaletteOpen(true)}
        onOpenSettings={() => setShowSettings(true)}
      />
      {booting && <Splash status={tr("splash.starting")} />}
      {showSettings && (
        <Suspense fallback={null}>
          <SettingsPanel
            onClose={() => setShowSettings(false)}
            config={config}
            models={models}
            theme={theme}
            onSetTheme={setTheme}
            onSelectModel={selectModel}
            onSaveConfig={saveConfig}
            onRefreshConfig={refreshStatus}
            apiBase={apiBase}
            currentVersion={currentVersion}
            latestVersion={latestVersion}
            checkingUpdate={checkingUpdate}
            onCheckUpdate={checkUpdate}
            updateInfo={updateInfo}
            installingUpdate={installingUpdate}
            onInstallUpdate={installUpdate}
          />
        </Suspense>
      )}

      {researchOutline && (
        <Suspense fallback={null}>
          <ResearchOutlineModal
            topic={researchOutline.topic}
            initialFacets={researchOutline.facets}
            loading={researchOutline.loading}
            error={researchOutline.error}
            onReplan={() => void planResearchOutline(researchOutline.topic)}
            onCancel={() => setResearchOutline(null)}
            onConfirm={(facets) => {
              const topic = researchOutline.topic;
              setResearchOutline(null);
              void runResearch(topic, facets);
            }}
          />
        </Suspense>
      )}

      <div className={`workspace${sidebarOpen ? "" : " sidebar-collapsed"}`}>
        <Rail
          view={view}
          onView={openView}
          sidebarOpen={sidebarOpen}
          onToggleSidebar={toggleSidebar}
          onSettings={() => setShowSettings(true)}
          onPalette={() => setPaletteOpen(true)}
          theme={theme}
          onToggleTheme={toggleTheme}
        />

        {sidebarOpen && <div className="sidebar-scrim" onClick={toggleSidebar} aria-hidden="true" />}
        {sidebarOpen && (
          <Sidebar
            version={currentVersion}
            sessions={sessions}
            activeId={activeId}
            projects={[...new Set(sessions.map((s) => s.project || "default"))]}
            activeProject={activeProject}
            onSelect={(id) => { void loadSession(id); leaveWorkspace(); closeSidebarOnNarrow(); }}
            onNew={() => { newSession(); leaveWorkspace(); closeSidebarOnNarrow(); }}
            onSelectProject={(p) => { setActiveProject(p); setActiveId(null); setTurns([]); leaveWorkspace(); closeSidebarOnNarrow(); }}
            onNewProject={(name, folder) => {
              if (folder) {
                api.authorizeWorkspace(folder).catch((e) => {
                  console.warn("Failed to authorize project folder", e);
                });
              }
              setProjectFolders((prev) => ({ ...prev, [name]: folder }));
              setActiveProject(name);
              setActiveId(null);
              setTurns([]);
            }}
            onDelete={deleteSession}
            view={view}
            onView={openView}
            onToggleSidebar={toggleSidebar}
            onSettings={() => setShowSettings(true)}
            pendingSessionIds={pendingApprovals
              .map((a) => a.session_id)
              .filter((id): id is string => Boolean(id))}
            runningSessionIds={activeRuns
              .filter((r) => r.status === "running" || r.status === "queued")
              .map((r) => r.session_id)
              .filter((id): id is string => Boolean(id))}
          />
        )}

        <main className={`main${wsOpen ? " has-wstabs" : ""}`}>
          {/* 收起态首页：无顶栏/标签栏，主区域左上放展开侧栏，右上放原图标栏底部快捷操作。 */}
          {!sidebarOpen && isChat && !wsOpen && turns.length === 0 && (
            <div className="home-collapsed-bar">
              <button
                type="button"
                className="home-collapsed-btn home-collapsed-toggle"
                onClick={toggleSidebar}
                title={tr("rail.expand")}
                aria-label={tr("rail.expand")}
              >
                <Icon name="panelLeft" size={18} />
              </button>
              <div className="home-collapsed-quick">
                <button
                  type="button"
                  className="home-collapsed-btn"
                  onClick={() => setPaletteOpen(true)}
                  title={tr("rail.command.title")}
                  aria-label={tr("palette.title")}
                >
                  <Icon name="command" size={18} />
                </button>
                <button
                  type="button"
                  className="home-collapsed-btn"
                  onClick={toggleTheme}
                  title={theme === "dark" ? tr("rail.theme.toLight") : tr("rail.theme.toDark")}
                  aria-label={tr("rail.theme.toggle")}
                >
                  <Icon name={theme === "dark" ? "sun" : "moon"} size={18} />
                </button>
                <button
                  type="button"
                  className="home-collapsed-btn"
                  onClick={() => setShowSettings(true)}
                  title={tr("rail.settings")}
                  aria-label={tr("rail.settings")}
                >
                  <Icon name="settings" size={18} />
                </button>
              </div>
            </div>
          )}
          {wsOpen && (
            <WorkspaceTabBar
              tabs={wsTabs}
              activeId={wsActiveId}
              canGoBack={wsCanGoBack}
              canGoForward={wsCanGoForward}
              onBack={workspaceGoBack}
              onForward={workspaceGoForward}
              onSelect={activateWorkspaceTab}
              onClose={closeWorkspaceTab}
              onNewTab={openNewTab}
              onToggleSidebar={toggleSidebar}
              sidebarOpen={sidebarOpen}
            />
          )}
          {(!wsOpen || wsActiveTab?.kind === "origin") && (
            <>
          {isChat ? (
            <>
              <ChatPanel
              turns={turns}
              busy={chatRunning}
              mode={mode}
              onModeChange={setMode}
              onSend={send}
              queuedTasks={queuedTasks}
              onCancelQueued={cancelQueuedTask}
              onStop={stop}
              needsSetup={needsSetup}
              setupDismissed={setupDismissed}
              onDismissSetup={() => setSetupDismissed(true)}
              onOpenSettings={() => setShowSettings(true)}
              onRetryLast={retryLast}
              apiBase={apiBase}
              canPauseRun={Boolean(activeRunId) && busy && turns[turns.length - 1]?.phase !== "paused"}
              runPaused={Boolean(activeRunId) && !busy && turns[turns.length - 1]?.phase === "paused"}
              onPauseRun={pauseActiveRun}
              onResumeRun={resumeActiveRun}
              inspectorOpen={wsOpen && wsActiveTab?.kind === "origin"}
              onToggleInspector={openWorkspace}
              inspectorToggleLabel={tr("app.workspace.open")}
              sidebarCollapsed={!sidebarOpen}
              onToggleSidebar={toggleSidebar}
              model={model ? { provider: model.provider, model: model.model } : null}
              models={models}
              onSelectModel={selectModel}
              project={activeProject}
              folder={activeProjectFolder}
              projects={[...new Set(sessions.map((s) => s.project || "default"))]}
              onSelectProject={(p) => { setActiveProject(p); setActiveId(null); setTurns([]); }}
              sessionTitle={activeSession?.title}
              onOpenBrowser={openBrowserInWorkbench}
              onOpenArtifacts={handleOpenArtifacts}
              draftRequest={chatDraft}
              onChooseFolder={async () => {
                try {
                  const selected = await openDialog({
                    directory: true,
                    multiple: false,
                    title: tr("app.folderPicker.title"),
                  });
                  if (selected && typeof selected === "string") {
                    // Use the folder name as project name if no active project.
                    const name = selected.split("/").pop() || selected;
                    await api.authorizeWorkspace(selected).catch(() => {});
                    setProjectFolders((prev) => ({ ...prev, [name]: selected }));
                    setActiveProject(name);
                    setActiveId(null);
                    setTurns([]);
                  }
                } catch (err) {
                  console.warn("Folder picker failed", err);
                }
              }}
              permissionMode={permission?.mode}
              onPermissionModeChange={changePermissionMode}
              skills={skills}
              onUseSkill={(name) => { setView("chat"); send(tf("app.skillUsePrompt", { name })); }}
              onOpenSkills={() => setView("skills")}
              checkpoints={checkpoints}
              onRestoreCheckpoint={restoreCheckpoint}
              bgTasks={bgTasks}
              onCancelBgTask={cancelBgTask}
              onPauseBgTask={pauseBgTask}
              onResumeBgTask={resumeBgTask}
              onRetryBgTask={retryBgTask}
              onApprovePermission={handleApprovePermission}
              onBatchApprovePermission={handleBatchApprovePermission}
              onNotifyApproval={handleNotifyApproval}
              />
            </>
          ) : (
            // `view-host` neutralises each panel's modal chrome (see styles.css)
            // so the same components render as embedded, full-height views.
            <div className="view-host" key={view}>
              <Suspense fallback={<div className="view-loading">{tr("app.loading")}</div>}>
                {view === "evolution" && <EvolutionPanel onClose={goChat} />}
                {view === "tasks" && <TaskCenterPanel onClose={goChat} sessions={sessions} onOpenSession={(id) => { void loadSession(id); goChat(); }} />}
                {view === "automations" && <AutomationsPanel onClose={goChat} />}
                {view === "skills" && (
                  <SkillsPanel onClose={goChat} onOpenGateway={() => setView("gateway")} onUseSkill={(n) => { setView("chat"); send(tf("app.skillUsePrompt", { name: n })); }} />
                )}
                {view === "gateway" && <GatewayPanel onClose={goChat} />}
                {view === "trace" && <TracePanel onClose={goChat} sessionId={activeId} />}
              </Suspense>
            </div>
          )}
            </>
          )}
          {wsOpen && wsActiveTab && wsActiveTab.kind !== "origin" && wsActiveTab.kind !== "browser" && (
            <div className={`ws-tabbody ws-tabbody--${wsActiveTab.kind}`} role="tabpanel" aria-label={wsActiveTab.title}>
              {wsActiveTab.kind === "newtab" && (
                <NewTabPage
                  onOpenFolder={() => openTab({ kind: "files", title: tr("ws.tab.files"), icon: "folder" })}
                  onNewFile={() => void createNewFile()}
                  onOpenTerminal={() => openTab({ kind: "terminal", title: tr("ws.tab.terminal"), icon: "terminal" })}
                  onSearch={(query) => {
                    const spec = { kind: "browser" as const, title: browserTabTitle(query), icon: "globe", url: query };
                    if (wsActiveTab.kind === "newtab") openTabInPlace(wsActiveTab.id, spec);
                    else openTab(spec);
                  }}
                />
              )}
              {wsActiveTab.kind === "files" && (
                <FilesTab folder={activeProjectFolder} toast={toast} onQuoteToChat={quoteToChat} />
              )}
              {wsActiveTab.kind === "terminal" && <TerminalTab folder={activeProjectFolder} />}
              {wsActiveTab.kind === "artifact" && (
                <ArtifactPreview
                  name={wsActiveTab.path || wsActiveTab.title}
                  fsPath={wsActiveTab.fsPath}
                  onClose={() => closeWorkspaceTab(wsActiveTab.id)}
                />
              )}
            </div>
          )}
          {hasBrowserTab && (
            <div
              className={`ws-tabbody ws-tabbody--browser${browserTab ? "" : " is-inactive"}`}
              role="tabpanel"
              aria-label={browserTab ? browserTab.title : tr("ws.tab.browser")}
            >
              <BrowserTab
                tabId={browserTab ? browserTab.id : null}
                active={Boolean(browserTab)}
                initialUrl={browserTab?.url || ""}
                onTabMeta={(patch) => {
                  if (browserTab) updateWorkspaceTab(browserTab.id, patch);
                }}
                toast={toast}
              />
            </div>
          )}
        </main>
      </div>

      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} commands={commands} />
      <ConfirmDialog
        open={pendingPermission !== null}
        title={tr("perm.fullAuto.title")}
        description={tr("perm.fullAuto.warning")}
        confirmLabel={tr("perm.fullAuto.confirm")}
        cancelLabel={tr("dialog.cancel")}
        tone="danger"
        onConfirm={() => void confirmFullAuto()}
        onCancel={() => setPendingPermission(null)}
      />
    </div>
  );
}

export default function App() {
  return (
    <ToastProvider>
      <Shell />
    </ToastProvider>
  );
}
