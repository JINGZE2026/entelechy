import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import { t, tf, useLocale, type StringKey } from "../i18n/strings";
import { useEscape, useFocusTrap } from "../lib/focus";
import * as api from "../api";
import type { GatewayChannelInfo, RemoteSkill, SkillMarketItem } from "../api";

interface Props { onClose: () => void; onUseSkill: (name: string) => void; onOpenGateway?: () => void; }
type HubTab = "skills" | "plugins" | "connectors" | "partners";
type SkillTab = "local" | "market";

const SKILL_CATEGORIES: { id: string; key: StringKey }[] = [
  { id: "featured", key: "cap.cat.featured" },
  { id: "office", key: "cap.cat.office" },
  { id: "content", key: "cap.cat.content" },
  { id: "research", key: "cap.cat.research" },
  { id: "data", key: "cap.cat.data" },
  { id: "dev", key: "cap.cat.dev" },
  { id: "learn", key: "cap.cat.learn" },
];
const PLUGIN_CATEGORIES: { id: string; key: StringKey }[] = [
  { id: "all", key: "cap.cat.all" },
  { id: "content", key: "cap.cat.content" },
  { id: "officeBoost", key: "cap.cat.officeBoost" },
  { id: "research", key: "cap.cat.research" },
  { id: "dev", key: "cap.cat.dev" },
  { id: "data", key: "cap.cat.data" },
  { id: "added", key: "cap.cat.added" },
];
const PARTNER_CATEGORIES: { id: string; key: StringKey }[] = [
  { id: "all", key: "cap.cat.all" },
  { id: "content", key: "cap.cat.content" },
  { id: "officeBoost", key: "cap.cat.officeBoost" },
  { id: "dev", key: "cap.cat.dev" },
  { id: "learn", key: "cap.cat.learn" },
  { id: "minePartners", key: "cap.cat.minePartners" },
];

type PluginDef = { id: string; icon: string; cat: string; titleKey: StringKey; descKey: StringKey; tagKeys: StringKey[] };
const PLUGINS: PluginDef[] = [
  { id: "research", icon: "globe", cat: "research", titleKey: "cap.plugin.research.title", descKey: "cap.plugin.research.desc", tagKeys: ["cap.plugin.research.t0", "cap.plugin.research.t1", "cap.plugin.research.t2"] },
  { id: "browser", icon: "search", cat: "officeBoost", titleKey: "cap.plugin.browser.title", descKey: "cap.plugin.browser.desc", tagKeys: ["cap.plugin.browser.t0", "cap.plugin.browser.t1", "cap.plugin.browser.t2"] },
  { id: "document", icon: "book", cat: "content", titleKey: "cap.plugin.document.title", descKey: "cap.plugin.document.desc", tagKeys: ["cap.plugin.document.t0", "cap.plugin.document.t1", "cap.plugin.document.t2"] },
  { id: "code", icon: "code", cat: "dev", titleKey: "cap.plugin.code.title", descKey: "cap.plugin.code.desc", tagKeys: ["cap.plugin.code.t0", "cap.plugin.code.t1", "cap.plugin.code.t2"] },
  { id: "data", icon: "sliders", cat: "data", titleKey: "cap.plugin.data.title", descKey: "cap.plugin.data.desc", tagKeys: ["cap.plugin.data.t0", "cap.plugin.data.t1", "cap.plugin.data.t2"] },
  { id: "media", icon: "image", cat: "content", titleKey: "cap.plugin.media.title", descKey: "cap.plugin.media.desc", tagKeys: ["cap.plugin.media.t0", "cap.plugin.media.t1", "cap.plugin.media.t2"] },
];

type PartnerDef = { id: string; icon: string; cat: string; titleKey: StringKey; descKey: StringKey; tagKeys: StringKey[]; custom?: boolean };
const DEFAULT_PARTNERS: PartnerDef[] = [
  { id: "analyst", icon: "chart", cat: "officeBoost", titleKey: "cap.partner.analyst.title", descKey: "cap.partner.analyst.desc", tagKeys: ["cap.partner.analyst.t0", "cap.partner.analyst.t1"] },
  { id: "ppt", icon: "image", cat: "content", titleKey: "cap.partner.ppt.title", descKey: "cap.partner.ppt.desc", tagKeys: ["cap.partner.ppt.t0", "cap.partner.ppt.t1"] },
  { id: "designer", icon: "sparkles", cat: "content", titleKey: "cap.partner.designer.title", descKey: "cap.partner.designer.desc", tagKeys: ["cap.partner.designer.t0", "cap.partner.designer.t1"] },
  { id: "writer", icon: "message", cat: "content", titleKey: "cap.partner.writer.title", descKey: "cap.partner.writer.desc", tagKeys: ["cap.partner.writer.t0", "cap.partner.writer.t1", "cap.partner.writer.t2"] },
  { id: "engineer", icon: "code", cat: "dev", titleKey: "cap.partner.engineer.title", descKey: "cap.partner.engineer.desc", tagKeys: ["cap.partner.engineer.t0", "cap.partner.engineer.t1"] },
  { id: "strategy", icon: "briefcase", cat: "officeBoost", titleKey: "cap.partner.strategy.title", descKey: "cap.partner.strategy.desc", tagKeys: ["cap.partner.strategy.t0", "cap.partner.strategy.t1"] },
  { id: "interview", icon: "user", cat: "learn", titleKey: "cap.partner.interview.title", descKey: "cap.partner.interview.desc", tagKeys: ["cap.partner.interview.t0", "cap.partner.interview.t1"] },
  { id: "marketing", icon: "globe", cat: "officeBoost", titleKey: "cap.partner.marketing.title", descKey: "cap.partner.marketing.desc", tagKeys: ["cap.partner.marketing.t0", "cap.partner.marketing.t1"] },
  { id: "teacher", icon: "book", cat: "learn", titleKey: "cap.partner.teacher.title", descKey: "cap.partner.teacher.desc", tagKeys: ["cap.partner.teacher.t0", "cap.partner.teacher.t1"] },
];
const CONNECTOR_FALLBACK = [
  { id: "feishu", icon: "link", descKey: "cap.conn.feishu.desc" as StringKey, groupKey: "cap.cat.office" as StringKey },
  { id: "wecom", icon: "message", descKey: "cap.conn.wecom.desc" as StringKey, groupKey: "cap.cat.office" as StringKey },
  { id: "dingtalk", icon: "bell", descKey: "cap.conn.dingtalk.desc" as StringKey, groupKey: "cap.cat.office" as StringKey },
  { id: "notion", icon: "book", descKey: "cap.conn.notion.desc" as StringKey, groupKey: "cap.cat.knowledge" as StringKey },
  { id: "telegram", icon: "send", descKey: "cap.conn.telegram.desc" as StringKey, groupKey: "cap.cat.channel" as StringKey },
  { id: "webhook", icon: "globe", descKey: "cap.conn.webhook.desc" as StringKey, groupKey: "cap.cat.dev" as StringKey },
];

