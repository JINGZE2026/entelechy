import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import { t, tf, useLocale, type StringKey } from "../i18n/strings";
import { useEscape, useFocusTrap } from "../lib/focus";
import * as api from "../api";
import type { CapabilitiesInventory, CapabilityGroup, CapabilityItem } from "../api";
import CapabilityConfigTab from "./CapabilityConfigTab";
import CapabilityMarketTab from "./CapabilityMarketTab";
import {
  BUILTIN_SKILL_KEYS,
  CapabilityIcon,
  errorMessage,
  itemVisual,
  skillDisplay,
  tk,
  type ToastPayload,
} from "./capabilityShared";

interface Props {
  onClose: () => void;
  onUseSkill: (name: string) => void;
  onOpenGateway?: () => void;
}

type HubTab = "installed" | "market";
type KindFilter = "all" | "profile" | "skill" | "connector" | "device";

/** Source labels for the capability list (kept aligned with the skill sources). */
const SOURCE_KEYS: Record<string, StringKey> = {
  builtin: "cap.source.builtin",
  user: "cap.source.user",
  project: "cap.source.project",
  installed: "cap.source.installed",
  mcp: "cap.source.mcp",
  gateway: "cap.source.gateway",
  local: "cap.source.local",
};

const KIND_KEYS: Record<string, StringKey> = {
  profile: "cap.inv.kind.profile",
  skill: "cap.inv.kind.skill",
  mcp: "cap.inv.kind.mcp",
  gateway: "cap.inv.kind.gateway",
  browser: "cap.inv.kind.browser",
  computer: "cap.inv.kind.computer",
};

const STATUS_KEYS: Record<string, StringKey> = {
  enabled: "cap.inv.status.enabled",
  disabled: "cap.inv.status.disabled",
  conditional: "cap.inv.status.conditional",
  failed: "cap.inv.status.failed",
};

const STATUS_CLASS: Record<string, string> = {
  enabled: "ok",
  conditional: "warn",
  failed: "err",
};

const CONDITION_KEYS: Record<string, StringKey> = {
  intent: "cap.inv.condition.intent",
  optIn: "cap.inv.condition.optIn",
  permissions: "cap.inv.condition.permissions",
  unsupported: "cap.inv.condition.unsupported",
  unbound: "cap.inv.condition.unbound",
  offline: "cap.inv.condition.offline",
  unreachable: "cap.inv.condition.unreachable",
  notInstalled: "cap.inv.condition.notInstalled",
};

const CONFIG_KEYS: Record<string, StringKey> = {
  enabled: "cap.inv.config.enabled",
  disabled: "cap.inv.config.disabled",
  conditional: "cap.inv.config.conditional",
};

const RUNTIME_KEYS: Record<string, StringKey> = {
  active: "cap.inv.runtime.active",
  unobserved: "cap.inv.runtime.unobserved",
  pending: "cap.inv.runtime.pending",
  failed: "cap.inv.runtime.failed",
};

const TABS: { id: HubTab; key: StringKey }[] = [
  { id: "installed", key: "cap.tab.installed" },
  { id: "market", key: "cap.tab.market" },
];

const KIND_FILTERS: { id: KindFilter; key: StringKey; icon: string }[] = [
  { id: "all", key: "cap.inv.filter.all", icon: "layers" },
  { id: "profile", key: "cap.inv.filter.tools", icon: "sliders" },
  { id: "skill", key: "cap.inv.filter.skills", icon: "sparkles" },
  { id: "connector", key: "cap.inv.filter.connectors", icon: "connector" },
  { id: "device", key: "cap.inv.filter.devices", icon: "desktop" },
];

function sourceLabel(source: string): string {
  return SOURCE_KEYS[source] ? t(SOURCE_KEYS[source]) : source;
}

function itemTitle(item: CapabilityItem): string {
  if (item.kind === "profile") return tk(`cap.inv.profile.${item.short}.name`) || item.short;
  if (item.kind === "skill") return skillDisplay(item.short, item.source, item.description).title;
  if (item.kind === "browser") return t("cap.inv.browser.name");
  if (item.kind === "computer") return t("cap.inv.computer.name");
  if (item.kind === "gateway") return String(item.meta?.label || item.short);
  return item.short;
}

