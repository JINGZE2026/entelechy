import { useEffect, useRef, useState } from "react";
import * as api from "../api";
import { Icon } from "../lib/icons";
import { useFocusTrap } from "../lib/focus";
import { LOCALE_OPTIONS, localeTag, setLocale, t, tf, useLocale } from "../i18n/strings";
import type { StringKey } from "../i18n/strings";
import type { ConfigResp } from "../types";

interface Props {
  onClose: () => void;
  config: ConfigResp | null;
  models: api.ModelProviderInfo[];
  theme: "dark" | "light";
  onSetTheme: (t: "dark" | "light") => void;
  onSelectModel: (p: string, m: string) => void;
  onSaveConfig: () => void;
  onRefreshConfig: () => void;
  apiBase: string;
  currentVersion: string;
  latestVersion: string | null;
  checkingUpdate?: boolean;
  onCheckUpdate: () => void;
  updateInfo?: { version: string; current_version: string; body?: string | null; date?: string | null } | null;
  installingUpdate?: boolean;
  onInstallUpdate?: () => void;
}

const SHORTCUTS: { keys: string; descKey: StringKey }[] = [
  { keys: "⌘K / Ctrl K", descKey: "settings.shortcuts.openPalette" },
  { keys: "⌘N / Ctrl N", descKey: "settings.shortcuts.newSession" },
  { keys: "⌘↵ / Ctrl ↵", descKey: "settings.shortcuts.send" },
  { keys: "⇧↵ / Shift ↵", descKey: "settings.shortcuts.newline" },
  { keys: "Esc", descKey: "settings.shortcuts.close" },
];