const BUILTIN_SKILL_KEYS: Record<string, { title: StringKey; desc: StringKey }> = {
  browser_automation: { title: "cap.skill.browser_automation.title", desc: "cap.skill.browser_automation.desc" },
  code_analysis: { title: "cap.skill.code_analysis.title", desc: "cap.skill.code_analysis.desc" },
  data_processing: { title: "cap.skill.data_processing.title", desc: "cap.skill.data_processing.desc" },
  deep_reasoning: { title: "cap.skill.deep_reasoning.title", desc: "cap.skill.deep_reasoning.desc" },
  document_processing: { title: "cap.skill.document_processing.title", desc: "cap.skill.document_processing.desc" },
  file_generation: { title: "cap.skill.file_generation.title", desc: "cap.skill.file_generation.desc" },
  human_approval: { title: "cap.skill.human_approval.title", desc: "cap.skill.human_approval.desc" },
  mcp_tools: { title: "cap.skill.mcp_tools.title", desc: "cap.skill.mcp_tools.desc" },
  model_routing: { title: "cap.skill.model_routing.title", desc: "cap.skill.model_routing.desc" },
  multi_agent: { title: "cap.skill.multi_agent.title", desc: "cap.skill.multi_agent.desc" },
  notification: { title: "cap.skill.notification.title", desc: "cap.skill.notification.desc" },
  rag_qa: { title: "cap.skill.rag_qa.title", desc: "cap.skill.rag_qa.desc" },
  scheduling: { title: "cap.skill.scheduling.title", desc: "cap.skill.scheduling.desc" },
  task_planning: { title: "cap.skill.task_planning.title", desc: "cap.skill.task_planning.desc" },
  web_research: { title: "cap.skill.web_research.title", desc: "cap.skill.web_research.desc" },
  workflow_design: { title: "cap.skill.workflow_design.title", desc: "cap.skill.workflow_design.desc" },
};

const CAT_KEYS: Record<string, StringKey> = {
  featured: "cap.cat.featured",
  all: "cap.cat.all",
  added: "cap.cat.added",
  minePartners: "cap.cat.minePartners",
  office: "cap.cat.office",
  officeBoost: "cap.cat.officeBoost",
  content: "cap.cat.content",
  research: "cap.cat.research",
  data: "cap.cat.data",
  dev: "cap.cat.dev",
  learn: "cap.cat.learn",
  knowledge: "cap.cat.knowledge",
  channel: "cap.cat.channel",
};

function readCustomPartners(): PartnerDef[] {
  try {
    const raw = JSON.parse(localStorage.getItem("entelechy_custom_partners_v1") || "[]");
    if (!Array.isArray(raw)) return [];
    return raw.map((item: any) => ({
      id: String(item.id || `custom_${Date.now()}`),
      icon: item.icon || "robot",
      cat: "minePartners",
      titleKey: (item.titleKey || item.title || "") as StringKey,
      descKey: (item.descKey || item.desc || "") as StringKey,
      tagKeys: Array.isArray(item.tagKeys) ? item.tagKeys : [t("cap.partner.customTag")],
      custom: true,
    })).filter((item) => item.titleKey);
  } catch {
    return [];
  }
}

const SOURCE_KEYS: Record<string, StringKey> = {
  builtin: "cap.source.builtin",
  user: "cap.source.user",
  project: "cap.source.project",
  installed: "cap.source.installed",
};
function sourceLabel(src: string): string {
  return SOURCE_KEYS[src] ? t(SOURCE_KEYS[src]) : src;
}
function sourceClass(src: string): string { return src === "builtin" ? "b" : src === "installed" || src === "user" ? "ok" : "accent"; }

function skillDisplay(s: SkillMarketItem): { title: string; desc: string } {
  const keys = s.source === "builtin" ? BUILTIN_SKILL_KEYS[s.name] : undefined;
  if (keys) return { title: t(keys.title), desc: t(keys.desc) };
  return { title: s.name, desc: s.description || t("cap.detail.noDesc") };
}