function itemDesc(item: CapabilityItem): string {
  if (item.kind === "profile") return tk(`cap.inv.profile.${item.short}.desc`);
  if (item.kind === "skill") return skillDisplay(item.short, item.source, item.description).desc;
  if (item.kind === "browser") return t("cap.inv.browser.desc");
  if (item.kind === "computer") return t("cap.inv.computer.desc");
  return item.description || tk(`cap.inv.profile.${item.short}.desc`);
}

function kindBucket(item: CapabilityItem): KindFilter {
  if (item.kind === "profile") return "profile";
  if (item.kind === "skill") return "skill";
  if (item.kind === "mcp" || item.kind === "gateway") return "connector";
  return "device";
}

function itemFacts(item: CapabilityItem): { label: string; value: string }[] {
  const facts: { label: string; value: string }[] = [
    { label: t("cap.inv.detail.module"), value: item.name },
    { label: t("cap.detail.source"), value: sourceLabel(item.source) },
    { label: t("cap.detail.status"), value: t(STATUS_KEYS[item.status] || "cap.inv.status.disabled") },
  ];
  const conditionKey = item.condition_kind ? CONDITION_KEYS[item.condition_kind] : undefined;
  facts.push({
    label: t("cap.inv.detail.condition"),
    value: conditionKey ? t(conditionKey) : t("cap.inv.detail.none"),
  });
  facts.push({
    label: t("cap.inv.detail.configState"),
    value: t(CONFIG_KEYS[item.config_state] || "cap.inv.config.disabled"),
  });
  if (item.runtime) {
    const runtimeKey = RUNTIME_KEYS[item.runtime];
    facts.push({
      label: t("cap.inv.detail.runtime"),
      value: runtimeKey ? t(runtimeKey) : item.runtime,
    });
  }
  const meta = item.meta || {};
  const permissionValue = (granted: unknown) =>
    granted ? t("cap.act.computer.granted") : t("cap.act.computer.missing");

  if (item.kind === "skill") {
    if (meta.version) facts.push({ label: t("cap.detail.version"), value: String(meta.version) });
    facts.push({
      label: t("cap.detail.permissions"),
      value: meta.has_scripts ? t("cap.inv.skill.scriptsYes") : t("cap.inv.skill.scriptsNo"),
    });
    if (meta.path) facts.push({ label: t("cap.inv.skill.path"), value: String(meta.path) });
  }
  if (item.kind === "mcp") {
    if (meta.url) facts.push({ label: t("cap.inv.mcp.url"), value: String(meta.url) });
    if (meta.transport) facts.push({ label: t("cap.inv.mcp.transport"), value: String(meta.transport) });
    facts.push({ label: t("cap.inv.mcp.tools"), value: String(item.counts?.tools ?? 0) });
  }
  if (item.kind === "gateway") {
    if (meta.group) facts.push({ label: t("cap.inv.gateway.group"), value: String(meta.group) });
    facts.push({
      label: t("cap.inv.gateway.bound"),
      value: meta.bound ? t("cap.act.gateway.bound") : t("cap.act.gateway.unbound"),
    });
    facts.push({
      label: t("cap.inv.gateway.tested"),
      value: meta.tested_ok ? t("cap.inv.gateway.ok") : t("cap.inv.gateway.untested"),
    });
  }
  if (item.kind === "browser") {
    facts.push({
      label: t("cap.inv.browser.relay"),
      value: meta.relay_connected ? t("cap.inv.browser.connected") : t("cap.inv.browser.disconnected"),
    });
    facts.push({
      label: t("cap.inv.browser.engine"),
      value: meta.available && meta.browser_installed ? t("cap.inv.browser.ready") : t("cap.inv.browser.notReady"),
    });
    facts.push({ label: t("cap.inv.browser.pending"), value: String(meta.relay_pending ?? 0) });
  }
  if (item.kind === "computer") {
    facts.push({ label: t("cap.inv.computer.screen"), value: permissionValue(meta.screen_recording) });
    facts.push({ label: t("cap.inv.computer.ax"), value: permissionValue(meta.accessibility) });
    if (meta.platform) facts.push({ label: t("cap.inv.computer.platform"), value: String(meta.platform) });
  }
  return facts;
}

