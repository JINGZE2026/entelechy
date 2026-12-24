import { useCallback, useEffect, useState } from "react";
import { logIgnored } from "../lib/log";

export type WorkbenchTab = "monitor" | "artifacts" | "browser" | "files" | "changes" | "terminal";

const VALID_TABS: WorkbenchTab[] = ["monitor", "artifacts", "browser", "files", "changes", "terminal"];
const DRAWER_KEY = "entelechy_drawer_open_v2";

export interface UseWorkbenchOptions {
  /** Active session id (or null for the default workspace view). */
  sessionId: string | null;
  /** Switch the main region back to chat (used by "quote to chat"). */
  onOpenChat: () => void;
  /** Open the inspector/workbench drawer if it is currently hidden. */
  onOpenWorkbench: () => void;
}

export interface UseWorkbenchResult {
  workbenchTab: WorkbenchTab;
  changeWorkbenchTab: (tab: WorkbenchTab) => void;
  browserRequest: { url: string; nonce: number } | null;
  chatDraft: { text: string; nonce: number } | null;
  openBrowserInWorkbench: (url: string) => void;
  /** Jump to the artifacts tab (inline deliverable cards in chat). */
  openArtifactsInWorkbench: () => void;
  quoteToChat: (text: string) => void;
}

/**
 * Owns the result-workbench surface state: active tab (persisted per session),
 * browser navigation requests and "quote to chat" drafts.
 */
export function useWorkbench({ sessionId, onOpenChat, onOpenWorkbench }: UseWorkbenchOptions): UseWorkbenchResult {
  const [workbenchTab, setWorkbenchTab] = useState<WorkbenchTab>("artifacts");
  const [browserRequest, setBrowserRequest] = useState<{ url: string; nonce: number } | null>(null);
  const [chatDraft, setChatDraft] = useState<{ text: string; nonce: number } | null>(null);

  useEffect(() => {
    let saved: string | null = null;
    try {
      saved = localStorage.getItem(`entelechy_workbench_tab_v1:${sessionId || "default"}`);
    } catch (err) {
      logIgnored("read_workbench_tab", err);
    }
    setWorkbenchTab(saved && VALID_TABS.includes(saved as WorkbenchTab) ? (saved as WorkbenchTab) : "artifacts");
  }, [sessionId]);

  const persistTab = useCallback(
    (tab: WorkbenchTab) => {
      try {
        localStorage.setItem(`entelechy_workbench_tab_v1:${sessionId || "default"}`, tab);
      } catch (err) {
        logIgnored("persist_workbench_tab", err);
      }
    },
    [sessionId]
  );

  const changeWorkbenchTab = useCallback(
    (tab: WorkbenchTab) => {
      setWorkbenchTab(tab);
      persistTab(tab);
    },
    [persistTab]
  );

  const quoteToChat = useCallback(
    (text: string) => {
      onOpenChat();
      setChatDraft({ text, nonce: Date.now() });
    },
    [onOpenChat]
  );

  const openBrowserInWorkbench = useCallback(
    (url: string) => {
      setWorkbenchTab("browser");
      persistTab("browser");
      onOpenWorkbench();
      try {
        localStorage.setItem(DRAWER_KEY, "1");
      } catch (err) {
        logIgnored("persist_drawer_open", err);
      }
      setBrowserRequest({ url, nonce: Date.now() });
    },
    [onOpenWorkbench, persistTab]
  );

  const openArtifactsInWorkbench = useCallback(() => {
    setWorkbenchTab("artifacts");
    persistTab("artifacts");
    onOpenWorkbench();
    try {
      localStorage.setItem(DRAWER_KEY, "1");
    } catch (err) {
      logIgnored("persist_drawer_open", err);
    }
  }, [onOpenWorkbench, persistTab]);

  return {
    workbenchTab,
    changeWorkbenchTab,
    browserRequest,
    chatDraft,
    openBrowserInWorkbench,
    openArtifactsInWorkbench,
    quoteToChat,
  };
}
