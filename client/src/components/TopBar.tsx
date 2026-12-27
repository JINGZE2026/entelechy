import { useEffect, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import { projectLabel } from "../lib/projectLabel";
import { t, tf } from "../i18n/strings";
import { modelCapabilityKeys } from "../lib/models";
import type { ModelProviderInfo } from "../api";
import type { ConnState } from "../types";

export interface ModelInfo {
  provider: string;
  model: string;
  base_url: string;
}

interface Props {
  version: string;
  conn: ConnState;
  needsSetup: boolean;
  connError?: string | null;
  model: ModelInfo | null;
  models: ModelProviderInfo[];
  /** Label of the capability currently occupying the main region. */
  viewLabel: string;
  viewHint?: string;
  project?: string;
  folder?: string;
  onRefreshConn: () => void;
  onSelectModel: (provider: string, model: string) => void;
  onOpenPalette: () => void;
  onOpenSettings?: () => void;
}

export default function TopBar({
  version,
  conn,
  needsSetup,
  connError,
  model,
  models,
  viewLabel,
  viewHint,
  project,
  folder,
  onRefreshConn,
  onSelectModel,
  onOpenPalette,
  onOpenSettings,
}: Props) {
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

  const connLabel =
    conn === "offline"
      ? t("topbar.conn.offline")
      : conn === "online" && needsSetup
      ? t("topbar.conn.setup")
      : conn === "online"
      ? t("topbar.conn.online")
      : t("topbar.conn.checking");
  const connClass =
    conn === "offline" ? "offline" : conn === "online" && needsSetup ? "setup" : conn === "online" ? "online" : "";

  return (
    <header className="topbar">
      <div className="topbar__identity">
        <img src="/logo.png" alt="" className="topbar__identity-mark logo-img" aria-hidden />
        <span className="topbar__identity-name">Entelechy</span>
        <span className="topbar__release"><b>v{version}</b></span>
      </div>
      <span className="topbar__identity-divider" />
      <div className="topbar__crumb">
        <span className="topbar__workspace-mark"><Icon name="folder" size={12} /></span>
        <span className="topbar__workspace-name">{projectLabel(project)}</span>
        <span className="topbar__crumb-divider">/</span>
        <span className="topbar__crumb-view">{viewLabel}</span>
        {viewHint && <span className="topbar__crumb-hint">{viewHint}</span>}
        {folder && <span className="topbar__folder-path" title={folder}>{folder}</span>}
      </div>

      <div className="topbar__spacer" />

      <button type="button" className="topbar__command" onClick={onOpenPalette} title={t("topbar.palette.open")}>
        <Icon name="search" size={13} />
        <span>{t("topbar.palette.search")}</span>
        <kbd>⌘K</kbd>
      </button>

      <div
        className={`pill ${connClass}`}
        onClick={onRefreshConn}
        title={connError ? tf("topbar.conn.error", { error: connError }) : t("topbar.conn.retryHint")}
      >
        <span className="led" />
        {connLabel}
      </div>

      <div style={{ position: "relative" }} ref={menuRef}>
        <button type="button" className={`modelchip${needsSetup ? " is-warn" : ""}`} onClick={() => setMenuOpen((o) => !o)} title={needsSetup ? t("model.menu.configureFirst") : t("topbar.model.switch")}>
          <span className="mc-dot" />
          <span>{model ? (needsSetup ? `${model.model} · ${t("model.status.unconfigured")}` : model.model) : t("topbar.model.unconfigured")}</span>
          <span className="mc-caret"><Icon name="chevronDown" size={13} /></span>
        </button>
        {menuOpen && (
          <div className="menu">
            <div className="menu__label">{t("topbar.model.select")}</div>
            {needsSetup && (
              <div className="menu__hint menu__hint--warn">
                <span>{t("model.menu.configureFirst")}</span>
                {onOpenSettings && (
                  <button type="button" className="chip chip--primary" onClick={() => { setMenuOpen(false); onOpenSettings(); }}>
                    {t("model.action.configure")}
                  </button>
                )}
              </div>
            )}
            {models.length === 0 && <div style={{ padding: "8px 10px", color: "var(--text-3)", fontSize: 12 }}>{t("topbar.model.noBackend")}</div>}
            {models.map((g) => {
              const configured = g.has_key !== false;
              return (
                <div key={g.provider}>
                  <div className="menu__label" style={{ paddingTop: 10, display: "flex", justifyContent: "space-between", gap: 8 }}>
                    <span>{g.label}</span>
                    <span className={`model-provider-state${configured ? " is-on" : " is-off"}`}>
                      {configured ? t("model.menu.providerConfigured") : t("model.menu.providerUnconfigured")}
                    </span>
                  </div>
                  {g.models.map((m) => {
                    const active = model && model.provider === g.provider && model.model === m;
                    return (
                      <div
                        key={m}
                        className={`menu__item ${active ? "active" : ""}${configured ? "" : " is-unavailable"}`}
                        onClick={() => {
                          if (!configured) {
                            setMenuOpen(false);
                            onOpenSettings?.();
                            return;
                          }
                          onSelectModel(g.provider, m);
                          setMenuOpen(false);
                        }}
                      >
                        <Icon name="zap" size={14} />
                        <span>{m}</span>
                        <span className="model-caps">
                          {modelCapabilityKeys(m).map((k) => <span className="model-cap" key={k}>{t(k)}</span>)}
                        </span>
                        {!configured
                          ? <span className="model-configure">{t("model.action.configure")}</span>
                          : active && <span className="mi-check"><Icon name="check" size={14} /></span>}
                      </div>
                    );
                  })}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Sidebar / inspector are fixed (per Codex/WorkBuddy) — no layout toggles. */}
    </header>
  );
}
