import { useCallback, useEffect, useMemo, useState } from "react";
import { Icon } from "../lib/icons";
import { t, tf } from "../i18n/strings";
import * as api from "../api";
import type { ComputerStatus, GatewayChannelInfo, McpServerInfo, RemoteSkill, SkillMarketItem } from "../api";
import ConfirmDialog from "./ConfirmDialog";
import { ActionCard, errorMessage, skillDisplay, type Notify } from "./capabilityShared";

interface ActionProps {
  notify: Notify;
  onMutated?: () => void;
}

function sourceKey(source: string): Parameters<typeof t>[0] | null {
  const map: Record<string, Parameters<typeof t>[0]> = {
    builtin: "cap.source.builtin",
    user: "cap.source.user",
    project: "cap.source.project",
    installed: "cap.source.installed",
  };
  return map[source] || null;
}

// ---------------------------------------------------------------------------
// 电脑操控权限引导
// ---------------------------------------------------------------------------

export function ComputerActionCard({ notify, onMutated }: ActionProps) {
  const [status, setStatus] = useState<ComputerStatus | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setStatus(await api.getComputerStatus());
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const request = useCallback(async (openSettings: boolean) => {
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      const res = await api.requestComputerPermissions(openSettings);
      setStatus((prev) =>
        prev ? { ...prev, screen_recording: res.screen_recording, accessibility: res.accessibility } : prev
      );
      if (openSettings) {
        setNote(t("cap.act.computer.opened"));
      } else {
        setNote(res.screen_recording && res.accessibility ? t("cap.act.computer.granted") : t("cap.act.computer.requested"));
      }
      const fresh = await api.getComputerStatus().catch(() => null);
      if (fresh) setStatus(fresh);
      onMutated?.();
    } catch (err) {
      setError(errorMessage(err));
      notify({ ok: false, text: tf("cap.cfg.saveFailed", { error: errorMessage(err) }) });
    } finally {
      setBusy(false);
    }
  }, [notify, onMutated]);

  const supported = status?.supported !== false;
  const bothGranted = Boolean(status?.screen_recording && status?.accessibility);

  return (
    <ActionCard
      icon="desktop"
      kind="computer"
      action="computer"
      title={t("cap.act.computer.title")}
      desc={t("cap.act.computer.desc")}
      summary={
        status && supported ? (
          <span className={`capability-status ${bothGranted ? "ok" : "warn"}`}>
            {bothGranted ? t("cap.act.computer.granted") : t("cap.act.computer.missing")}
          </span>
        ) : null
      }
    >
      {status && !supported && (
        <p className="capability-act__hint" role="status">
          <Icon name="info" size={14} /> {t("cap.act.computer.unsupported")}
        </p>
      )}
      {status && supported && (
        <div className="capability-act__row">
          <span className={`capability-pill ${status.screen_recording ? "ok" : "warn"}`}>
            <Icon name={status.screen_recording ? "check" : "alert"} size={13} />
            {t("cap.act.computer.screen")} · {status.screen_recording ? t("cap.act.computer.granted") : t("cap.act.computer.missing")}
          </span>
          <span className={`capability-pill ${status.accessibility ? "ok" : "warn"}`}>
            <Icon name={status.accessibility ? "check" : "alert"} size={13} />
            {t("cap.act.computer.ax")} · {status.accessibility ? t("cap.act.computer.granted") : t("cap.act.computer.missing")}
          </span>
        </div>
      )}
      {status && supported && (
        <p className="capability-act__hint">{t("cap.act.computer.hint")}</p>
      )}
      {note && <p className="capability-act__note" role="status">{note}</p>}
      {error && (
        <p className="capability-act__error" role="alert">
          <Icon name="alert" size={14} /> {error}
        </p>
      )}
      <div className="capability-act__actions">
        <button type="button" className="btn primary" onClick={() => void request(false)} disabled={busy || loading || !supported}>
          <Icon name="shield" size={14} /> {t("cap.act.computer.request")}
        </button>
        <button type="button" className="btn" onClick={() => void request(true)} disabled={busy || loading || !supported}>
          <Icon name="settings" size={14} /> {t("cap.act.computer.openSettings")}
        </button>
        <button type="button" className="btn" onClick={() => void load()} disabled={loading || busy}>
          <Icon name="refresh" size={14} /> {t("cap.act.computer.refresh")}
        </button>
      </div>
    </ActionCard>
  );
}

