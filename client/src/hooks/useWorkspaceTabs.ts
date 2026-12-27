import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { uuid } from "../lib/id";
import { t } from "../i18n/strings";

/**
 * 顶部标签工作区：右侧按钮打开的「新标签页」、产物/文件/终端/网页标签
 * 都挂在这里。标签工作区是叠在原页面之上的一层：
 *  - 打开时把原页面作为第一个标签（origin），关闭最后一个标签即回到原页面；
 *  - 关闭激活标签 → 优先右侧相邻，其次左侧相邻；
 *  - 关闭非激活标签 → 当前标签不变；
 *  - 「新标签页」去重：已存在空白新标签页时只聚焦它。
 */
export type WorkspaceTabKind =
  | "origin"
  | "newtab"
  | "artifact"
  | "files"
  | "browser"
  | "terminal";

export interface WorkspaceTab {
  id: string;
  kind: WorkspaceTabKind;
  title: string;
  icon: string;
  /** 产物标签：产物 / 文件名 */
  path?: string;
  /** 本地项目文件（如「新建文件」创建的 .md）：项目内相对路径，预览失败时按文本读取 */
  fsPath?: string;
  /** 网页标签：地址或搜索词 */
  url?: string;
}

export interface UseWorkspaceTabsOptions {
  /** 进入标签工作区前所在页面的标题（会话标题或视图名）。 */
  title: string;
  /** origin 标签的图标。 */
  icon?: string;
}

interface TabsState {
  tabs: WorkspaceTab[];
  activeId: string | null;
  back: string[];
  forward: string[];
}

const EMPTY: TabsState = { tabs: [], activeId: null, back: [], forward: [] };

type TabSpec = Omit<WorkspaceTab, "id">;

function makeTab(spec: TabSpec): WorkspaceTab {
  return { ...spec, id: uuid() };
}

/** 新标签进入时压入后退栈、清空前进栈。 */
function visit(state: TabsState, id: string): TabsState {
  if (state.activeId === id) return state;
  return {
    ...state,
    activeId: id,
    back: state.activeId ? [...state.back, state.activeId] : state.back,
    forward: [],
  };
}

function addTab(state: TabsState, tab: WorkspaceTab): TabsState {
  return {
    tabs: [...state.tabs, tab],
    activeId: tab.id,
    back: state.activeId ? [...state.back, state.activeId] : state.back,
    forward: [],
  };
}

function activateTab(state: TabsState, id: string): TabsState {
  if (!state.tabs.some((tab) => tab.id === id)) return state;
  return visit(state, id);
}

/** 标签工作区为空时，先把原页面登记成 origin 标签。 */
function ensureOrigin(state: TabsState, origin: { title: string; icon?: string }): TabsState {
  if (state.tabs.length > 0) return state;
  const tab = makeTab({ kind: "origin", title: origin.title, icon: origin.icon || "pen" });
  return { tabs: [tab], activeId: tab.id, back: [], forward: [] };
}

function sameTab(tab: WorkspaceTab, spec: TabSpec): boolean {
  if (tab.kind !== spec.kind) return false;
  if (spec.kind === "newtab") return true;
  return tab.path === spec.path && tab.url === spec.url;
}

function closeTabIn(state: TabsState, id: string): TabsState {
  const idx = state.tabs.findIndex((tab) => tab.id === id);
  if (idx < 0) return state;
  const rest = state.tabs.filter((tab) => tab.id !== id);
  // 最后一个标签关闭 → 退出标签工作区，回到进标签前的原页面。
  if (rest.length === 0) return EMPTY;
  const back = state.back.filter((x) => x !== id);
  const forward = state.forward.filter((x) => x !== id);
  if (id !== state.activeId) return { ...state, tabs: rest, back, forward };
  // 优先右侧相邻标签，没有右侧则落到左侧相邻。
  const next = rest[Math.min(idx, rest.length - 1)];
  return { tabs: rest, activeId: next.id, back, forward };
}

export interface UseWorkspaceTabsResult {
  tabs: WorkspaceTab[];
  activeId: string | null;
  activeTab: WorkspaceTab | null;
  /** 标签工作区是否展开（有任意标签即展开）。 */
  open: boolean;
  canGoBack: boolean;
  canGoForward: boolean;
  /** 右侧面板按钮：进入标签工作区并打开「新标签页」。 */
  openWorkspace: () => void;
  /** `+` 按钮：打开新标签页（已存在空白新标签页时只聚焦它）。 */
  openNewTab: () => void;
  /** 打开任意类型标签（同类型同目标已存在时聚焦已有标签）。 */
  openTab: (spec: TabSpec) => void;
  openTabInPlace: (id: string, spec: TabSpec) => void;
  /** 以标签打开产物 / 文件预览。 */
  openArtifactTab: (name: string, fsPath?: string) => void;
  activateTab: (id: string) => void;
  /** 更新标签标题 / 地址（内置浏览器把真实页面标题与重定向后的 URL 同步回标签）。 */
  updateTab: (id: string, patch: Partial<Pick<WorkspaceTab, "title" | "url">>) => void;
  closeTab: (id: string) => void;
  goBack: () => void;
  goForward: () => void;
  /** 退出标签工作区（回到原页面）。 */
  leaveWorkspace: () => void;
}

