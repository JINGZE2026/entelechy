import { useCallback, useEffect, useMemo, useState } from "react";
import { Icon } from "../lib/icons";
import * as api from "../api";
import type { GatewayChannelInfo, RemoteSkill, SkillMarketItem } from "../api";

interface Props { onClose: () => void; onUseSkill: (name: string) => void; onOpenGateway?: () => void; }
type HubTab = "skills" | "plugins" | "connectors" | "partners";
type SkillTab = "local" | "market";

const SKILL_CATEGORIES = ["精选", "办公协作", "内容创作", "研究分析", "数据处理", "开发工具", "学习教育"];
const PLUGIN_CATEGORIES = ["全部", "内容创作", "办公提效", "研究分析", "开发工具", "数据处理", "已添加"];
const PARTNER_CATEGORIES = ["全部", "内容创作", "办公提效", "开发工具", "学习教育", "我的伙伴"];
const PLUGINS = [
  { id: "research", icon: "globe", title: "深度研究", desc: "自动检索资料、交叉验证来源并输出结构化报告", category: "研究分析", tags: ["多源检索", "引用溯源", "研究报告"] },
  { id: "browser", icon: "search", title: "浏览器自动化", desc: "打开网页、提取信息、填写表单并完成重复操作", category: "办公提效", tags: ["网页操作", "数据采集", "自动填表"] },
  { id: "document", icon: "book", title: "文档工厂", desc: "生成和整理 Word、PDF、PPT 等专业文档", category: "内容创作", tags: ["Word", "PDF", "演示文稿"] },
  { id: "code", icon: "code", title: "代码工程师", desc: "编写、调试、审查代码并运行隔离测试", category: "开发工具", tags: ["代码审查", "测试", "重构"] },
  { id: "data", icon: "sliders", title: "数据分析师", desc: "读取表格并完成清洗、分析、可视化和结论提炼", category: "数据处理", tags: ["表格分析", "图表", "洞察"] },
  { id: "media", icon: "image", title: "视觉创作", desc: "根据主题生成图片、海报和视觉素材", category: "内容创作", tags: ["图片生成", "海报", "创意设计"] },
];
type Partner = { id: string; icon: string; title: string; desc: string; category: string; tags: string[]; custom?: boolean };
const DEFAULT_PARTNERS: Partner[] = [
  { id: "analyst", icon: "chart", title: "数据分析师", desc: "擅长业务数据分析与指标诊断，帮你从数据中找到答案", category: "办公提效", tags: ["业务分析", "经营诊断"] },
  { id: "ppt", icon: "image", title: "PPT 制作专家", desc: "把零散的业务思路整理成有逻辑、有视觉的演示文稿", category: "内容创作", tags: ["演示策划", "网页演示"] },
  { id: "designer", icon: "sparkles", title: "UI 设计师", desc: "专注设计系统与组件规范，打磨界面细节和交互体验", category: "内容创作", tags: ["界面原型", "组件规范"] },
  { id: "writer", icon: "message", title: "内容创作伙伴", desc: "从选题、撰写到发布，持续产出有观点的内容", category: "内容创作", tags: ["选题", "写作", "编辑"] },
  { id: "engineer", icon: "code", title: "高级开发工程师", desc: "帮你把想法变成真正能用的产品，定位问题并完成修复", category: "开发工具", tags: ["功能开发", "问题排查"] },
  { id: "strategy", icon: "briefcase", title: "战略报告顾问", desc: "面向职场写作与知识工作，输出清晰有说服力的报告", category: "办公提效", tags: ["执行摘要", "决策报告"] },
  { id: "interview", icon: "user", title: "AI 面试陪练官", desc: "面向求职者提供简历诊断、模拟面试和成长建议", category: "学习教育", tags: ["面试训练", "职业发展"] },
  { id: "marketing", icon: "globe", title: "增长运营专家", desc: "围绕产品卖点、用户画像和渠道策略制定增长计划", category: "办公提效", tags: ["用户洞察", "增长策略"] },
  { id: "teacher", icon: "book", title: "学习教练", desc: "把复杂知识拆成容易理解、可以坚持的学习路径", category: "学习教育", tags: ["知识梳理", "学习计划"] },
];
const CONNECTOR_FALLBACK = [
  { id: "feishu", label: "飞书", icon: "link", desc: "直接处理飞书文档、日历和消息", group: "办公协作" },
  { id: "wecom", label: "企业微信", icon: "message", desc: "通过企业微信接收任务结果和通知", group: "办公协作" },
  { id: "dingtalk", label: "钉钉", icon: "bell", desc: "连接钉钉消息与组织协作能力", group: "办公协作" },
  { id: "notion", label: "Notion", icon: "book", desc: "查找资料、整理知识库和项目文档", group: "知识管理" },
  { id: "telegram", label: "Telegram", icon: "send", desc: "通过 Telegram 接收智能体通知", group: "消息渠道" },
  { id: "webhook", label: "Webhook", icon: "globe", desc: "使用标准 Webhook 连接你的业务系统", group: "开发工具" },
];
const SOURCE_LABEL: Record<string, string> = { builtin: "内置", user: "用户", project: "项目", installed: "已安装" };
function sourceClass(src: string): string { return src === "builtin" ? "b" : src === "installed" || src === "user" ? "ok" : "accent"; }