function ItemDetails({ item }: { item: CapabilityItem }) {
  const meta = item.meta || {};
  const facts = itemFacts(item);
  const tools = (item.tools || []).map((tool) => ({
    key: tool.prefixed || tool.name,
    title: tool.description || tool.name,
  }));
  const triggers: string[] = Array.isArray(meta.triggers) ? (meta.triggers as string[]) : [];
  return (
    <div className="capability-inv__details">
      <dl className="capability-inv__facts">
        {facts.map((fact) => (
          <div className="capability-inv__fact" key={`${fact.label}:${fact.value}`}>
            <dt>{fact.label}</dt>
            <dd>{fact.value}</dd>
          </div>
        ))}
      </dl>
      {tools.length > 0 && (item.kind === "profile" || item.kind === "mcp") && (
        <div className="capability-inv__block">
          <span className="capability-inv__block-label">
            {t("cap.inv.detail.tools")} · {tf("cap.inv.detail.toolCount", { count: tools.length })}
          </span>
          <div className="capability-inv__chips">
            {tools.slice(0, 32).map((tool) => (
              <span className="capability-inv__chip" key={tool.key} title={tool.title}>{tool.key}</span>
            ))}
            {tools.length > 32 && <span className="capability-inv__chip">+{tools.length - 32}</span>}
          </div>
        </div>
      )}
      {item.kind === "skill" && triggers.length > 0 && (
        <div className="capability-inv__block">
          <span className="capability-inv__block-label">{t("cap.detail.examples")}</span>
          <div className="capability-inv__chips">
            {triggers.slice(0, 12).map((trigger) => (
              <span className="capability-inv__chip" key={trigger}>{trigger}</span>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function matchesQuery(item: CapabilityItem, query: string): boolean {
  if (!query) return true;
  const haystack = [
    itemTitle(item),
    itemDesc(item),
    item.name,
    item.short,
    item.description,
    item.kind,
    t(KIND_KEYS[item.kind] || "cap.inv.kind.profile"),
    sourceLabel(item.source),
    String(item.meta?.label || ""),
    String(item.meta?.url || ""),
  ]
    .join(" ")
    .toLowerCase();
  return haystack.includes(query);
}

/** Capability center: Harness-style two-tab plugin surface (installed + market). */
export default function CapabilityCenter({ onClose, onUseSkill, onOpenGateway }: Props) {
  const locale = useLocale();
  const shellRef = useRef<HTMLDivElement>(null);
  const [tab, setTab] = useState<HubTab>("installed");
  const [toast, setToast] = useState<ToastPayload | null>(null);
  const [configKey, setConfigKey] = useState(0);
  const [marketKey, setMarketKey] = useState(0);
  const [marketFocus, setMarketFocus] = useState(0);

  const notify = useCallback((payload: ToastPayload) => setToast(payload), []);
  useFocusTrap(shellRef, true);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 3400);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const [inv, setInv] = useState<CapabilitiesInventory | null>(null);
  const [invLoading, setInvLoading] = useState(false);
  const [invError, setInvError] = useState<string | null>(null);
  const [invQuery, setInvQuery] = useState("");
  const [kindFilter, setKindFilter] = useState<KindFilter>("all");
  const [invExpanded, setInvExpanded] = useState<Record<string, boolean>>({});
  const [invStale, setInvStale] = useState(true);

  const loadInventory = useCallback(async () => {
    setInvLoading(true);
    setInvError(null);
    try {
      const next = await api.getCapabilitiesInventory();
      setInv(next);
      setInvStale(false);
    } catch (err) {
      setInvError(errorMessage(err));
    } finally {
      setInvLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadInventory();
  }, [loadInventory]);

  const switchTab = useCallback((next: HubTab) => {
    setTab(next);
    if (next === "installed" && invStale && !invLoading) void loadInventory();
  }, [invStale, invLoading, loadInventory]);

  const clearQuery = useCallback(() => setInvQuery(""), []);
  useEscape(tab === "installed" && invQuery.length > 0, clearQuery);

  const refreshActive = useCallback(() => {
    if (tab === "installed") {
      setConfigKey((key) => key + 1);
      void loadInventory();
    } else {
      setMarketKey((key) => key + 1);
    }
  }, [tab, loadInventory]);

  const openMarket = useCallback(() => {
    if (tab !== "market") switchTab("market");
    setMarketFocus((value) => value + 1);
  }, [tab, switchTab]);

  const toggleItem = useCallback((id: string) => {
    setInvExpanded((prev) => ({ ...prev, [id]: !prev[id] }));
  }, []);

  const markStale = useCallback(() => setInvStale(true), []);

  const filteredGroups: CapabilityGroup[] = useMemo(() => {
    void locale;
    if (!inv) return [];
    const query = invQuery.trim().toLowerCase();
    return inv.groups
      .map((group) => ({
        ...group,
        items: group.items.filter(
          (item) => (kindFilter === "all" || kindBucket(item) === kindFilter) && matchesQuery(item, query)
        ),
      }))
      .filter((group) => group.items.length > 0 || (group.errors.length > 0 && kindFilter === "all" && !query));
  }, [inv, invQuery, kindFilter, locale]);

  const hasMatches = filteredGroups.some((group) => group.items.length > 0);

  const kindCounts = useMemo(() => {
    const counts = { all: 0, profile: 0, skill: 0, connector: 0, device: 0 };
    if (!inv) return counts;
    for (const group of inv.groups) {
      for (const item of group.items) {
        counts.all += 1;
        counts[kindBucket(item) as Exclude<KindFilter, "all">] += 1;
      }
    }
    return counts;
  }, [inv]);

  return (
    <div className="capability-hub" onClick={onClose}>
      <div
        className="capability-hub__shell"
        ref={shellRef}
        role="dialog"
        aria-modal="true"
        aria-label={t("cap.title")}
        onClick={(event) => event.stopPropagation()}
      >
        <header className="capability-hub__head">
          <div className="capability-hub__col">
            <div className="capability-hub__head-row">
              <div className="capability-hub__title">
                <span>{t("cap.title")}</span>
                <strong>
                  {t("cap.subtitleLine")}
                  <span className="capability-hub__hint" title={t("cap.subtitle")}>
                    <Icon name="info" size={13} />
                  </span>
                </strong>
              </div>
              <div className="capability-hub__head-actions">
                <button
                  type="button"
                  className="hub-head-btn hub-head-btn--refresh"
                  onClick={refreshActive}
                  disabled={tab === "installed" && invLoading}
                  title={tab === "installed" ? t("cap.inv.refresh") : t("cap.refresh")}
                  aria-label={tab === "installed" ? t("cap.inv.refresh") : t("cap.refresh")}
                >
                  <Icon name="refresh" size={14} className={tab === "installed" && invLoading ? "spin" : ""} />
                  {t("cap.head.refresh")}
                </button>
                <button
                  type="button"
                  className="hub-head-btn hub-head-btn--primary"
                  onClick={openMarket}
                >
                  <Icon name="plus" size={14} />
                  {t("cap.head.install")}
                </button>
                <button
                  type="button"
                  className="hub-head-btn hub-head-btn--close"
                  onClick={onClose}
                  title={t("cap.close")}
                  aria-label={t("cap.close")}
                >
                  <Icon name="x" size={16} />
                </button>
              </div>
            </div>

            <nav className="capability-hub__tabs" role="tablist" aria-label={t("cap.tabsAria")}>
              {TABS.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  role="tab"
                  aria-selected={tab === item.id}
                  className={tab === item.id ? "active" : ""}
                  onClick={() => switchTab(item.id)}
                >
                  {t(item.key)}
                </button>
              ))}
            </nav>
          </div>
        </header>

        {toast && (
          <div className={`capability-hub__toast ${toast.ok ? "ok" : "err"}`} role="status">
            <Icon name={toast.ok ? "check" : "alert"} size={14} />
            {toast.text}
          </div>
        )}

        <main className="capability-hub__body">
          <div className="capability-hub__col">
            {tab === "installed" && (
              <>
                <CapabilityConfigTab
                  key={configKey}
                  notify={notify}
                  onUseSkill={onUseSkill}
                  onOpenGateway={onOpenGateway}
                  onMutated={markStale}
                />

                <section className="capability-inv" aria-label={t("cap.tab.inventory")}>
                  <header className="capability-inv__bar">
                    <h3 className="capability-sec__title">
                      {t("cap.inv.sectionTitle")}
                      {inv && <span className="capability-inv__count">{inv.counts.total}</span>}
                      {inv && inv.counts.enabled > 0 && (
                        <span className="capability-badge ok">
                          {tf("cap.inv.enabledCount", { count: inv.counts.enabled })}
                        </span>
                      )}
                      {inv && inv.counts.failed > 0 && (
                        <span className="capability-badge err">
                          {tf("cap.inv.failedCount", { count: inv.counts.failed })}
                        </span>
                      )}
                    </h3>
                    <label className="capability-inv__search">
                      <Icon name="search" size={14} />
                      <input
                        value={invQuery}
                        onChange={(event) => setInvQuery(event.target.value)}
                        placeholder={t("cap.inv.searchPh")}
                        aria-label={t("cap.inv.searchAria")}
                      />
                    </label>
                  </header>

                  {inv && inv.counts.total > 0 && (
                    <div className="capability-inv__chips-bar" role="group" aria-label={t("cap.tabsAria")}>
                      {KIND_FILTERS.map((filter) => (
                        <button
                          type="button"
                          key={filter.id}
                          className={`capability-inv__kindchip${kindFilter === filter.id ? " active" : ""}`}
                          aria-pressed={kindFilter === filter.id}
                          onClick={() => setKindFilter(filter.id)}
                        >
                          <Icon name={filter.icon} size={13} />
                          {t(filter.key)}
                          <em>({kindCounts[filter.id]})</em>
                        </button>
                      ))}
                    </div>
                  )}

                  {invError && inv && (
                    <div className="capability-inv__error" role="alert">
                      <Icon name="alert" size={14} />
                      {t("cap.inv.error")} · {invError}
                    </div>
                  )}

                  {invLoading && !inv && <div className="capability-hub__loading">{t("cap.inv.loading")}</div>}

                  {invError && !inv && (
                    <div className="capability-empty capability-empty--compact" role="alert">
                      <Icon name="alert" size={26} />
                      <strong>{t("cap.inv.error")}</strong>
                      <p>{invError}</p>
                      <button type="button" className="btn" onClick={() => void loadInventory()}>
                        {t("cap.inv.retry")}
                      </button>
                    </div>
                  )}

                  {inv && inv.counts.total === 0 && (
                    <div className="capability-empty">
                      <Icon name="layers" size={28} />
                      <strong>{t("cap.inv.empty.title")}</strong>
                      <p>{t("cap.inv.empty.desc")}</p>
                    </div>
                  )}

                  {inv && inv.counts.total > 0 && !hasMatches && (
                    <div className="capability-empty">
                      <Icon name="search" size={28} />
                      <strong>{t("cap.inv.nomatch.title")}</strong>
                      <p>{t("cap.inv.nomatch.desc")}</p>
                    </div>
                  )}

                  {inv && hasMatches &&
                    filteredGroups.map((group) => (
                      <div className="capability-inv__group" key={group.id} role="group" aria-label={tk(group.title_key)}>
                        <header className="capability-inv__group-head">
                          <h4>{tk(group.title_key)}</h4>
                          <span>{tk(group.subtitle_key)}</span>
                          <em>{group.items.length}</em>
                        </header>
                        {group.errors.length > 0 && (
                          <p className="capability-act__error" role="status">
                            <Icon name="alert" size={14} />
                            {t("cap.inv.groupError")} · {group.errors.join(" / ")}
                          </p>
                        )}
                        <div className="capability-inv__list">
                          {group.items.map((item) => {
                            const open = Boolean(invExpanded[item.id]);
                            return (
                              <article
                                className={`capability-row-card capability-inv__card${open ? " is-open" : ""}`}
                                key={item.id}
                                data-status={item.status}
                              >
                                <button
                                  type="button"
                                  className="capability-card__hit"
                                  onClick={() => toggleItem(item.id)}
                                  aria-expanded={open}
                                >
                                  <CapabilityIcon {...itemVisual(item)} kind={item.kind} size={26} />
                                  <span className="capability-card__main">
                                    <span className="capability-card__title">
                                      <strong>{itemTitle(item)}</strong>
                                    </span>
                                    <span className="capability-card__desc">{itemDesc(item)}</span>
                                  </span>
                                  <span className="capability-inv__meta">
                                    <span className="capability-inv__kind">
                                      {t(KIND_KEYS[item.kind] || "cap.inv.kind.profile")}
                                    </span>
                                    <span className={`capability-status ${STATUS_CLASS[item.status] || ""}`}>
                                      {t(STATUS_KEYS[item.status] || "cap.inv.status.disabled")}
                                    </span>
                                  </span>
                                  <span className="capability-inv__chevron">
                                    <Icon name={open ? "chevronUp" : "chevronDown"} size={16} />
                                  </span>
                                </button>
                                {open && <ItemDetails item={item} />}
                              </article>
                            );
                          })}
                        </div>
                      </div>
                    ))}
                </section>
              </>
            )}

            {tab === "market" && (
              <CapabilityMarketTab
                key={marketKey}
                notify={notify}
                onMutated={markStale}
                focusSignal={marketFocus}
              />
            )}
          </div>
        </main>
      </div>
    </div>
  );
}

/** Legacy export kept for shared built-in skill labels (inventory + market). */
export { BUILTIN_SKILL_KEYS };
