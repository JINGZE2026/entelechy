import { useCallback, useState } from "react";

export interface UseWorkbenchOptions {
  /** Switch the main region back to chat (used by "quote to chat"). */
  onOpenChat: () => void;
}

export interface UseWorkbenchResult {
  /** 「在工作台打开」请求：App 收到后以网页标签打开。 */
  browserRequest: { url: string; nonce: number } | null;
  /** 「引用到对话」草稿：注入 Composer 输入框。 */
  chatDraft: { text: string; nonce: number } | null;
  openBrowserInWorkbench: (url: string) => void;
  quoteToChat: (text: string) => void;
}

/**
 * 工作台与对话之间的两处联动：引用内容回对话、把外部链接交给网页标签。
 * 右侧抽屉在 1.15.0 收敛为顶部标签工作区后，这里不再持有抽屉/页签状态。
 */
export function useWorkbench({ onOpenChat }: UseWorkbenchOptions): UseWorkbenchResult {
  const [browserRequest, setBrowserRequest] = useState<{ url: string; nonce: number } | null>(null);
  const [chatDraft, setChatDraft] = useState<{ text: string; nonce: number } | null>(null);

  const quoteToChat = useCallback(
    (text: string) => {
      onOpenChat();
      setChatDraft({ text, nonce: Date.now() });
    },
    [onOpenChat]
  );

  const openBrowserInWorkbench = useCallback((url: string) => {
    setBrowserRequest({ url, nonce: Date.now() });
  }, []);

  return { browserRequest, chatDraft, openBrowserInWorkbench, quoteToChat };
}
