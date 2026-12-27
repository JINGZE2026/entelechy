import { useEffect, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import { t, useLocale } from "../i18n/strings";
import type { WorkspaceTab } from "../hooks/useWorkspaceTabs";

interface Props {
  tabs: WorkspaceTab[];
  activeId: string | null;
  canGoBack: boolean;
  canGoForward: boolean;
  onBack: () => void;
  onForward: () => void;
  onSelect: (id: string) => void;
  onClose: (id: string) => void;
  onNewTab: () => void;
  onToggleSidebar?: () => void;
  /** 侧栏当前是否展开：用于「收起侧栏 / 展开侧栏」的按钮说明。 */
  sidebarOpen?: boolean;
}

/** 顶部浏览器式标签栏：前进/后退 · 标签 · `+` · 全部标签 · 侧栏开关。 */
export default function WorkspaceTabBar({
  tabs,
  activeId,
  canGoBack,
  canGoForward,
  onBack,
  onForward,
  onSelect,
  onClose,
  onNewTab,
  onToggleSidebar,
  sidebarOpen = true,
}: Props) {
  useLocale();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!menuOpen) return;
    const onDoc = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) setMenuOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMenuOpen(false);
    };
    document.addEventListener("mousedown", onDoc);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      document.removeEventListener("keydown", onKey);
    };
  }, [menuOpen]);

  return (
    <div className="ws-tabbar">
      {onToggleSidebar && !sidebarOpen && (
        <button
          type="button"
          className="ws-tabbar__icon ws-tabbar__toggle"
          onClick={onToggleSidebar}
          title={t("rail.expand")}
          aria-label={t("rail.expand")}
        >
          <Icon name="panelLeft" size={16} />
        </button>
      )}
      <div className="ws-tabbar__nav">
        <button
          type="button"
          className="ws-tabbar__icon"
          onClick={onBack}
          disabled={!canGoBack}
          title={t("ws.tab.back")}
          aria-label={t("ws.tab.back")}
        >
          <Icon name="arrowLeft" size={15} />
        </button>
        <button
          type="button"
          className="ws-tabbar__icon"
          onClick={onForward}
          disabled={!canGoForward}
          title={t("ws.tab.forward")}
          aria-label={t("ws.tab.forward")}
        >
          <Icon name="arrowRight" size={15} />
        </button>
      </div>

      {/* 标签用普通按钮 + aria-current 表达激活态：关闭按钮与标签并列，
          套 ARIA tablist 会因非 tab 子节点（关闭按钮）触发 axe aria-required-children。 */}
      <div className="ws-tabbar__tabs" role="group" aria-label={t("ws.tab.list")}>
        {tabs.map((tab) => {
          const active = tab.id === activeId;
          return (
            <div key={tab.id} className={`ws-tab${active ? " is-active" : ""}`}>
              <button
                type="button"
                aria-current={active ? "page" : undefined}
                className="ws-tab__btn"
                onClick={() => onSelect(tab.id)}
                title={tab.title}
              >
                <Icon name={tab.icon} size={14} />
                <span className="ws-tab__label">{tab.title}</span>
              </button>
              <button
                type="button"
                className="ws-tab__close"
                onClick={() => onClose(tab.id)}
                title={t("ws.tab.close")}
                aria-label={`${t("ws.tab.close")}：${tab.title}`}
              >
                <Icon name="x" size={12} />
              </button>
            </div>
          );
        })}
      </div>

      <button
        type="button"
        className="ws-tabbar__add"
        onClick={onNewTab}
        title={t("ws.tab.newTab")}
        aria-label={t("ws.tab.newTab")}
      >
        <Icon name="plus" size={15} />
      </button>

      <span className="ws-tabbar__spacer" />

      <div className="ws-tabbar__actions" ref={menuRef}>
        <button
          type="button"
          className={`ws-tabbar__icon${menuOpen ? " is-on" : ""}`}
          onClick={() => setMenuOpen((open) => !open)}
          title={t("ws.tab.list")}
          aria-label={t("ws.tab.list")}
          aria-expanded={menuOpen}
        >
          <Icon name="listLines" size={15} />
        </button>
        {menuOpen && (
          <div className="ws-tabbar__menu" role="menu">
            {tabs.map((tab) => (
              <button
                type="button"
                role="menuitem"
                key={tab.id}
                className={`ws-tabbar__menu-item${tab.id === activeId ? " is-active" : ""}`}
                onClick={() => {
                  onSelect(tab.id);
                  setMenuOpen(false);
                }}
              >
                <Icon name={tab.icon} size={13} />
                <span>{tab.title}</span>
              </button>
            ))}
          </div>
        )}
        {onToggleSidebar && sidebarOpen && (
          <button
            type="button"
            className="ws-tabbar__icon ws-tabbar__icon--square"
            onClick={onToggleSidebar}
            title={t("rail.collapse")}
            aria-label={t("rail.collapse")}
          >
            <Icon name="expand" size={15} />
          </button>
        )}
      </div>
    </div>
  );
}