export default function SkillsPanel({ onClose, onUseSkill, onOpenGateway }: Props) {
  const [hubTab, setHubTab] = useState<HubTab>("skills");
  const [skillTab, setSkillTab] = useState<SkillTab>("local");
  const [scope, setScope] = useState<"all" | "mine">("all");
  const [category, setCategory] = useState("精选");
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
  const [customPartners, setCustomPartners] = useState<Partner[]>(() => { try { return JSON.parse(localStorage.getItem("entelechy_custom_partners_v1") || "[]"); } catch { return []; } });
  const [createOpen, setCreateOpen] = useState(false);
  const [createName, setCreateName] = useState("");
  const [createPrompt, setCreatePrompt] = useState("");
  const [detail, setDetail] = useState<{ title: string; eyebrow: string; icon: string; desc: string; tags: string[]; action?: string; added?: boolean; onAction?: () => void } | null>(null);

  const refresh = useCallback(async () => {
    setLoading(true); setError(null);
    try {
      const [skills, gateway] = await Promise.all([api.getSkillCatalog().catch(() => ({ skills: [] as SkillMarketItem[], count: 0 })), api.getGatewayStatus().catch(() => null)]);
      setItems(skills.skills || []); if (gateway) setGwChannels(Object.values(gateway.channels || {}));
    } catch (e: any) { setError(e?.message || "加载能力中心失败"); } finally { setLoading(false); }
  }, []);
  useEffect(() => { refresh(); }, [refresh]);
  useEffect(() => { if (message) { const t = window.setTimeout(() => setMessage(null), 2800); return () => window.clearTimeout(t); } }, [message]);
  const doSearch = useCallback(async (q: string) => {
    if (!q.trim()) { setRemote([]); setLocalHits([]); return; }
    setSearching(true);
    try { const r = await api.searchSkills(q, 20); setLocalHits(r.local); setRemote(r.remote); setRemoteAvailable(r.remote_available); setSearchNote(r.note || ""); }
    catch (e: any) { setError(e?.message || "搜索失败"); } finally { setSearching(false); }
  }, []);
  const installedCount = useMemo(() => items.filter((s) => s.installed).length, [items]);
  const partners = useMemo(() => [...customPartners, ...DEFAULT_PARTNERS], [customPartners]);
  const visiblePlugins = useMemo(() => PLUGINS.filter((p) => {
    const categoryMatch = category === "全部" || (category === "已添加" ? installedPlugins.includes(p.id) : p.category === category);
    const scopeMatch = scope === "all" || installedPlugins.includes(p.id);
    return categoryMatch && scopeMatch && (!query.trim() || `${p.title}${p.desc}${p.tags.join("")}`.toLowerCase().includes(query.trim().toLowerCase()));
  }), [category, installedPlugins, query, scope]);
  const visiblePartners = useMemo(() => partners.filter((p) => {
    const categoryMatch = category === "全部" || (category === "我的伙伴" ? p.custom : p.category === category);
    const scopeMatch = scope === "all" || addedPartners.includes(p.id);
    return categoryMatch && scopeMatch && (!query.trim() || `${p.title}${p.desc}${p.tags.join("")}`.toLowerCase().includes(query.trim().toLowerCase()));
  }), [addedPartners, category, partners, query, scope]);
  const connectors = useMemo(() => gwChannels.length > 0 ? gwChannels.map((c) => ({ id: c.id, label: c.label, icon: c.icon || "link", desc: c.desc, group: c.group || "连接器", bound: c.bound, enabled: c.enabled })) : CONNECTOR_FALLBACK.map((c) => ({ ...c, bound: false, enabled: true })), [gwChannels]);
  const visibleConnectors = useMemo(() => scope === "mine" ? connectors.filter((c) => c.bound) : connectors, [connectors, scope]);
  const localSkillItems = useMemo(() => items.filter((s) => (scope === "mine" ? s.installed : (s.installed || ["builtin", "user", "project"].includes(s.source))) && (category === "精选" || category === "全部" || !category || s.category === category) && (!query.trim() || `${s.name}${s.description}`.toLowerCase().includes(query.trim().toLowerCase()))), [category, items, query, scope]);

  const runSkill = async (name: string) => {
    setBusyName(name); setError(null);
    try { const r = await api.runSkill(name); const text = r.mode === "script" ? (r.error ? `错误：${r.error}` : r.output || "（无输出）") : r.instructions.slice(0, 1500) + (r.instructions.length > 1500 ? "\n…（已截断）" : ""); setRunOutput({ name, text }); onUseSkill(name); }
    catch (e: any) { setError(e?.message || "运行失败"); } finally { setBusyName(null); }
  };
  const installSkill = async (slug: string) => {
    setBusyName(slug); setError(null);
    try { const r = await api.installSkill(slug); if (!r.success) throw new Error(r.message || "安装失败"); setMessage({ ok: true, text: "技能已添加" }); await refresh(); }
    catch (e: any) { setError(e?.message || "安装失败"); } finally { setBusyName(null); }
  };
  const uninstallSkill = async (name: string) => { setBusyName(name); try { await api.uninstallSkill(name); setMessage({ ok: true, text: "技能已移除" }); await refresh(); } catch (e: any) { setError(e?.message || "移除失败"); } finally { setBusyName(null); } };
  const togglePlugin = (id: string, title: string) => { const next = installedPlugins.includes(id) ? installedPlugins.filter((x) => x !== id) : [...installedPlugins, id]; setInstalledPlugins(next); localStorage.setItem("entelechy_plugins_v1", JSON.stringify(next)); setMessage({ ok: true, text: next.includes(id) ? `${title} 已添加到能力中心` : `${title} 已移除` }); };
  const togglePartner = (id: string, title: string) => { const next = addedPartners.includes(id) ? addedPartners.filter((x) => x !== id) : [...addedPartners, id]; setAddedPartners(next); localStorage.setItem("entelechy_partners_v1", JSON.stringify(next)); setMessage({ ok: true, text: next.includes(id) ? `${title} 已加入我的伙伴` : `${title} 已移除` }); };
  const testConnector = async (id: string, label: string) => { setBusyName(id); try { const r = await api.testGateway(id); setMessage({ ok: !!r.ok, text: r.ok ? `${label} 连接正常` : (r.error || "连接测试失败") }); } catch (e: any) { setMessage({ ok: false, text: e?.message || "连接测试失败" }); } finally { setBusyName(null); } };
  const createPartner = () => { const title = createName.trim(); if (!title) return; const id = `custom_${Date.now()}`; const item: Partner = { id, icon: "robot", title, desc: createPrompt.trim() || "一个可以在工作任务中调用的专属伙伴", category: "我的伙伴", tags: ["自定义"], custom: true }; const next = [item, ...customPartners]; setCustomPartners(next); localStorage.setItem("entelechy_custom_partners_v1", JSON.stringify(next)); setAddedPartners((prev) => [...prev, id]); setCreateName(""); setCreatePrompt(""); setCreateOpen(false); setMessage({ ok: true, text: "伙伴已创建" }); };

  const hubTabs: [HubTab, string, string][] = [["skills", "sparkles", "技能"], ["plugins", "layers", "插件"], ["connectors", "link", "连接器"], ["partners", "robot", "工作伙伴"]];
  const activeCategories = hubTab === "skills" ? SKILL_CATEGORIES : hubTab === "partners" ? PARTNER_CATEGORIES : PLUGIN_CATEGORIES;
  const switchTab = (tab: HubTab) => { setHubTab(tab); setQuery(""); setCategory(tab === "skills" ? "精选" : "全部"); };

  return (
    <div className="capability-hub" onClick={onClose}>
      <div className="capability-hub__shell" onClick={(e) => e.stopPropagation()}>
        <header className="capability-hub__head">
          <div className="capability-hub__title"><Icon name="layers" size={19} /><div><span>能力中心</span><strong>技能、插件、连接器与工作伙伴</strong></div></div>
          <div className="capability-hub__head-actions"><label className="capability-hub__search"><Icon name="search" size={15} /><input value={query} onChange={(e) => { setQuery(e.target.value); if (hubTab === "skills" && skillTab === "market") doSearch(e.target.value); }} placeholder={hubTab === "skills" ? "搜索技能" : "搜索"} /></label><button type="button" className={`hub-head-btn${scope === "mine" ? " is-active" : ""}`} onClick={() => { setScope((s) => s === "all" ? "mine" : "all"); setSkillTab("local"); setQuery(""); }}><Icon name="briefcase" size={14} /> {scope === "mine" ? "全部能力" : "我的能力"}</button><button type="button" className="hub-head-btn hub-head-btn--icon" onClick={() => refresh()} disabled={loading} title="刷新能力状态"><Icon name="refresh" size={14} className={loading ? "spin" : ""} /></button>{hubTab === "partners" && <button type="button" className="hub-head-btn hub-head-btn--primary" onClick={() => setCreateOpen(true)}><Icon name="plus" size={14} /> 新建</button>}<button type="button" className="hub-head-btn hub-head-btn--close" onClick={onClose} title="返回"><Icon name="x" size={16} /></button></div>
        </header>
        <nav className="capability-hub__tabs" aria-label="能力类型">{hubTabs.map(([id, icon, label]) => <button type="button" key={id} className={hubTab === id ? "active" : ""} onClick={() => switchTab(id)}><Icon name={icon} size={15} />{label}</button>)}</nav>
        {hubTab !== "connectors" && <nav className="capability-hub__categories">{activeCategories.map((item) => <button type="button" key={item} className={category === item ? "active" : ""} onClick={() => setCategory(item)}>{item}</button>)}</nav>}
        {error && <div className="capability-hub__error"><Icon name="alert" size={14} />{error}</div>}
        {message && <div className={`capability-hub__toast ${message.ok ? "ok" : "err"}`}><Icon name={message.ok ? "check" : "alert"} size={14} />{message.text}</div>}
        <main className="capability-hub__body">
          <div className="capability-scope"><span className="capability-scope__dot" />{scope === "mine" ? "我的能力" : "能力目录"}<small>{scope === "mine" ? "已添加并可直接用于工作任务" : "选择一项能力，查看详情后立即启用"}</small></div>
          {hubTab === "skills" && <><div className="capability-hub__subtabs"><button type="button" className={skillTab === "local" ? "active" : ""} onClick={() => setSkillTab("local")}>我的技能 <span>{installedCount}</span></button><button type="button" className={skillTab === "market" ? "active" : ""} onClick={() => setSkillTab("market")}>探索市场</button></div>{loading && <div className="capability-hub__loading">加载能力中…</div>}{skillTab === "local" && !loading && <div className="capability-card-grid">{localSkillItems.map((s) => <div className="capability-card skill-capability" key={s.name} onClick={() => setDetail({ title: s.name, eyebrow: SOURCE_LABEL[s.source] || "技能", icon: "sparkles", desc: s.description || "暂无描述", tags: s.triggers.slice(0, 5), action: "运行技能", onAction: () => runSkill(s.name) })} role="button" tabIndex={0} onKeyDown={(e) => { if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); e.currentTarget.click(); } }}><div className="capability-card__icon"><Icon name="sparkles" size={19} /></div><div className="capability-card__main"><div className="capability-card__title"><strong>{s.name}</strong><span className={`capability-badge ${sourceClass(s.source)}`}>{SOURCE_LABEL[s.source] || s.source}</span></div><p>{s.description || "暂无描述"}</p><div className="capability-card__tags">{s.triggers.slice(0, 3).map((t) => <span key={t}>{t}</span>)}</div></div><div className="capability-card__actions"><button type="button" className="capability-add" onClick={(e) => { e.stopPropagation(); runSkill(s.name); }} disabled={busyName === s.name} title="运行技能"><Icon name="play" size={15} /></button>{s.installed && <button type="button" className="capability-more" onClick={(e) => { e.stopPropagation(); uninstallSkill(s.name); }} title="移除"><Icon name="trash" size={13} /></button>}</div></div>)}</div>}{skillTab === "local" && !loading && localSkillItems.length === 0 && <div className="capability-empty"><Icon name="sparkles" size={28} /><strong>{scope === "mine" ? "还没有已添加的能力" : "还没有本地技能"}</strong><p>切换到“探索市场”添加社区技能。</p></div>}{skillTab === "market" && <div className="capability-card-grid">{localHits.map((s) => <div className="capability-card" key={s.name}><div className="capability-card__icon"><Icon name="sparkles" size={19} /></div><div className="capability-card__main"><div className="capability-card__title"><strong>{s.name}</strong><span className="capability-badge">本地</span></div><p>{s.description}</p></div><button type="button" className="capability-add" onClick={() => runSkill(s.name)}><Icon name="play" size={15} /></button></div>)}{remote.map((s) => <div className="capability-card" key={s.slug}><div className="capability-card__icon capability-card__icon--blue"><Icon name="download" size={18} /></div><div className="capability-card__main"><div className="capability-card__title"><strong>{s.name}</strong><span className="capability-badge">{s.category || "社区技能"}</span></div><p>{s.description || "社区贡献的可复用技能"}</p><div className="capability-card__tags"><span>{s.author || "社区"}</span>{s.downloads > 0 && <span>{s.downloads} 下载</span>}</div></div><button type="button" className="capability-add" onClick={() => installSkill(s.slug)} disabled={busyName === s.slug} title="添加"><Icon name="plus" size={17} /></button></div>)}</div>}{skillTab === "market" && !searching && !remote.length && !localHits.length && <div className="capability-empty"><Icon name="search" size={28} /><strong>{remoteAvailable ? "搜索你需要的技能" : "技能市场暂时离线"}</strong><p>{searchNote || "输入关键词，发现更多可安装能力。"}</p></div>}</>}
          {hubTab === "plugins" && <><div className="capability-section-label">精选插件 <span>为工作任务提供可组合的专业能力</span></div><div className="capability-card-grid capability-card-grid--three">{visiblePlugins.map((p) => <div className="capability-card capability-card--vertical" key={p.id} onClick={() => setDetail({ title: p.title, eyebrow: "插件", icon: p.icon, desc: p.desc, tags: p.tags, action: installedPlugins.includes(p.id) ? "移除插件" : "添加插件", added: installedPlugins.includes(p.id), onAction: () => togglePlugin(p.id, p.title) })} role="button" tabIndex={0} onKeyDown={(e) => { if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); e.currentTarget.click(); } }}><div className="capability-card__icon"><Icon name={p.icon} size={20} /></div><div className="capability-card__main"><div className="capability-card__title"><strong>{p.title}</strong><span className="capability-badge">插件</span></div><p>{p.desc}</p><div className="capability-card__tags">{p.tags.map((tag) => <span key={tag}>{tag}</span>)}</div></div><button type="button" className={`capability-wide-action ${installedPlugins.includes(p.id) ? "is-added" : ""}`} onClick={(e) => { e.stopPropagation(); togglePlugin(p.id, p.title); }}>{installedPlugins.includes(p.id) ? <><Icon name="check" size={14} /> 已添加</> : <><Icon name="plus" size={14} /> 添加</>}</button></div>)}</div>{!visiblePlugins.length && <div className="capability-empty capability-empty--compact"><Icon name="layers" size={26} /><strong>还没有匹配的插件</strong><p>切换到“全部”查看可添加的专业能力。</p></div>}</>}
          {hubTab === "connectors" && <><div className="capability-section-label">可用连接器 <span>把 Entelechy 接入你每天使用的工具</span></div><div className="capability-card-grid capability-card-grid--three">{visibleConnectors.map((c) => <div className="capability-card capability-card--vertical" key={c.id} onClick={() => setDetail({ title: c.label, eyebrow: c.bound ? "已连接" : "连接器", icon: c.icon, desc: c.desc || "连接外部工具和消息渠道", tags: [c.group, c.enabled ? "可用" : "未启用"], action: c.bound ? "测试连接" : "去连接", added: c.bound, onAction: c.bound ? () => testConnector(c.id, c.label) : () => onOpenGateway?.() })} role="button" tabIndex={0} onKeyDown={(e) => { if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); e.currentTarget.click(); } }}><div className="capability-card__icon capability-card__icon--connector"><Icon name={c.icon} size={20} /></div><div className="capability-card__main"><div className="capability-card__title"><strong>{c.label}</strong><span className={`capability-badge ${c.bound ? "ok" : ""}`}>{c.bound ? "已连接" : "连接器"}</span></div><p>{c.desc || "连接外部工具和消息渠道"}</p><div className="capability-card__tags"><span>{c.group}</span>{c.enabled && <span>可用</span>}</div></div>{c.bound ? <button type="button" className="capability-wide-action is-added" onClick={(e) => { e.stopPropagation(); testConnector(c.id, c.label); }} disabled={busyName === c.id}><Icon name="check" size={14} /> 测试</button> : <button type="button" className="capability-wide-action" onClick={(e) => { e.stopPropagation(); onOpenGateway?.(); }}><Icon name="plus" size={14} /> 去连接</button>}</div>)}</div>{!visibleConnectors.length && <div className="capability-empty capability-empty--compact"><Icon name="link" size={26} /><strong>还没有已连接的工具</strong><p>切换到“全部能力”并去网关完成连接。</p></div>}</>}
          {hubTab === "partners" && <><div className="capability-section-label">工作伙伴 · 小队 <span>把常用角色添加到你的工作空间</span></div><div className="capability-card-grid capability-card-grid--three">{visiblePartners.map((p) => <div className="capability-card capability-card--vertical capability-card--partner" key={p.id} onClick={() => setDetail({ title: p.title, eyebrow: p.custom ? "我的伙伴" : "工作伙伴", icon: p.icon, desc: p.desc, tags: p.tags, action: addedPartners.includes(p.id) ? "移除伙伴" : "添加伙伴", added: addedPartners.includes(p.id), onAction: () => { togglePartner(p.id, p.title); if (!addedPartners.includes(p.id)) onUseSkill(`伙伴：${p.title}`); } })} role="button" tabIndex={0} onKeyDown={(e) => { if (e.target === e.currentTarget && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); e.currentTarget.click(); } }}><div className="partner-avatar"><Icon name={p.icon} size={23} /></div><div className="capability-card__main"><div className="capability-card__title"><strong>{p.title}</strong>{p.custom && <span className="capability-badge ok">我的</span>}</div><p>{p.desc}</p><div className="capability-card__tags">{p.tags.map((tag) => <span key={tag}>{tag}</span>)}</div></div><button type="button" className={`capability-wide-action ${addedPartners.includes(p.id) ? "is-added" : ""}`} onClick={(e) => { e.stopPropagation(); togglePartner(p.id, p.title); if (!addedPartners.includes(p.id)) onUseSkill(`伙伴：${p.title}`); }}>{addedPartners.includes(p.id) ? <><Icon name="check" size={14} /> 已加入</> : <><Icon name="plus" size={14} /> 添加伙伴</>}</button></div>)}</div>{!visiblePartners.length && <div className="capability-empty capability-empty--compact"><Icon name="robot" size={26} /><strong>还没有匹配的工作伙伴</strong><p>切换到“全部”或创建一个专属伙伴。</p></div>}</>}
        </main>
        {runOutput && <div className="capability-runout"><div><Icon name="terminal" size={13} /> {runOutput.name} <button type="button" onClick={() => setRunOutput(null)}><Icon name="x" size={13} /></button></div><pre>{runOutput.text}</pre></div>}
      </div>
      {createOpen && <div className="partner-create-backdrop" onClick={(e) => { e.stopPropagation(); setCreateOpen(false); }}><div className="partner-create" onClick={(e) => e.stopPropagation()}><div className="partner-create__head"><strong>新建工作伙伴</strong><button type="button" onClick={() => setCreateOpen(false)}><Icon name="x" size={16} /></button></div><div className="partner-create__body"><input value={createName} onChange={(e) => setCreateName(e.target.value)} placeholder="伙伴名称，例如：项目助理" autoFocus /><textarea value={createPrompt} onChange={(e) => setCreatePrompt(e.target.value)} placeholder="描述这个伙伴擅长什么工作" rows={4} /></div><div className="partner-create__foot"><button type="button" className="btn" onClick={() => setCreateOpen(false)}>取消</button><button type="button" className="btn primary" disabled={!createName.trim()} onClick={createPartner}>创建伙伴</button></div></div></div>}
      {detail && <div className="capability-detail-backdrop" onClick={() => setDetail(null)}><section className="capability-detail" onClick={(e) => e.stopPropagation()}><div className="capability-detail__top"><div className="capability-detail__icon"><Icon name={detail.icon} size={24} /></div><button type="button" className="capability-detail__close" onClick={() => setDetail(null)} aria-label="关闭"><Icon name="x" size={17} /></button></div><span className="capability-detail__eyebrow">{detail.eyebrow}</span><h2>{detail.title}</h2><p>{detail.desc}</p><div className="capability-detail__tags">{detail.tags.map((tag) => <span key={tag}>{tag}</span>)}</div><div className="capability-detail__foot"><button type="button" className="btn" onClick={() => setDetail(null)}>稍后处理</button>{detail.action && <button type="button" className={`btn primary${detail.added ? " is-added" : ""}`} onClick={() => { detail.onAction?.(); setDetail(null); }}>{detail.action}</button>}</div></section></div>}
    </div>
  );
}