type DetailState = {
  kind: "skill" | "plugin" | "connector" | "partner";
  title: string;
  eyebrow: string;
  icon: string;
  desc: string;
  tags: string[];
  meta: { label: string; value: string }[];
  permissions?: string;
  actionLabel?: string;
  added?: boolean;
  onAction?: () => void;
  enabled?: boolean;
  onToggle?: () => void;
  toggleAria?: string;
};

export default function SkillsPanel({ onClose, onUseSkill, onOpenGateway }: Props) {
  useLocale();
  const [hubTab, setHubTab] = useState<HubTab>("skills");
  const [skillTab, setSkillTab] = useState<SkillTab>("local");
  const [scope, setScope] = useState<"all" | "mine">("all");
  const [category, setCategory] = useState("featured");
  const [query, setQuery] = useState("");
  const [items, setItems] = useState<SkillMarketItem[]>([]);
  const [remote, setRemote] = useState<RemoteSkill[]>([]);
  const [localHits, setLocalHits] = useState<SkillMarketItem[]>([]);
  const [remoteAvailable, setRemoteAvailable] = useState(true);
  const [searchNote, setSearchNote] = useState("");
  const [searching, setSearching] = useState(false);
  const [gwChannels, setGwChannels] = useState<GatewayChannelInfo[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const [busyName, setBusyName] = useState<string | null>(null);
  const [runOutput, setRunOutput] = useState<{ name: string; text: string } | null>(null);
  const [installedPlugins, setInstalledPlugins] = useState<string[]>(() => { try { return JSON.parse(localStorage.getItem("entelechy_plugins_v1") || "[]"); } catch { return []; } });
  const [addedPartners, setAddedPartners] = useState<string[]>(() => { try { return JSON.parse(localStorage.getItem("entelechy_partners_v1") || "[]"); } catch { return []; } });
  const [customPartners, setCustomPartners] = useState<PartnerDef[]>(readCustomPartners);
  const [createOpen, setCreateOpen] = useState(false);
  const [createName, setCreateName] = useState("");
  const [createPrompt, setCreatePrompt] = useState("");
  const [detail, setDetail] = useState<DetailState | null>(null);

  const detailRef = useRef<HTMLElement>(null);
  const createRef = useRef<HTMLDivElement>(null);
  const closeDetail = useCallback(() => setDetail(null), []);
  const closeCreate = useCallback(() => setCreateOpen(false), []);
  useFocusTrap(detailRef, Boolean(detail));
  useEscape(Boolean(detail), closeDetail);
  useFocusTrap(createRef, createOpen);
  useEscape(createOpen, closeCreate);

  const refresh = useCallback(async () => {
    setLoading(true); setError(null);
    try {
      const [skills, gateway] = await Promise.all([api.getSkillCatalog().catch(() => ({ skills: [] as SkillMarketItem[], count: 0 })), api.getGatewayStatus().catch(() => null)]);
      setItems(skills.skills || []); if (gateway) setGwChannels(Object.values(gateway.channels || {}));
    } catch (e: any) { setError(e?.message || t("cap.error.load")); } finally { setLoading(false); }
  }, []);
  useEffect(() => { refresh(); }, [refresh]);
  useEffect(() => { if (message) { const timer = window.setTimeout(() => setMessage(null), 2800); return () => window.clearTimeout(timer); } }, [message]);

  const doSearch = useCallback(async (q: string) => {
    if (!q.trim()) { setRemote([]); setLocalHits([]); return; }
    setSearching(true);
    try { const r = await api.searchSkills(q, 20); setLocalHits(r.local); setRemote(r.remote); setRemoteAvailable(r.remote_available); setSearchNote(r.note || ""); }
    catch (e: any) { setError(e?.message || t("cap.error.search")); } finally { setSearching(false); }
  }, []);

  const installedCount = useMemo(() => items.filter((s) => s.installed).length, [items]);
  const scopeSkills = useMemo(
    () => items.filter((s) => (scope === "mine" ? s.installed : (s.installed || ["builtin", "user", "project"].includes(s.source)))),
    [items, scope],
  );
  const partners = useMemo<PartnerDef[]>(
    () => [...customPartners, ...DEFAULT_PARTNERS],
    [customPartners],
  );
  const partnerTitle = (p: PartnerDef) => (p.custom ? p.titleKey : t(p.titleKey));
  const partnerDesc = (p: PartnerDef) => (p.custom ? p.descKey : t(p.descKey));
  const partnerTags = (p: PartnerDef) => (p.custom ? p.tagKeys : p.tagKeys.map((k) => t(k)));

  const matchCat = useCallback((raw: string | undefined, catId: string) => {
    if (catId === "featured" || catId === "all") return true;
    const label = CAT_KEYS[catId] ? t(CAT_KEYS[catId]) : catId;
    const value = (raw || "").toLowerCase();
    return value === catId || value === label.toLowerCase();
  }, []);

  const visiblePlugins = useMemo(() => PLUGINS.filter((p) => {
    const title = t(p.titleKey); const desc = t(p.descKey); const tags = p.tagKeys.map((k) => t(k)).join("");
    const categoryMatch = category === "all" || (category === "added" ? installedPlugins.includes(p.id) : p.cat === category);
    const scopeMatch = scope === "all" || installedPlugins.includes(p.id);
    return categoryMatch && scopeMatch && (!query.trim() || `${title}${desc}${tags}`.toLowerCase().includes(query.trim().toLowerCase()));
  }), [category, installedPlugins, query, scope]);

  const visiblePartners = useMemo(() => partners.filter((p) => {
    const title = partnerTitle(p); const desc = partnerDesc(p); const tags = partnerTags(p).join("");
    const categoryMatch = category === "all" || (category === "minePartners" ? Boolean(p.custom) : p.cat === category);
    const scopeMatch = scope === "all" || addedPartners.includes(p.id);
    return categoryMatch && scopeMatch && (!query.trim() || `${title}${desc}${tags}`.toLowerCase().includes(query.trim().toLowerCase()));
  }), [addedPartners, category, partners, query, scope]);

  const connectors = useMemo(() => gwChannels.length > 0
    ? gwChannels.map((c) => ({ id: c.id, label: c.label, icon: c.icon || "link", desc: c.desc, group: c.group || t("cap.eyebrow.connector"), bound: c.bound, enabled: c.enabled }))
    : CONNECTOR_FALLBACK.map((c) => ({ id: c.id, label: t(`cap.conn.${c.id}.label` as StringKey), icon: c.icon, desc: t(c.descKey), group: t(c.groupKey), bound: false, enabled: true })),
  [gwChannels]);
  const visibleConnectors = useMemo(() => scope === "mine" ? connectors.filter((c) => c.bound) : connectors, [connectors, scope]);

  const localSkillItems = useMemo(() => scopeSkills.filter((s) => {
    const match = matchCat(s.category, category) && (!query.trim() || `${s.name}${s.description}${skillDisplay(s).title}${skillDisplay(s).desc}`.toLowerCase().includes(query.trim().toLowerCase()));
    return match;
  }), [category, matchCat, query, scopeSkills]);

  const runSkill = async (name: string) => {
    setBusyName(name); setError(null);
    try {
      const r = await api.runSkill(name);
      const text = r.mode === "script"
        ? (r.error ? tf("cap.run.error", { error: r.error }) : r.output || t("cap.run.empty"))
        : r.instructions.slice(0, 1500) + (r.instructions.length > 1500 ? `\n${t("cap.run.truncated")}` : "");
      setRunOutput({ name, text }); onUseSkill(name);
    } catch (e: any) { setError(e?.message || t("cap.error.run")); } finally { setBusyName(null); }
  };
  const installSkill = async (slug: string) => {
    setBusyName(slug); setError(null);
    try { const r = await api.installSkill(slug); if (!r.success) throw new Error(r.message || t("cap.error.install")); setMessage({ ok: true, text: t("cap.toast.skillAdded") }); await refresh(); }
    catch (e: any) { setError(e?.message || t("cap.error.install")); } finally { setBusyName(null); }
  };
  const uninstallSkill = async (name: string) => { setBusyName(name); try { await api.uninstallSkill(name); setMessage({ ok: true, text: t("cap.toast.skillRemoved") }); await refresh(); } catch (e: any) { setError(e?.message || t("cap.error.uninstall")); } finally { setBusyName(null); } };
  const togglePlugin = (id: string, title: string) => {
    const next = installedPlugins.includes(id) ? installedPlugins.filter((x) => x !== id) : [...installedPlugins, id];
    setInstalledPlugins(next); localStorage.setItem("entelechy_plugins_v1", JSON.stringify(next));
    setMessage({ ok: true, text: next.includes(id) ? tf("cap.toast.pluginAdded", { title }) : tf("cap.toast.pluginRemoved", { title }) });
  };
  const togglePartner = (id: string, title: string) => {
    const next = addedPartners.includes(id) ? addedPartners.filter((x) => x !== id) : [...addedPartners, id];
    setAddedPartners(next); localStorage.setItem("entelechy_partners_v1", JSON.stringify(next));
    setMessage({ ok: true, text: next.includes(id) ? tf("cap.toast.partnerAdded", { title }) : tf("cap.toast.partnerRemoved", { title }) });
  };
  const testConnector = async (id: string, label: string) => {
    setBusyName(id);
    try { const r = await api.testGateway(id); setMessage({ ok: !!r.ok, text: r.ok ? tf("cap.toast.connOk", { label }) : (r.error || t("cap.error.connect")) }); }
    catch (e: any) { setMessage({ ok: false, text: e?.message || t("cap.error.connect") }); } finally { setBusyName(null); }
  };
  const createPartner = () => {
    const title = createName.trim(); if (!title) return;
    const id = `custom_${Date.now()}`;
    const item: PartnerDef = {
      id, icon: "robot", cat: "minePartners",
      titleKey: title as StringKey, descKey: (createPrompt.trim() || t("cap.partner.defaultDesc")) as StringKey,
      tagKeys: [t("cap.partner.customTag") as StringKey], custom: true,
    };
    const next = [item, ...customPartners];
    setCustomPartners(next); localStorage.setItem("entelechy_custom_partners_v1", JSON.stringify(next));
    setAddedPartners((prev) => [...prev, id]);
    setCreateName(""); setCreatePrompt(""); setCreateOpen(false);
    setMessage({ ok: true, text: t("cap.toast.partnerCreated") });
  };

  const hubTabs: [HubTab, string, StringKey][] = [
    ["skills", "sparkles", "cap.tab.skills"],
    ["plugins", "layers", "cap.tab.plugins"],
    ["connectors", "link", "cap.tab.connectors"],
    ["partners", "robot", "cap.tab.partners"],
  ];
  const activeCategories = hubTab === "skills" ? SKILL_CATEGORIES : hubTab === "partners" ? PARTNER_CATEGORIES : PLUGIN_CATEGORIES;
  const switchTab = (tab: HubTab) => { setHubTab(tab); setQuery(""); setCategory(tab === "skills" ? "featured" : "all"); };

  const openSkillDetail = (s: SkillMarketItem) => {
    const d = skillDisplay(s);
    const enabled = s.installed || s.source !== "installed";
    setDetail({
      kind: "skill",
      title: d.title,
      eyebrow: `${sourceLabel(s.source)} · ${s.name}`,
      icon: "sparkles",
      desc: d.desc,
      tags: s.triggers || [],
      meta: [
        { label: t("cap.detail.source"), value: sourceLabel(s.source) },
        { label: t("cap.detail.version"), value: s.version || "—" },
        { label: t("cap.detail.author"), value: s.author || "—" },
        { label: t("cap.detail.category"), value: s.category || "—" },
        ...(s.path ? [{ label: t("cap.detail.path"), value: s.path }] : []),
      ],
      permissions: s.has_scripts ? t("cap.detail.permScript") : t("cap.detail.permPrompt"),
      actionLabel: t("cap.action.run"),
      onAction: () => runSkill(s.name),
      enabled,
      onToggle: s.source === "installed" ? () => uninstallSkill(s.name) : undefined,
      toggleAria: tf("cap.detail.enabledAria", { name: d.title }),
    });
  };

  const openPluginDetail = (p: PluginDef) => {
    const title = t(p.titleKey); const added = installedPlugins.includes(p.id);
    setDetail({
      kind: "plugin", title, eyebrow: t("cap.eyebrow.plugin"), icon: p.icon, desc: t(p.descKey),
      tags: p.tagKeys.map((k) => t(k)),
      meta: [{ label: t("cap.detail.category"), value: CAT_KEYS[p.cat] ? t(CAT_KEYS[p.cat]) : t("cap.cat.all") }],
      actionLabel: added ? t("cap.action.removePlugin") : t("cap.action.addPlugin"),
      added,
      onAction: () => togglePlugin(p.id, title),
      enabled: added,
      onToggle: () => togglePlugin(p.id, title),
      toggleAria: tf("cap.detail.enabledAria", { name: title }),
    });
  };

  const openConnectorDetail = (c: (typeof connectors)[number]) => {
    setDetail({
      kind: "connector",
      title: c.label,
      eyebrow: c.bound ? t("cap.eyebrow.connected") : t("cap.eyebrow.connector"),
      icon: c.icon,
      desc: c.desc || t("cap.eyebrow.connector"),
      tags: [c.group, c.enabled ? t("cap.detail.enabled") : t("cap.detail.disabled")],
      meta: [{ label: t("cap.detail.category"), value: c.group }, { label: t("cap.detail.status"), value: c.bound ? t("cap.eyebrow.connected") : t("cap.detail.disabled") }],
      actionLabel: c.bound ? t("cap.action.testConn") : t("cap.action.connect"),
      added: c.bound,
      onAction: c.bound ? () => testConnector(c.id, c.label) : () => onOpenGateway?.(),
    });
  };

  const openPartnerDetail = (p: PartnerDef) => {
    const title = partnerTitle(p); const added = addedPartners.includes(p.id);
    setDetail({
      kind: "partner",
      title,
      eyebrow: p.custom ? t("cap.partner.mine") : t("cap.partner.badge"),
      icon: p.icon,
      desc: partnerDesc(p),
      tags: partnerTags(p),
      meta: [{ label: t("cap.detail.category"), value: p.custom ? t("cap.partner.mine") : (CAT_KEYS[p.cat] ? t(CAT_KEYS[p.cat]) : t("cap.cat.all")) }],
      actionLabel: added ? t("cap.action.removePartner") : t("cap.action.addPartner"),
      added,
      onAction: () => { togglePartner(p.id, title); if (!added) onUseSkill(`${t("cap.partner.badge")}: ${title}`); },
      enabled: added,
      onToggle: () => togglePartner(p.id, title),
      toggleAria: tf("cap.detail.enabledAria", { name: title }),
    });
  };

  const skillCount = scope === "mine" ? installedCount : scopeSkills.length;

  return (
    <div className="capability-hub" onClick={onClose}>
      <div className="capability-hub__shell" onClick={(e) => e.stopPropagation()}>
        <header className="capability-hub__head">
          <div className="capability-hub__title">
            <Icon name="layers" size={19} />
            <div><span>{t("cap.title")}</span><strong>{t("cap.subtitle")}</strong></div>
          </div>
          <div className="capability-hub__head-actions">
            <label className="capability-hub__search">
              <Icon name="search" size={15} />
              <input
                value={query}
                onChange={(e) => { setQuery(e.target.value); if (hubTab === "skills" && skillTab === "market") doSearch(e.target.value); }}
                placeholder={hubTab === "skills" ? t("cap.search.skill") : t("cap.search")}
              />
            </label>
            <button type="button" className={`hub-head-btn${scope === "mine" ? " is-active" : ""}`} onClick={() => { setScope((s) => (s === "all" ? "mine" : "all")); setSkillTab("local"); setQuery(""); }}>
              <Icon name="briefcase" size={14} /> {scope === "mine" ? t("cap.scope.all") : t("cap.scope.mine")}
            </button>
            <button type="button" className="hub-head-btn hub-head-btn--icon" onClick={() => refresh()} disabled={loading} title={t("cap.refresh")} aria-label={t("cap.refresh")}>
              <Icon name="refresh" size={14} className={loading ? "spin" : ""} />
            </button>
            {hubTab === "partners" && (
              <button type="button" className="hub-head-btn hub-head-btn--primary" onClick={() => setCreateOpen(true)}>
                <Icon name="plus" size={14} /> {t("cap.new")}
              </button>
            )}
            <button type="button" className="hub-head-btn hub-head-btn--close" onClick={onClose} title={t("cap.close")} aria-label={t("cap.close")}>
              <Icon name="x" size={16} />
            </button>
          </div>
        </header>
        <nav className="capability-hub__tabs" aria-label={t("cap.tabsAria")}>
          {hubTabs.map(([id, icon, labelKey]) => (
            <button type="button" key={id} className={hubTab === id ? "active" : ""} onClick={() => switchTab(id)}>
              <Icon name={icon} size={15} />{t(labelKey)}
            </button>
          ))}
        </nav>
        {hubTab !== "connectors" && (
          <nav className="capability-hub__categories">
            {activeCategories.map((item) => (
              <button type="button" key={item.id} className={category === item.id ? "active" : ""} onClick={() => setCategory(item.id)}>
                {t(item.key)}
              </button>
            ))}
          </nav>
        )}
        {error && <div className="capability-hub__error" role="alert"><Icon name="alert" size={14} />{error}</div>}
        {message && <div className={`capability-hub__toast ${message.ok ? "ok" : "err"}`} role="status"><Icon name={message.ok ? "check" : "alert"} size={14} />{message.text}</div>}
        <main className="capability-hub__body">
          <div className="capability-scope">
            <span className="capability-scope__dot" />
            {scope === "mine" ? t("cap.scope.mine") : t("cap.scope.catalog")}
            <small>{scope === "mine" ? t("cap.scope.mineSub") : t("cap.scope.catalogSub")}</small>
          </div>

          {hubTab === "skills" && (
            <>
              <div className="capability-hub__subtabs">
                <button type="button" className={skillTab === "local" ? "active" : ""} onClick={() => setSkillTab("local")}>
                  {scope === "mine" ? t("cap.localTab.mine") : t("cap.localTab.local")} <span>{skillCount}</span>
                </button>
                <button type="button" className={skillTab === "market" ? "active" : ""} onClick={() => setSkillTab("market")}>
                  {t("cap.localTab.market")}
                </button>
              </div>
              {loading && <div className="capability-hub__loading">{t("cap.loading")}</div>}
              {skillTab === "local" && !loading && (
                <div className="capability-card-grid">
                  {localSkillItems.map((s) => {
                    const d = skillDisplay(s);
                    return (
                      <article className="capability-card skill-capability" key={s.name}>
                        <button type="button" className="capability-card__hit" onClick={() => openSkillDetail(s)}>
                          <span className="capability-card__icon"><Icon name="sparkles" size={19} /></span>
                          <span className="capability-card__main">
                            <span className="capability-card__title">
                              <strong>{d.title}</strong>
                              <span className={`capability-badge ${sourceClass(s.source)}`}>{sourceLabel(s.source)}</span>
                            </span>
                            {d.title !== s.name && <span className="capability-card__id">{s.name}</span>}
                            <span className="capability-card__desc">{d.desc}</span>
                            <span className="capability-card__tags">{(s.triggers || []).slice(0, 3).map((tag) => <span key={tag}>{tag}</span>)}</span>
                          </span>
                        </button>
                        <div className="capability-card__actions">
                          <button type="button" className="capability-add" onClick={() => runSkill(s.name)} disabled={busyName === s.name} title={t("cap.action.run")} aria-label={`${t("cap.action.run")} ${d.title}`}>
                            <Icon name="play" size={15} />
                          </button>
                          {s.source === "installed" && (
                            <button type="button" className="capability-more" onClick={() => uninstallSkill(s.name)} title={t("cap.action.remove")} aria-label={`${t("cap.action.remove")} ${d.title}`}>
                              <Icon name="trash" size={13} />
                            </button>
                          )}
                        </div>
                      </article>
                    );
                  })}
                </div>
              )}
              {skillTab === "local" && !loading && localSkillItems.length === 0 && (
                <div className="capability-empty">
                  <Icon name="sparkles" size={28} />
                  <strong>{scope === "mine" ? t("cap.empty.mine.title") : t("cap.empty.local.title")}</strong>
                  <p>{t("cap.empty.local.desc")}</p>
                </div>
              )}
              {skillTab === "market" && (
                <div className="capability-card-grid">
                  {localHits.map((s) => (
                    <article className="capability-card" key={s.name}>
                      <span className="capability-card__icon"><Icon name="sparkles" size={19} /></span>
                      <span className="capability-card__main">
                        <span className="capability-card__title"><strong>{skillDisplay(s).title}</strong><span className="capability-badge">{t("cap.market.localBadge")}</span></span>
                        <span className="capability-card__desc">{skillDisplay(s).desc}</span>
                      </span>
                      <button type="button" className="capability-add" onClick={() => runSkill(s.name)} title={t("cap.action.run")} aria-label={`${t("cap.action.run")} ${skillDisplay(s).title}`}>
                        <Icon name="play" size={15} />
                      </button>
                    </article>
                  ))}
                  {remote.map((s) => (
                    <article className="capability-card" key={s.slug}>
                      <span className="capability-card__icon capability-card__icon--blue"><Icon name="download" size={18} /></span>
                      <span className="capability-card__main">
                        <span className="capability-card__title"><strong>{s.name}</strong><span className="capability-badge">{s.category || t("cap.market.communityBadge")}</span></span>
                        <span className="capability-card__desc">{s.description || t("cap.market.communityDesc")}</span>
                        <span className="capability-card__tags">
                          <span>{s.author || t("cap.market.communityAuthor")}</span>
                          {s.downloads > 0 && <span>{tf("cap.market.downloads", { count: s.downloads })}</span>}
                        </span>
                      </span>
                      <button type="button" className="capability-add" onClick={() => installSkill(s.slug)} disabled={busyName === s.slug} title={t("cap.action.add")} aria-label={`${t("cap.action.add")} ${s.name}`}>
                        <Icon name="plus" size={17} />
                      </button>
                    </article>
                  ))}
                </div>
              )}
              {skillTab === "market" && !searching && !remote.length && !localHits.length && (
                <div className="capability-empty">
                  <Icon name="search" size={28} />
                  <strong>{remoteAvailable ? t("cap.market.emptyTitle") : t("cap.market.offlineTitle")}</strong>
                  <p>{searchNote || t("cap.market.emptyHint")}</p>
                </div>
              )}
            </>
          )}

          {hubTab === "plugins" && (
            <>
              <div className="capability-section-label">{t("cap.section.plugins")} <span>{t("cap.section.pluginsSub")}</span></div>
              <div className="capability-card-grid capability-card-grid--three">
                {visiblePlugins.map((p) => {
                  const added = installedPlugins.includes(p.id);
                  return (
                    <article className="capability-card capability-card--vertical" key={p.id}>
                      <button type="button" className="capability-card__hit" onClick={() => openPluginDetail(p)}>
                        <span className="capability-card__icon"><Icon name={p.icon} size={20} /></span>
                        <span className="capability-card__main">
                          <span className="capability-card__title"><strong>{t(p.titleKey)}</strong><span className="capability-badge">{t("cap.eyebrow.plugin")}</span></span>
                          <span className="capability-card__desc">{t(p.descKey)}</span>
                          <span className="capability-card__tags">{p.tagKeys.map((k) => <span key={k}>{t(k)}</span>)}</span>
                        </span>
                      </button>
                      <button type="button" className={`capability-wide-action ${added ? "is-added" : ""}`} onClick={() => togglePlugin(p.id, t(p.titleKey))}>
                        {added ? <><Icon name="check" size={14} /> {t("cap.action.added")}</> : <><Icon name="plus" size={14} /> {t("cap.action.add")}</>}
                      </button>
                    </article>
                  );
                })}
              </div>
              {!visiblePlugins.length && (
                <div className="capability-empty capability-empty--compact">
                  <Icon name="layers" size={26} />
                  <strong>{t("cap.empty.plugins.title")}</strong>
                  <p>{t("cap.empty.plugins.desc")}</p>
                </div>
              )}
            </>
          )}

          {hubTab === "connectors" && (
            <>
              <div className="capability-section-label">{t("cap.section.connectors")} <span>{t("cap.section.connectorsSub")}</span></div>
              <div className="capability-card-grid capability-card-grid--three">
                {visibleConnectors.map((c) => (
                  <article className="capability-card capability-card--vertical" key={c.id}>
                    <button type="button" className="capability-card__hit" onClick={() => openConnectorDetail(c)}>
                      <span className="capability-card__icon capability-card__icon--connector"><Icon name={c.icon} size={20} /></span>
                      <span className="capability-card__main">
                        <span className="capability-card__title"><strong>{c.label}</strong><span className={`capability-badge ${c.bound ? "ok" : ""}`}>{c.bound ? t("cap.eyebrow.connected") : t("cap.eyebrow.connector")}</span></span>
                        <span className="capability-card__desc">{c.desc || t("cap.eyebrow.connector")}</span>
                        <span className="capability-card__tags"><span>{c.group}</span>{c.enabled && <span>{t("cap.detail.enabled")}</span>}</span>
                      </span>
                    </button>
                    {c.bound ? (
                      <button type="button" className="capability-wide-action is-added" onClick={() => testConnector(c.id, c.label)} disabled={busyName === c.id}>
                        <Icon name="check" size={14} /> {t("cap.action.test")}
                      </button>
                    ) : (
                      <button type="button" className="capability-wide-action" onClick={() => onOpenGateway?.()}>
                        <Icon name="plus" size={14} /> {t("cap.action.connect")}
                      </button>
                    )}
                  </article>
                ))}
              </div>
              {!visibleConnectors.length && (
                <div className="capability-empty capability-empty--compact">
                  <Icon name="link" size={26} />
                  <strong>{t("cap.empty.connectors.title")}</strong>
                  <p>{t("cap.empty.connectors.desc")}</p>
                </div>
              )}
            </>
          )}

          {hubTab === "partners" && (
            <>
              <div className="capability-section-label">{t("cap.section.partners")} <span>{t("cap.section.partnersSub")}</span></div>
              <div className="capability-card-grid capability-card-grid--three">
                {visiblePartners.map((p) => {
                  const added = addedPartners.includes(p.id);
                  return (
                    <article className="capability-card capability-card--vertical capability-card--partner" key={p.id}>
                      <button type="button" className="capability-card__hit" onClick={() => openPartnerDetail(p)}>
                        <span className="partner-avatar"><Icon name={p.icon} size={23} /></span>
                        <span className="capability-card__main">
                          <span className="capability-card__title"><strong>{partnerTitle(p)}</strong>{p.custom && <span className="capability-badge ok">{t("cap.partner.customBadge")}</span>}</span>
                          <span className="capability-card__desc">{partnerDesc(p)}</span>
                          <span className="capability-card__tags">{partnerTags(p).map((tag) => <span key={tag}>{tag}</span>)}</span>
                        </span>
                      </button>
                      <button
                        type="button"
                        className={`capability-wide-action ${added ? "is-added" : ""}`}
                        onClick={() => { togglePartner(p.id, partnerTitle(p)); if (!added) onUseSkill(`${t("cap.partner.badge")}: ${partnerTitle(p)}`); }}
                      >
                        {added ? <><Icon name="check" size={14} /> {t("cap.action.addedPartner")}</> : <><Icon name="plus" size={14} /> {t("cap.action.addPartner")}</>}
                      </button>
                    </article>
                  );
                })}
              </div>
              {!visiblePartners.length && (
                <div className="capability-empty capability-empty--compact">
                  <Icon name="robot" size={26} />
                  <strong>{t("cap.empty.partners.title")}</strong>
                  <p>{t("cap.empty.partners.desc")}</p>
                </div>
              )}
            </>
          )}
        </main>
        {runOutput && (
          <div className="capability-runout">
            <div>
              <Icon name="terminal" size={13} /> {runOutput.name}
              <button type="button" onClick={() => setRunOutput(null)} aria-label={t("cap.close")}><Icon name="x" size={13} /></button>
            </div>
            <pre>{runOutput.text}</pre>
          </div>
        )}
      </div>

      {createOpen && (
        <div className="partner-create-backdrop" onClick={(e) => { e.stopPropagation(); setCreateOpen(false); }}>
          <div className="partner-create" ref={createRef} role="dialog" aria-modal="true" aria-labelledby="partner-create-title" onClick={(e) => e.stopPropagation()}>
            <div className="partner-create__head">
              <strong id="partner-create-title">{t("cap.partner.createTitle")}</strong>
              <button type="button" onClick={() => setCreateOpen(false)} aria-label={t("cap.close")}><Icon name="x" size={16} /></button>
            </div>
            <div className="partner-create__body">
              <input value={createName} onChange={(e) => setCreateName(e.target.value)} placeholder={t("cap.partner.namePlaceholder")} autoFocus />
              <textarea value={createPrompt} onChange={(e) => setCreatePrompt(e.target.value)} placeholder={t("cap.partner.promptPlaceholder")} rows={4} />
            </div>
            <div className="partner-create__foot">
              <button type="button" className="btn" onClick={() => setCreateOpen(false)}>{t("dialog.cancel")}</button>
              <button type="button" className="btn primary" disabled={!createName.trim()} onClick={createPartner}>{t("cap.partner.create")}</button>
            </div>
          </div>
        </div>
      )}

      {detail && (
        <div className="capability-detail-backdrop" onClick={closeDetail}>
          <section className="capability-detail" ref={detailRef} role="dialog" aria-modal="true" aria-labelledby="capability-detail-title" onClick={(e) => e.stopPropagation()}>
            <div className="capability-detail__top">
              <div className="capability-detail__icon"><Icon name={detail.icon} size={24} /></div>
              <button type="button" className="capability-detail__close" onClick={closeDetail} aria-label={t("cap.close")}><Icon name="x" size={17} /></button>
            </div>
            <span className="capability-detail__eyebrow">{detail.eyebrow}</span>
            <h2 id="capability-detail-title">{detail.title}</h2>
            <p>{detail.desc}</p>
            {detail.meta.length > 0 && (
              <dl className="capability-detail__meta">
                {detail.meta.map((row) => (
                  <div key={row.label}>
                    <dt>{row.label}</dt>
                    <dd title={row.value}>{row.value}</dd>
                  </div>
                ))}
              </dl>
            )}
            {detail.enabled !== undefined && (
              <div className="capability-detail__status">
                <span>{t("cap.detail.status")}</span>
                {detail.onToggle ? (
                  <button
                    type="button"
                    role="switch"
                    aria-checked={detail.enabled}
                    aria-label={detail.toggleAria || t("cap.detail.status")}
                    className={`switch${detail.enabled ? " on" : ""}`}
                    onClick={detail.onToggle}
                  >
                    <span className="switch-knob" />
                  </button>
                ) : (
                  <strong>{detail.enabled ? t("cap.detail.enabled") : t("cap.detail.disabled")}</strong>
                )}
              </div>
            )}
            {detail.permissions && (
              <div className="capability-detail__block">
                <span className="capability-detail__label">{t("cap.detail.permissions")}</span>
                <p>{detail.permissions}</p>
              </div>
            )}
            {detail.tags.length > 0 && (
              <div className="capability-detail__block">
                <span className="capability-detail__label">{t("cap.detail.examples")}</span>
                <div className="capability-detail__tags">{detail.tags.map((tag) => <span key={tag}>{tag}</span>)}</div>
              </div>
            )}
            <div className="capability-detail__foot">
              <button type="button" className="btn" onClick={closeDetail}>{t("cap.action.later")}</button>
              {detail.actionLabel && (
                <button type="button" className={`btn primary${detail.added ? " is-added" : ""}`} onClick={() => { detail.onAction?.(); setDetail(null); }}>
                  {detail.actionLabel}
                </button>
              )}
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