export function useWorkspaceTabs({ title, icon }: UseWorkspaceTabsOptions): UseWorkspaceTabsResult {
  const [state, setState] = useState<TabsState>(EMPTY);
  const originRef = useRef({ title, icon });
  originRef.current = { title, icon };

  // 会话 / 视图切换后同步 origin 标签标题。
  useEffect(() => {
    setState((prev) => {
      if (!prev.tabs.some((tab) => tab.kind === "origin")) return prev;
      let changed = false;
      const tabs = prev.tabs.map((tab) => {
        if (tab.kind !== "origin" || tab.title === title) return tab;
        changed = true;
        return { ...tab, title };
      });
      return changed ? { ...prev, tabs } : prev;
    });
  }, [title]);

  const openNewTab = useCallback(() => {
    setState((prev) => {
      const base = ensureOrigin(prev, originRef.current);
      const existing = base.tabs.find((tab) => tab.kind === "newtab");
      if (existing) return activateTab(base, existing.id);
      return addTab(base, makeTab({ kind: "newtab", title: t("ws.tab.new"), icon: "newTab" }));
    });
  }, []);

  const openWorkspace = useCallback(() => {
    openNewTab();
  }, [openNewTab]);

  const openTab = useCallback((spec: TabSpec) => {
    setState((prev) => {
      const base = ensureOrigin(prev, originRef.current);
      const existing = base.tabs.find((tab) => sameTab(tab, spec));
      if (existing) return activateTab(base, existing.id);
      return addTab(base, makeTab(spec));
    });
  }, []);

  /** 在当前标签内直接打开内容（如新标签页输入网址后原地变为网页标签）。 */
  const openTabInPlace = useCallback((id: string, spec: Omit<WorkspaceTab, "id">) => {
    setState((prev) => {
      const base = ensureOrigin(prev, originRef.current);
      const target = base.tabs.find((tab) => tab.id === id);
      if (!target) return base;
      const existing = base.tabs.find((tab) => tab.id !== id && sameTab(tab, spec));
      if (existing) {
        return activateTab({ ...base, tabs: base.tabs.filter((tab) => tab.id !== id) }, existing.id);
      }
      const tabs = base.tabs.map((tab) => (tab.id === id ? { ...tab, ...spec } : tab));
      return { ...base, tabs, activeId: id };
    });
  }, []);

  const openArtifactTab = useCallback(
    (name: string, fsPath?: string) => {
      const trimmed = name.trim();
      if (!trimmed) return;
      const base = trimmed.split(/[\\/]/).pop() || trimmed;
      openTab({ kind: "artifact", title: base, icon: "artifact", path: trimmed, fsPath });
    },
    [openTab]
  );

  const activate = useCallback((id: string) => {
    setState((prev) => activateTab(prev, id));
  }, []);

  const updateTab = useCallback((id: string, patch: Partial<Pick<WorkspaceTab, "title" | "url">>) => {
    setState((prev) => {
      let changed = false;
      const tabs = prev.tabs.map((tab) => {
        if (tab.id !== id) return tab;
        const next = { ...tab, ...patch };
        if (next.title === tab.title && next.url === tab.url) return tab;
        changed = true;
        return next;
      });
      return changed ? { ...prev, tabs } : prev;
    });
  }, []);

  const closeTab = useCallback((id: string) => {
    setState((prev) => closeTabIn(prev, id));
  }, []);

  const leaveWorkspace = useCallback(() => setState(EMPTY), []);

  const goBack = useCallback(() => {
    setState((prev) => {
      if (!prev.activeId || prev.back.length === 0) return prev;
      const target = prev.back[prev.back.length - 1];
      return {
        ...prev,
        activeId: target,
        back: prev.back.slice(0, -1),
        forward: [prev.activeId, ...prev.forward],
      };
    });
  }, []);

  const goForward = useCallback(() => {
    setState((prev) => {
      if (!prev.activeId || prev.forward.length === 0) return prev;
      const target = prev.forward[0];
      return {
        ...prev,
        activeId: target,
        back: [...prev.back, prev.activeId],
        forward: prev.forward.slice(1),
      };
    });
  }, []);

  const activeTab = useMemo(
    () => state.tabs.find((tab) => tab.id === state.activeId) || null,
    [state.tabs, state.activeId]
  );

  return {
    tabs: state.tabs,
    activeId: state.activeId,
    activeTab,
    open: state.tabs.length > 0,
    canGoBack: state.back.length > 0,
    canGoForward: state.forward.length > 0,
    openWorkspace,
    openNewTab,
    openTab,
    openTabInPlace,
    openArtifactTab,
    activateTab: activate,
    updateTab,
    closeTab,
    goBack,
    goForward,
    leaveWorkspace,
  };
}