export default function SettingsPanel(p: Props) {
  const panelRef = useRef<HTMLDivElement>(null);
  useFocusTrap(panelRef);
  const locale = useLocale();
  const curProvider = p.config?.llm.provider || "";
  const curModel = p.config?.llm.model || "";
  const hasUpdate = p.latestVersion && p.latestVersion !== p.currentVersion;

  const [group, setGroup] = useState<"core" | "service">("core");
  const [llm, setLlm] = useState<api.LLMConfigDetail | null>(null);
  const [apiKey, setApiKey] = useState("");
  const [savingKey, setSavingKey] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; msg: string } | null>(null);
  const [proxy, setProxy] = useState<api.ProxyStatus | null>(null);
  const [proxyBusy, setProxyBusy] = useState(false);
  const [proxyMsg, setProxyMsg] = useState<{ ok: boolean; msg: string } | null>(null);
  const [daemon, setDaemon] = useState<api.DaemonStatus | null>(null);
  const [daemonBusy, setDaemonBusy] = useState(false);
  const [daemonMsg, setDaemonMsg] = useState<{ ok: boolean; msg: string } | null>(null);
  const [telemetry, setTelemetry] = useState<api.TelemetrySettings | null>(null);
  const [telemetryEvents, setTelemetryEvents] = useState<api.TelemetryEvent[]>([]);
  const [telemetryBusy, setTelemetryBusy] = useState(false);
  const [telemetryMsg, setTelemetryMsg] = useState<{ ok: boolean; msg: string } | null>(null);

  const refreshTelemetry = async (withEvents = false) => {
    try {
      if (withEvents) {
        const res = await api.listTelemetryEvents(20);
        setTelemetry(res.settings);
        setTelemetryEvents(res.events);
      } else {
        setTelemetry(await api.getTelemetrySettings());
      }
    } catch {
      /* 后端未就绪时保持静默 */
    }
  };

  const toggleTelemetry = async () => {
    if (!telemetry) return;
    setTelemetryBusy(true);
    setTelemetryMsg(null);
    try {
      const next = await api.setTelemetryEnabled(!telemetry.enabled);
      setTelemetry(next);
      if (!next.enabled) setTelemetryEvents([]);
      else await refreshTelemetry(true);
      setTelemetryMsg({
        ok: true,
        msg: next.enabled ? t("settings.telemetry.enabledMsg") : t("settings.telemetry.disabledMsg"),
      });
    } catch (e: any) {
      setTelemetryMsg({ ok: false, msg: e?.message || t("settings.telemetry.failed") });
    } finally {
      setTelemetryBusy(false);
    }
  };

  const clearTelemetry = async () => {
    setTelemetryBusy(true);
    setTelemetryMsg(null);
    try {
      const res = await api.clearTelemetryEvents();
      setTelemetryEvents([]);
      setTelemetry((prev) => (prev ? { ...prev, event_count: 0 } : prev));
      setTelemetryMsg({ ok: true, msg: tf("settings.telemetry.clearedMsg", { count: String(res.removed) }) });
    } catch (e: any) {
      setTelemetryMsg({ ok: false, msg: e?.message || t("settings.telemetry.failed") });
    } finally {
      setTelemetryBusy(false);
    }
  };

  const refreshDaemon = async () => {
    try {
      setDaemon(await api.getDaemonStatus());
    } catch {
      /* 后端未就绪时静默 */
    }
  };

  const turnOnDaemon = async () => {
    setDaemonBusy(true);
    setDaemonMsg(null);
    try {
      const res = await api.enableDaemon();
      setDaemon(await api.getDaemonStatus());
      setDaemonMsg({
        ok: true,
        msg: res.note || t("settings.daemon.enabledMsg"),
      });
    } catch (e: any) {
      setDaemonMsg({ ok: false, msg: e?.message || t("settings.daemon.enableFailed") });
    } finally {
      setDaemonBusy(false);
    }
  };

  const turnOffDaemon = async () => {
    setDaemonBusy(true);
    setDaemonMsg(null);
    try {
      await api.disableDaemon();
      setDaemon(await api.getDaemonStatus());
      setDaemonMsg({
        ok: true,
        msg: t("settings.daemon.disabledMsg"),
      });
    } catch (e: any) {
      setDaemonMsg({ ok: false, msg: e?.message || t("settings.daemon.disableFailed") });
    } finally {
      setDaemonBusy(false);
    }
  };

  const refreshProxy = async () => {
    try {
      setProxy(await api.getProxyQuota());
    } catch {
      /* 后端未就绪时保持静默，模型卡片仍可用 */
    }
  };

  useEffect(() => {
    api.getLLMConfig().then(setLlm).catch(() => {});
    refreshProxy();
    refreshDaemon();
    refreshTelemetry(true);
  }, [p.config]);

  // Esc closes the settings sheet (consistent with the command palette).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") p.onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const providerModels = p.models.find((x) => x.provider === curProvider)?.models || [];

  const saveKey = async () => {
    if (!apiKey.trim()) return;
    setSavingKey(true);
    setTestResult(null);
    try {
      const res = await api.setLLMConfig({ api_key: apiKey.trim() });
      setLlm(res);
      setApiKey("");
      setTestResult({
        ok: true,
        msg: tf("settings.model.apiKeySaved", { backend: res.keychain_backend || t("settings.model.keychainDefault") }),
      });
      p.onSaveConfig();
    } catch (e: any) {
      setTestResult({ ok: false, msg: tf("settings.model.saveFailed", { error: String(e?.message || e) }) });
    } finally {
      setSavingKey(false);
    }
  };

  const forgetKey = async () => {
    try {
      await api.deleteLLMKey(curProvider);
      const res = await api.getLLMConfig();
      setLlm(res);
      setTestResult({ ok: true, msg: t("settings.model.keyCleared") });
    } catch (e: any) {
      setTestResult({ ok: false, msg: tf("settings.model.clearFailed", { error: String(e?.message || e) }) });
    }
  };

  const testConnection = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const res = await api.testLLMConfig();
      setTestResult({
        ok: res.ok,
        msg: res.ok
          ? tf("settings.model.testOk", {
              latency: res.latency_ms ?? 0,
              provider: res.provider || curProvider || "—",
              model: res.model || curModel || "—",
            })
          : tf("settings.model.testFailed", { error: res.error || t("settings.model.unknownError") }),
      });
    } catch (e: any) {
      setTestResult({ ok: false, msg: tf("settings.model.testError", { error: String(e?.message || e) }) });
    } finally {
      setTesting(false);
    }
  };

  const providerLabel = p.models.find((x) => x.provider === curProvider)?.label || curProvider;

  const proxyActive = curProvider === "entelechy" || !!proxy?.active;

  const enableProxy = async () => {
    setProxyBusy(true);
    setProxyMsg(null);
    try {
      const res = await api.activateProxy();
      setProxy({ active: true, quota: res.quota ?? null });
      setLlm(await api.getLLMConfig());
      p.onRefreshConfig();
      setProxyMsg({ ok: true, msg: t("settings.managed.enabledMsg") });
    } catch (e: any) {
      setProxyMsg({
        ok: false,
        msg: e?.message || t("settings.managed.unavailable"),
      });
    } finally {
      setProxyBusy(false);
    }
  };

  const disableProxy = async () => {
    setProxyBusy(true);
    setProxyMsg(null);
    try {
      await api.deactivateProxy();
      setProxy({ active: false, quota: null });
      setLlm(await api.getLLMConfig());
      p.onRefreshConfig();
      setProxyMsg({ ok: true, msg: t("settings.managed.disabledMsg") });
    } catch (e: any) {
      setProxyMsg({ ok: false, msg: tf("settings.managed.disableFailed", { error: String(e?.message || e) }) });
    } finally {
      setProxyBusy(false);
    }
  };

  const quota = proxy?.quota;
  const fmt = (n: number) => n.toLocaleString(localeTag());
  const expiry = quota
    ? new Date(quota.expires_at * 1000).toLocaleDateString(localeTag())
    : "";

  return (
    <div className="settings-overlay" onClick={p.onClose}>
      <div
        className="settings-panel"
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-title"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="settings-head">
          <div>
            <div className="settings-title" id="settings-title">
              <Icon name="settings" size={16} /> {t("settings.title")}
            </div>
            <div className="settings-subtitle">{t("settings.subtitle")}</div>
          </div>
          <button type="button" className="btn-ghost" onClick={p.onClose} aria-label={t("settings.close")}>
            <Icon name="x" size={18} />
          </button>
        </div>

        <div className="settings-tabs" role="tablist" aria-label={t("settings.tabs.aria")}>
          <button type="button" role="tab" aria-selected={group === "core"} className={group === "core" ? "active" : ""} onClick={() => setGroup("core")}>
            {t("settings.tab.core")}
          </button>
          <button type="button" role="tab" aria-selected={group === "service"} className={group === "service" ? "active" : ""} onClick={() => setGroup("service")}>
            {t("settings.tab.service")}
          </button>
        </div>

        <div className="settings-scroll">
          <section className="settings-card" hidden={group === "core"}>
            <div className="settings-card-head">
              <h3>{t("settings.section.managed")}</h3>
              {proxyActive && <span className="tag">{t("settings.managed.enabledTag")}</span>}
            </div>
            <p className="hint">
              {t("settings.managed.hint")}
            </p>

            {proxyActive && quota && (
              <>
                <div className="kv-row">
                  <span>{t("settings.managed.tokenRemaining")}</span>
                  <code className="muted">
                    {fmt(quota.token_remaining)} / {fmt(quota.token_limit)}
                  </code>
                </div>
                <div className="kv-row">
                  <span>{t("settings.managed.requestsRemaining")}</span>
                  <code className="muted">
                    {quota.request_remaining} / {quota.request_limit}
                  </code>
                </div>
                <div className="kv-row">
                  <span>{t("settings.managed.expiresAt")}</span>
                  <code className="muted">{expiry}</code>
                </div>
              </>
            )}

            {proxy?.error && <p className="hint update">{proxy.error}</p>}

            <div className="settings-actions">
              {proxyActive ? (
                <>
                  <button type="button" className="btn" onClick={refreshProxy} disabled={proxyBusy}>
                    {t("settings.managed.refreshQuota")}
                  </button>
                  <button type="button" className="btn danger" onClick={disableProxy} disabled={proxyBusy}>
                    {proxyBusy ? t("settings.managed.processing") : t("settings.managed.disable")}
                  </button>
                </>
              ) : (
                <button type="button" className="btn primary" onClick={enableProxy} disabled={proxyBusy}>
                  {proxyBusy ? t("settings.managed.enabling") : t("settings.managed.enable")}
                </button>
              )}
            </div>

            {proxyMsg && (
              <div className={`test-result ${proxyMsg.ok ? "ok" : "err"}`}>
                <Icon name={proxyMsg.ok ? "check" : "alert"} size={14} />
                {proxyMsg.msg}
              </div>
            )}
          </section>

          <section className="settings-card" hidden={group === "core"}>
            <div className="settings-card-head">
              <h3>{t("settings.section.daemon")}</h3>
              {daemon?.active && <span className="tag">{t("settings.daemon.activeTag")}</span>}
              {daemon?.installed && !daemon?.active && <span className="tag">{t("settings.daemon.installedTag")}</span>}
            </div>
            <p className="hint">
              {t("settings.daemon.hint")}
            </p>

            {daemon?.supported === false ? (
              <p className="hint update">{t("settings.daemon.unsupported")}</p>
            ) : (
              <>
                <div className="kv-row">
                  <span>{t("settings.daemon.status")}</span>
                  <code className="muted">
                    {daemon?.active
                      ? t("settings.daemon.statusActive")
                      : daemon?.installed
                        ? t("settings.daemon.statusInstalled")
                        : t("settings.daemon.statusOff")}
                  </code>
                </div>
                <div className="kv-row">
                  <span>{t("settings.daemon.backend")}</span>
                  <code className="muted">
                    {daemon?.running ? t("settings.daemon.backendOnline") : t("settings.daemon.backendOffline")}
                    {daemon?.version ? ` · ${daemon.version}` : ""}
                  </code>
                </div>
                <div className="settings-actions">
                  {daemon?.installed ? (
                    <button type="button" className="btn danger" onClick={turnOffDaemon} disabled={daemonBusy}>
                      {daemonBusy ? t("settings.managed.processing") : t("settings.daemon.disable")}
                    </button>
                  ) : (
                    <button type="button" className="btn primary" onClick={turnOnDaemon} disabled={daemonBusy}>
                      {daemonBusy ? t("settings.managed.processing") : t("settings.daemon.enable")}
                    </button>
                  )}
                  <button type="button" className="btn" onClick={refreshDaemon} disabled={daemonBusy}>
                    {t("settings.daemon.refresh")}
                  </button>
                </div>
              </>
            )}

            {daemonMsg && (
              <div className={`test-result ${daemonMsg.ok ? "ok" : "err"}`}>
                <Icon name={daemonMsg.ok ? "check" : "alert"} size={14} />
                {daemonMsg.msg}
              </div>
            )}
          </section>

          <section className="settings-card" hidden={group === "service"}>
            <h3>{t("settings.section.model")}</h3>

            <div className="field">
              <label>Provider</label>
              <select
                aria-label="Provider"
                value={curProvider}
                onChange={(e) => {
                  const prov = e.target.value;
                  // 选中托管即视为"一键启用"，避免用户选完才发现没有令牌。
                  if (prov === "entelechy" && !proxyActive) {
                    enableProxy();
                    return;
                  }
                  const first = p.models.find((x) => x.provider === prov)?.models[0];
                  if (first) p.onSelectModel(prov, first);
                }}
              >
                {p.models.length === 0 && <option value={curProvider}>{curProvider || t("model.status.unconfigured")}</option>}
                {p.models.map((m) => (
                  <option key={m.provider} value={m.provider}>
                    {m.label} ({m.provider}){m.has_key === false ? ` · ${t("model.status.unconfigured")}` : ""}
                  </option>
                ))}
              </select>
            </div>

            <div className="field">
              <label>{t("settings.model.label")}</label>
              <select aria-label={t("settings.model.label")} value={curModel} onChange={(e) => p.onSelectModel(curProvider, e.target.value)}>
                {providerModels.length === 0 && <option value={curModel}>{curModel || t("model.status.unconfigured")}</option>}
                {providerModels.map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>
            </div>

            <div className="kv-row">
              <span>Base URL</span>
              <code className="muted">{p.config?.llm.base_url || "—"}</code>
            </div>
            <div className="kv-row">
              <span>Temperature</span>
              <code className="muted">{p.config?.llm.temperature}</code>
            </div>
            <div className="kv-row">
              <span>Max Tokens</span>
              <code className="muted">{p.config?.llm.max_tokens}</code>
            </div>

            <div className="field" style={{ marginTop: 14 }}>
              <label>
                API Key
                <span className="tag">
                  {llm?.has_api_key
                    ? tf("settings.model.configuredTag", { source: llm.key_source || "unknown" })
                    : t("settings.model.unconfiguredTag")}
                </span>
              </label>
              {llm?.masked_key && (
                <div className="masked-key">
                  <Icon name="eye" size={13} />
                  {llm.masked_key}
                </div>
              )}
              <div className="key-row">
                <input
                  type="password"
                  value={apiKey}
                  onChange={(e) => setApiKey(e.target.value)}
                  placeholder={tf("settings.model.keyPlaceholder", { provider: providerLabel })}
                />
                <button type="button"
                  className="btn primary"
                  onClick={saveKey}
                  disabled={!apiKey.trim() || savingKey}
                >
                  {savingKey ? t("settings.model.saving") : t("settings.model.save")}
                </button>
              </div>
              <p className="hint">{t("settings.model.keyHint")}</p>
            </div>

            <div className="settings-actions">
              <button type="button" className="btn" onClick={testConnection} disabled={testing}>
                {testing ? t("settings.model.testing") : t("settings.model.test")}
              </button>
              {llm?.has_api_key && (
                <button type="button" className="btn danger" onClick={forgetKey}>
                  {t("settings.model.clearKey")}
                </button>
              )}
            </div>

            {testResult && (
              <div className={`test-result ${testResult.ok ? "ok" : "err"}`}>
                <Icon name={testResult.ok ? "check" : "alert"} size={14} />
                {testResult.msg}
              </div>
            )}
          </section>

          <section className="settings-card" hidden={group === "service"}>
            <h3>{t("settings.section.appearance")}</h3>
            <div className="kv-row">
              <span>{t("settings.appearance.theme")}</span>
              <div className="seg">
                <button type="button" className={p.theme === "dark" ? "on" : ""} onClick={() => p.onSetTheme("dark")}>
                  {t("settings.theme.dark")}
                </button>
                <button type="button" className={p.theme === "light" ? "on" : ""} onClick={() => p.onSetTheme("light")}>
                  {t("settings.theme.light")}
                </button>
              </div>
            </div>
            <div className="kv-row">
              <span>{t("settings.language.label")}</span>
              <div className="seg" role="group" aria-label={t("settings.language.aria")}>
                {LOCALE_OPTIONS.map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    className={locale === opt.id ? "on" : ""}
                    aria-pressed={locale === opt.id}
                    onClick={() => setLocale(opt.id)}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>
          </section>

          <section className="settings-card" hidden={group === "core"}>
            <h3>{t("settings.section.connection")}</h3>
            <div className="kv-row">
              <span>{t("settings.connection.backendUrl")}</span>
              <code className="muted">{p.apiBase}</code>
            </div>
          </section>

          <section className="settings-card" hidden={group === "core"}>
            <h3>{t("settings.section.shortcuts")}</h3>
            <div className="shortcut-list">
              {SHORTCUTS.map((s) => (
                <div className="shortcut" key={s.keys}>
                  <kbd>{s.keys}</kbd>
                  <span>{t(s.descKey)}</span>
                </div>
              ))}
            </div>
          </section>

          <section className="settings-card" hidden={group === "core"}>
            <div className="settings-card-head">
              <h3>{t("settings.section.telemetry")}</h3>
              {telemetry?.enabled && <span className="tag">{t("settings.telemetry.enabledTag")}</span>}
            </div>
            <p className="hint">{t("settings.telemetry.hint")}</p>
            <div className="kv-row">
              <span>{t("settings.telemetry.enabled")}</span>
              <button
                type="button"
                role="switch"
                aria-checked={!!telemetry?.enabled}
                aria-label={t("settings.telemetry.toggleAria")}
                className={`btn ${telemetry?.enabled ? "danger" : "primary"}`}
                onClick={() => void toggleTelemetry()}
                disabled={telemetryBusy || !telemetry}
              >
                {telemetry?.enabled ? t("settings.telemetry.on") : t("settings.telemetry.off")}
              </button>
            </div>
            {telemetry?.enabled && (
              <div className="kv-row">
                <span>{t("settings.telemetry.anonymousId")}</span>
                <code className="muted">{telemetry.anonymous_id}</code>
              </div>
            )}
            <div className="kv-row">
              <span>{t("settings.telemetry.buffered")}</span>
              <code className="muted">{telemetry?.event_count ?? 0} / {telemetry?.buffer_limit ?? 200}</code>
            </div>
            {telemetryEvents.length > 0 && (
              <div className="telemetry-events" aria-label={t("settings.telemetry.buffered")}>
                {telemetryEvents.slice(0, 5).map((event, index) => (
                  <div className="telemetry-events__row" key={`${event.ts}-${index}`}>
                    <span>{event.kind === "crash" ? t("settings.telemetry.kindCrash") : t("settings.telemetry.kindQuality")}</span>
                    <em>{event.kind === "crash" ? `${event.error_type || "Error"} · ${event.message || ""}` : `${event.metric || "metric"} = ${event.value ?? 0}${event.unit || ""}`}</em>
                  </div>
                ))}
              </div>
            )}
            <div className="settings-actions">
              <button type="button" className="btn" onClick={() => void refreshTelemetry(true)} disabled={telemetryBusy}>
                {t("settings.telemetry.refresh")}
              </button>
              <button type="button" className="btn" onClick={() => void clearTelemetry()} disabled={telemetryBusy || !telemetry?.event_count}>
                {t("settings.telemetry.clear")}
              </button>
            </div>
            {telemetryMsg && (
              <div className={`test-result ${telemetryMsg.ok ? "ok" : "err"}`}>
                <Icon name={telemetryMsg.ok ? "check" : "alert"} size={14} />
                {telemetryMsg.msg}
              </div>
            )}
          </section>

          <section className="settings-card" hidden={group === "service"}>
            <h3>{t("settings.section.about")}</h3>
            <div className="kv-row">
              <span>{t("settings.about.currentVersion")}</span>
              <code className="muted">v{p.currentVersion}</code>
            </div>
            <div className="kv-row">
              <span>{t("settings.about.latestVersion")}</span>
              <code className="muted">{p.latestVersion ? `v${p.latestVersion}` : t("settings.about.unknown")}</code>
            </div>
            <div className="settings-actions">
              <button type="button" className="btn" onClick={p.onCheckUpdate} disabled={p.checkingUpdate || p.installingUpdate}>
                {p.checkingUpdate ? t("settings.about.checking") : t("settings.about.check")}
              </button>
              {p.updateInfo && p.onInstallUpdate && (
                <button type="button" className="btn primary" onClick={p.onInstallUpdate} disabled={p.installingUpdate}>
                  {p.installingUpdate ? t("settings.about.installing") : t("settings.about.install")}
                </button>
              )}
            </div>
            {hasUpdate && (
              <p className="hint update">
                {p.updateInfo
                  ? tf("settings.about.updateReady", { version: p.latestVersion || "" })
                  : tf("settings.about.updateAvailable", { version: p.latestVersion || "" })}
              </p>
            )}
            {p.updateInfo?.body && <p className="hint settings-update-notes">{p.updateInfo.body}</p>}
          </section>
        </div>
      </div>
    </div>
  );
}