// ---------------------------------------------------------------------------
// MCP 服务器管理
// ---------------------------------------------------------------------------

export function McpActionCard({ notify, onMutated }: ActionProps) {
  const [servers, setServers] = useState<McpServerInfo[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [addOpen, setAddOpen] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [removeTarget, setRemoveTarget] = useState<string | null>(null);
  const [oauthStatus, setOauthStatus] = useState<Record<string, api.McpOAuthStatus>>({});
  const [authUrls, setAuthUrls] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const list = await api.getMcpServers();
      setServers(list);
      const statuses: Record<string, api.McpOAuthStatus> = {};
      await Promise.all(list.map(async (srv) => {
        try {
          const status = await api.getMcpOAuthStatus(srv.name);
          if (status.oauth_configured) statuses[srv.name] = status;
        } catch {
          /* server without OAuth config */
        }
      }));
      setOauthStatus(statuses);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const add = useCallback(async () => {
    const trimmedName = name.trim();
    const trimmedUrl = url.trim();
    if (!trimmedName || !trimmedUrl || busy) return;
    setBusy("add");
    setError(null);
    try {
      await api.addMcpServer({ name: trimmedName, url: trimmedUrl });
      setName("");
      setUrl("");
      setAddOpen(false);
      notify({ ok: true, text: tf("cap.act.mcp.added", { name: trimmedName }) });
      await load();
      onMutated?.();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }, [name, url, busy, load, notify, onMutated]);

  const startOAuth = useCallback(async (server: string) => {
    if (busy) return;
    setBusy(server);
    setError(null);
    try {
      const flow = await api.startMcpOAuth(server);
      setAuthUrls((prev) => ({ ...prev, [server]: flow.authorization_url }));
      if (api.isTauri()) {
        await api.tauriInvoke("open_external_url", { url: flow.authorization_url }).catch(() => {
          window.open(flow.authorization_url, "_blank", "noopener,noreferrer");
        });
      } else {
        window.open(flow.authorization_url, "_blank", "noopener,noreferrer");
      }
      notify({ ok: true, text: t("cap.act.mcp.oauth.opened") });
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }, [busy, notify]);

  const refreshOAuth = useCallback(async (server: string, mode: "status" | "token" = "status") => {
    if (busy) return;
    setBusy(server);
    setError(null);
    try {
      const status = mode === "token" ? await api.refreshMcpOAuth(server) : await api.getMcpOAuthStatus(server);
      setOauthStatus((prev) => ({ ...prev, [server]: status }));
      if (status.authorized && !status.expired) {
        setAuthUrls((prev) => {
          const next = { ...prev };
          delete next[server];
          return next;
        });
        notify({
          ok: true,
          text: tf(mode === "token" ? "cap.act.mcp.oauth.tokenRefreshed" : "cap.act.mcp.oauth.authorizedMsg", { name: server }),
        });
        await load();
        onMutated?.();
      } else {
        notify({ ok: true, text: t("cap.act.mcp.oauth.pending") });
      }
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }, [busy, load, notify, onMutated]);

  const refresh = useCallback(async (server: string) => {
    if (busy) return;
    setBusy(server);
    setError(null);
    try {
      await api.refreshMcpServer(server);
      notify({ ok: true, text: tf("cap.act.mcp.refreshed", { name: server }) });
      await load();
      onMutated?.();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }, [busy, load, notify, onMutated]);

  const confirmRemove = useCallback(async () => {
    const target = removeTarget;
    if (!target || busy) return;
    setBusy(target);
    setError(null);
    try {
      await api.removeMcpServer(target);
      setRemoveTarget(null);
      notify({ ok: true, text: tf("cap.act.mcp.removed", { name: target }) });
      await load();
      onMutated?.();
    } catch (err) {
      setRemoveTarget(null);
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }, [removeTarget, busy, load, notify, onMutated]);

  return (
    <ActionCard
      icon="connector"
      kind="mcp"
      action="mcp"
      title={t("cap.act.mcp.title")}
      desc={t("cap.act.mcp.desc")}
      summary={
        servers.length > 0 ? (
          <span className="capability-summary">{tf("cap.act.mcp.summary", { count: servers.length })}</span>
        ) : null
      }
    >
      {loading && !servers.length && <p className="capability-act__hint">{t("cap.act.mcp.loading")}</p>}
      {error && (
        <p className="capability-act__error" role="alert">
          <Icon name="alert" size={14} /> {t("cap.act.mcp.error")} · {error}
        </p>
      )}
      {!loading && !error && servers.length === 0 && (
        <p className="capability-act__hint">{t("cap.mcp.emptyDesc")}</p>
      )}
      {servers.length > 0 && (
        <ul className="capability-act__list">
          {servers.map((server) => {
            const oauth = oauthStatus[server.name];
            const authUrl = authUrls[server.name];
            const oauthReady = Boolean(oauth?.oauth_configured && oauth.authorized && !oauth.expired);
            return (
              <li className="capability-act__item" key={server.name}>
                <div className="capability-act__item-main">
                  <strong>{server.name}</strong>
                  <span className={`capability-badge ${server.connected ? "ok" : "err"}`}>
                    {server.connected ? t("cap.act.mcp.connected") : t("cap.act.mcp.disconnected")}
                  </span>
                  {oauth?.oauth_configured && (
                    <span className={`capability-badge ${oauthReady ? "ok" : "err"}`}>
                      {oauthReady ? t("cap.act.mcp.oauth.authorized") : t("cap.act.mcp.oauth.unauthorized")}
                    </span>
                  )}
                  <span className="capability-act__item-url">{server.url || server.transport}</span>
                  <span className="capability-act__item-meta">
                    {tf("cap.mcp.toolCount", { count: server.tool_count })}
                  </span>
                </div>
                <div className="capability-act__item-actions">
                  {oauth?.oauth_configured && !oauthReady && (
                    <button
                      type="button"
                      className="capability-add"
                      onClick={() => void startOAuth(server.name)}
                      disabled={busy === server.name}
                      title={t("cap.act.mcp.oauth.authorize")}
                      aria-label={`${t("cap.act.mcp.oauth.authorize")} ${server.name}`}
                    >
                      {t("cap.act.mcp.oauth.authorize")}
                    </button>
                  )}
                  {(authUrl || (oauth?.oauth_configured && !oauthReady)) && (
                    <button
                      type="button"
                      className="capability-add"
                      onClick={() => void refreshOAuth(server.name, "status")}
                      disabled={busy === server.name}
                      title={t("cap.act.mcp.oauth.refreshStatus")}
                      aria-label={`${t("cap.act.mcp.oauth.refreshStatus")} ${server.name}`}
                    >
                      {t("cap.act.mcp.oauth.refreshStatus")}
                    </button>
                  )}
                  {oauth?.has_refresh_token && (
                    <button
                      type="button"
                      className="capability-add"
                      onClick={() => void refreshOAuth(server.name, "token")}
                      disabled={busy === server.name}
                      title={t("cap.act.mcp.oauth.refreshToken")}
                      aria-label={`${t("cap.act.mcp.oauth.refreshToken")} ${server.name}`}
                    >
                      {t("cap.act.mcp.oauth.refreshToken")}
                    </button>
                  )}
                  <button
                    type="button"
                    className="capability-add"
                    onClick={() => void refresh(server.name)}
                    disabled={busy === server.name}
                    title={t("cap.act.mcp.refresh")}
                    aria-label={`${t("cap.act.mcp.refresh")} ${server.name}`}
                  >
                    <Icon name="refresh" size={14} />
                  </button>
                  <button
                    type="button"
                    className="capability-more"
                    onClick={() => setRemoveTarget(server.name)}
                    disabled={busy === server.name}
                    title={t("cap.act.mcp.remove")}
                    aria-label={`${t("cap.act.mcp.remove")} ${server.name}`}
                  >
                    <Icon name="trash" size={13} />
                  </button>
                </div>
                {authUrl && (
                  <div className="capability-act__oauth">
                    <input
                      readOnly
                      value={authUrl}
                      aria-label={t("cap.act.mcp.oauth.authUrl")}
                      onFocus={(event) => event.currentTarget.select()}
                    />
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {addOpen ? (
        <div className="capability-act__form">
          <input
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder={t("cap.mcp.namePh")}
            aria-label={t("cap.mcp.namePh")}
          />
          <input
            value={url}
            onChange={(event) => setUrl(event.target.value)}
            placeholder={t("cap.mcp.urlPh")}
            aria-label={t("cap.mcp.urlPh")}
            onKeyDown={(event) => {
              if (event.key === "Enter") void add();
            }}
          />
          <div className="capability-act__actions">
            <button type="button" className="btn primary" onClick={() => void add()} disabled={!name.trim() || !url.trim() || busy === "add"}>
              <Icon name="plus" size={14} /> {t("cap.mcp.add")}
            </button>
            <button type="button" className="btn" onClick={() => setAddOpen(false)} disabled={busy === "add"}>
              {t("cap.cancel")}
            </button>
          </div>
        </div>
      ) : (
        <div className="capability-act__actions">
          <button type="button" className="btn" onClick={() => setAddOpen(true)}>
            <Icon name="plus" size={14} /> {t("cap.act.mcp.add")}
          </button>
          <button type="button" className="btn" onClick={() => void load()} disabled={loading || Boolean(busy)}>
            <Icon name="refresh" size={14} /> {t("cap.act.mcp.refresh")}
          </button>
        </div>
      )}
      <ConfirmDialog
        open={removeTarget !== null}
        title={t("cap.act.mcp.confirmTitle")}
        description={tf("cap.act.mcp.confirmDesc", { name: removeTarget || "" })}
        confirmLabel={t("cap.act.mcp.confirmLabel")}
        cancelLabel={t("cap.cancel")}
        tone="danger"
        onConfirm={() => void confirmRemove()}
        onCancel={() => setRemoveTarget(null)}
      />
    </ActionCard>
  );
}

// ---------------------------------------------------------------------------
// 消息网关
// ---------------------------------------------------------------------------

export function GatewayActionCard({ notify, onOpenGateway }: { notify: Notify; onOpenGateway?: () => void }) {
  const [channels, setChannels] = useState<GatewayChannelInfo[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const status = await api.getGatewayStatus();
      setChannels(Object.values(status.channels || {}));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const test = useCallback(async (channel: GatewayChannelInfo) => {
    if (busy) return;
    setBusy(channel.id);
    try {
      const res = await api.testGateway(channel.id);
      const label = channel.label || channel.id;
      notify({
        ok: Boolean(res.ok),
        text: res.ok ? tf("cap.act.gateway.testOk", { label }) : res.error || tf("cap.act.gateway.testFail", { label }),
      });
      await load();
    } catch (err) {
      notify({ ok: false, text: tf("cap.act.gateway.testFail", { label: channel.label || channel.id }) });
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }, [busy, load, notify]);

  const sorted = useMemo(
    () => [...channels].sort((a, b) => Number(b.bound) - Number(a.bound)),
    [channels]
  );

  const boundCount = sorted.filter((channel) => channel.bound).length;

  return (
    <ActionCard
      icon="gateway"
      kind="gateway"
      action="gateway"
      title={t("cap.act.gateway.title")}
      desc={t("cap.act.gateway.desc")}
      summary={
        sorted.length > 0 ? (
          <span className="capability-summary">
            {tf("cap.act.gateway.summary", { bound: boundCount, total: sorted.length })}
          </span>
        ) : null
      }
    >
      {loading && !channels.length && <p className="capability-act__hint">{t("cap.loading")}</p>}
      {error && (
        <p className="capability-act__error" role="alert">
          <Icon name="alert" size={14} /> {t("cap.act.gateway.error")} · {error}
        </p>
      )}
      {!loading && !error && !sorted.length && <p className="capability-act__hint">{t("cap.act.gateway.empty")}</p>}
      {sorted.length > 0 && (
        <ul className="capability-act__list">
          {sorted.map((channel) => {
            const active = channel.bound && channel.enabled;
            return (
              <li className="capability-act__item" key={channel.id}>
                <div className="capability-act__item-main">
                  <strong>{channel.label || channel.id}</strong>
                  <span className={`capability-badge ${channel.bound ? "ok" : ""}`}>
                    {channel.bound ? t("cap.act.gateway.bound") : t("cap.act.gateway.unbound")}
                  </span>
                  <span className={`capability-badge ${active ? "ok" : ""}`}>
                    {active ? t("cap.act.gateway.enabled") : t("cap.act.gateway.disabled")}
                  </span>
                  <span className="capability-act__item-meta">{channel.desc}</span>
                </div>
                <div className="capability-act__item-actions">
                  <button
                    type="button"
                    className="capability-add"
                    onClick={() => void test(channel)}
                    disabled={busy === channel.id || !channel.bound}
                    title={t("cap.action.test")}
                    aria-label={`${t("cap.action.test")} ${channel.label || channel.id}`}
                  >
                    <Icon name="play" size={14} />
                  </button>
                  {onOpenGateway && (
                    <button
                      type="button"
                      className="btn capability-act__mini"
                      onClick={onOpenGateway}
                    >
                      {t("cap.act.gateway.open")}
                    </button>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
      <div className="capability-act__actions">
        <button type="button" className="btn" onClick={() => void load()} disabled={loading || Boolean(busy)}>
          <Icon name="refresh" size={14} /> {t("cap.act.mcp.refresh")}
        </button>
      </div>
    </ActionCard>
  );
}

// ---------------------------------------------------------------------------
// 技能市场（本地技能 + 远程检索 + 安装/卸载/运行）
// ---------------------------------------------------------------------------

export function SkillMarketCard({ notify, onMutated, onUseSkill }: ActionProps & { onUseSkill: (name: string) => void }) {
  const [skillTab, setSkillTab] = useState<"local" | "market">("local");
  const [skills, setSkills] = useState<SkillMarketItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [remote, setRemote] = useState<RemoteSkill[]>([]);
  const [searching, setSearching] = useState(false);
  const [note, setNote] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const catalog = await api.getSkillCatalog();
      setSkills(catalog.skills || []);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const search = useCallback(async (value: string) => {
    const q = value.trim();
    if (!q) {
      setRemote([]);
      setNote("");
      return;
    }
    setSearching(true);
    setError(null);
    try {
      const res = await api.searchSkills(q, 20);
      setRemote(res.remote || []);
      setNote(res.note || "");
    } catch (err) {
      setError(errorMessage(err));
      setRemote([]);
    } finally {
      setSearching(false);
    }
  }, []);

  useEffect(() => {
    if (skillTab !== "market") return;
    const timer = window.setTimeout(() => void search(query), 300);
    return () => window.clearTimeout(timer);
  }, [skillTab, query, search]);

  const local = useMemo(
    () => skills.filter((item) => item.installed || item.source !== "installed"),
    [skills]
  );

  const run = useCallback(async (skill: string) => {
    if (busy) return;
    setBusy(skill);
    setError(null);
    try {
      await api.runSkill(skill);
      onUseSkill(skill);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }, [busy, onUseSkill]);

  const install = useCallback(async (slug: string) => {
    if (busy) return;
    setBusy(slug);
    setError(null);
    try {
      const res = await api.installSkill(slug);
      if (!res.success) throw new Error(res.message || t("cap.error.install"));
      notify({ ok: true, text: t("cap.toast.skillAdded") });
      await load();
      onMutated?.();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }, [busy, load, notify, onMutated]);

  const uninstall = useCallback(async (skill: string) => {
    if (busy) return;
    setBusy(skill);
    setError(null);
    try {
      await api.uninstallSkill(skill);
      notify({ ok: true, text: t("cap.toast.skillRemoved") });
      await load();
      onMutated?.();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(null);
    }
  }, [busy, load, notify, onMutated]);

  return (
    <ActionCard
      icon="sparkles"
      kind="skill"
      action="skills"
      title={t("cap.act.skills.title")}
      desc={t("cap.act.skills.desc")}
      summary={
        local.length > 0 ? (
          <span className="capability-summary">{tf("cap.act.skills.summary", { count: local.length })}</span>
        ) : null
      }
    >
      <div className="capability-act__tabs">
        <button type="button" className={skillTab === "local" ? "active" : ""} onClick={() => setSkillTab("local")}>
          {t("cap.localTab.local")} <span>{local.length}</span>
        </button>
        <button type="button" className={skillTab === "market" ? "active" : ""} onClick={() => setSkillTab("market")}>
          {t("cap.localTab.market")}
        </button>
        {skillTab === "market" && (
          <label className="capability-act__search">
            <Icon name="search" size={14} />
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder={t("cap.act.skills.search")}
              aria-label={t("cap.act.skills.search")}
            />
          </label>
        )}
      </div>
      {error && (
        <p className="capability-act__error" role="alert">
          <Icon name="alert" size={14} /> {error}
        </p>
      )}
      {skillTab === "local" && (
        <>
          {loading && !skills.length && <p className="capability-act__hint">{t("cap.loading")}</p>}
          {!loading && !local.length && <p className="capability-act__hint">{t("cap.empty.local.desc")}</p>}
          {local.length > 0 && (
            <ul className="capability-act__list">
              {local.map((item) => {
                const display = skillDisplay(item.name, item.source, item.description);
                return (
                  <li className="capability-act__item" key={item.name}>
                    <div className="capability-act__item-main">
                      <strong>{display.title}</strong>
                      <span className="capability-badge">{sourceKey(item.source) ? t(sourceKey(item.source)!) : item.source}</span>
                      <span className="capability-act__item-meta">{display.desc}</span>
                    </div>
                    <div className="capability-act__item-actions">
                      <button
                        type="button"
                        className="capability-add"
                        onClick={() => void run(item.name)}
                        disabled={busy === item.name}
                        title={t("cap.action.run")}
                        aria-label={`${t("cap.action.run")} ${display.title}`}
                      >
                        <Icon name="play" size={14} />
                      </button>
                      {item.source === "installed" && (
                        <button
                          type="button"
                          className="capability-more"
                          onClick={() => void uninstall(item.name)}
                          disabled={busy === item.name}
                          title={t("cap.action.remove")}
                          aria-label={`${t("cap.action.remove")} ${display.title}`}
                        >
                          <Icon name="trash" size={13} />
                        </button>
                      )}
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </>
      )}
      {skillTab === "market" && (
        <>
          {searching && <p className="capability-act__hint">{t("cap.act.skills.searching")}</p>}
          {!searching && note && <p className="capability-act__hint">{note}</p>}
          {!searching && remote.length > 0 && (
            <ul className="capability-act__list">
              {remote.map((item) => (
                <li className="capability-act__item" key={item.slug || item.name}>
                  <div className="capability-act__item-main">
                    <strong>{item.name}</strong>
                    <span className="capability-badge">{item.category || t("cap.market.communityBadge")}</span>
                    <span className="capability-act__item-meta">{item.description || t("cap.market.communityDesc")}</span>
                  </div>
                  <div className="capability-act__item-actions">
                    {item.installed ? (
                      <span className="capability-badge ok">{t("cap.act.skills.installed")}</span>
                    ) : (
                      <button
                        type="button"
                        className="capability-add"
                        onClick={() => void install(item.slug)}
                        disabled={busy === item.slug}
                        title={t("cap.act.skills.install")}
                        aria-label={`${t("cap.act.skills.install")} ${item.name}`}
                      >
                        <Icon name="plus" size={15} />
                      </button>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
          {!searching && !remote.length && query.trim() && (
            <p className="capability-act__hint">{t("cap.act.skills.empty")}</p>
          )}
        </>
      )}
    </ActionCard>
  );
}
