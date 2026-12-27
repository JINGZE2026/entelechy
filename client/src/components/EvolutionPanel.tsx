// Memory center (self-evolution observability).
//
// Renders the previously-invisible evolution loop as a verifiable closed loop:
//   episodes (what the agent did) -> reflections (what went wrong + fix) -> skills (crystallised know-how)
// plus durable episodic memory. Data comes from GET /evolution and /memory/search.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import { projectLabel } from "../lib/projectLabel";
import { t, tf, localeTag, useLocale } from "../i18n/strings";
import { useEscape, useFocusTrap } from "../lib/focus";
import * as api from "../api";
import ConfirmDialog from "./ConfirmDialog";
import ExplicitMemoryPane from "./ExplicitMemoryPane";
import type {
  EvolutionEpisode,
  EvolutionOverview,
  EvolutionReflection,
  EvolutionSkill,
  MemoryEpisode,
} from "../api";

interface Props {
  onClose: () => void;
}

type Tab = "episodes" | "reflections" | "skills" | "memory";
type StatusFilter = "all" | "success" | "failure";
type EditKind = "episode" | "memory" | "reflection" | "skill";

const PAGE_SIZE = 20;
const MEMORY_PAGE = 10;
const PINS_KEY = "entelechy_evo_pins_v1";

type Pins = Record<"episodes" | "reflections" | "skills" | "memory", string[]>;

function readPins(): Pins {
  try {
    const raw = JSON.parse(localStorage.getItem(PINS_KEY) || "{}");
    return {
      episodes: Array.isArray(raw.episodes) ? raw.episodes.map(String) : [],
      reflections: Array.isArray(raw.reflections) ? raw.reflections.map(String) : [],
      skills: Array.isArray(raw.skills) ? raw.skills.map(String) : [],
      memory: Array.isArray(raw.memory) ? raw.memory.map(String) : [],
    };
  } catch {
    return { episodes: [], reflections: [], skills: [], memory: [] };
  }
}

function fmtDate(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso.includes("T") || iso.includes(" ") ? iso.replace(" ", "T") : iso);
  if (!Number.isNaN(d.getTime()) && (iso.includes("T") || iso.includes(" "))) {
    return d.toLocaleString(localeTag(), { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
  }
  return iso.slice(0, 19);
}

function downloadJson(name: string, payload: unknown): void {
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function StatCard({ label, value, tone }: { label: string; value: string; tone?: string }) {
  return (
    <div className={`evo-stat ${tone || ""}`}>
      <div className="evo-stat__value">{value}</div>
      <div className="evo-stat__label">{label}</div>
    </div>
  );
}

function CollapsibleText({ text, limit = 180, className }: { text: string; limit?: number; className?: string }) {
  const [open, setOpen] = useState(false);
  const long = text.length > limit;
  return (
    <div className={className}>
      {open || !long ? text : `${text.slice(0, limit)}…`}
      {long && (
        <button type="button" className="evo-expand" onClick={() => setOpen((v) => !v)}>
          {open ? t("evo.memory.collapse") : t("evo.memory.expand")}
        </button>
      )}
    </div>
  );
}

function EmptyHint({ icon, title, hint }: { icon: string; title: string; hint: string }) {
  return (
    <div className="auto-empty">
      <Icon name={icon} size={30} />
      <p>{title}</p>
      <p className="muted">{hint}</p>
    </div>
  );
}

function LoadMore({ shown, total, onMore }: { shown: number; total: number; onMore: () => void }) {
  if (total <= shown) return null;
  return (
    <div className="evo-more">
      <span>{tf("evo.list.showing", { shown, total })}</span>
      <button type="button" className="btn" onClick={onMore}>{tf("evo.list.loadMore", { count: total - shown })}</button>
    </div>
  );
}

export default function EvolutionPanel({ onClose }: Props) {
  useLocale();
  const panelRef = useRef<HTMLDivElement>(null);
  useFocusTrap(panelRef);
  const [data, setData] = useState<EvolutionOverview | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>("episodes");
  const [memoryQuery, setMemoryQuery] = useState("");
  const [memoryItems, setMemoryItems] = useState<MemoryEpisode[]>([]);
  const [memoryLoading, setMemoryLoading] = useState(false);
  const [memoryProject, setMemoryProject] = useState("");
  const [memoryTag, setMemoryTag] = useState("");
  const [semanticMemory, setSemanticMemory] = useState(true);
  const [includeArchived, setIncludeArchived] = useState(false);

  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState<StatusFilter>("all");
  const [limit, setLimit] = useState(PAGE_SIZE);
  const [memoryLimit, setMemoryLimit] = useState(MEMORY_PAGE);
  const [memorySubTab, setMemorySubTab] = useState<"episodes" | "explicit">("episodes");
  const [pins, setPins] = useState<Pins>(readPins);
  const [toast, setToast] = useState<{ ok: boolean; text: string } | null>(null);
  const [editing, setEditing] = useState<{
    kind: EditKind;
    id: string | number;
    title: string;
    fields: { key: string; label: string; value: string; multiline?: boolean }[];
  } | null>(null);
  const [confirm, setConfirm] = useState<{ title: string; description: string; confirmLabel: string; onConfirm: () => void } | null>(null);
  const editRef = useRef<HTMLDivElement>(null);
  useFocusTrap(editRef, Boolean(editing));
  useEscape(Boolean(editing), () => setEditing(null));

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 2600);
    return () => window.clearTimeout(timer);
  }, [toast]);

  useEffect(() => {
    setLimit(PAGE_SIZE);
  }, [tab, search, statusFilter]);

  const togglePin = (kind: keyof Pins, id: string | number) => {
    const key = String(id);
    setPins((prev) => {
      const list = prev[kind];
      const next = { ...prev, [kind]: list.includes(key) ? list.filter((x) => x !== key) : [...list, key] };
      try { localStorage.setItem(PINS_KEY, JSON.stringify(next)); } catch { /* storage disabled */ }
      return next;
    });
  };

  const sortPinned = useCallback(<T,>(items: T[], kind: keyof Pins, idOf: (item: T) => string | number): T[] => {
    const list = pins[kind];
    return [...items].sort((a, b) => {
      const ap = list.includes(String(idOf(a))) ? 1 : 0;
      const bp = list.includes(String(idOf(b))) ? 1 : 0;
      return bp - ap;
    });
  }, [pins]);

  const searchMemory = useCallback(async (query: string) => {
    setMemoryLoading(true);
    try {
      const result = await api.searchMemory(query, 60, { project: memoryProject, tag: memoryTag, semantic: semanticMemory, includeArchived });
      setMemoryItems(result.items || []);
    } catch {
      setMemoryItems([]);
    } finally {
      setMemoryLoading(false);
    }
  }, [memoryProject, memoryTag, semanticMemory, includeArchived]);

  const refresh = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const d = await api.getEvolution();
      setData(d);
    } catch (e: any) {
      setError(e?.message || t("evo.error"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  // Keep the latest query in a ref so switching to the memory tab searches with
  // the current input without re-running a request on every keystroke.
  const memoryQueryRef = useRef(memoryQuery);
  memoryQueryRef.current = memoryQuery;

  useEffect(() => {
    if (tab === "memory") void searchMemory(memoryQueryRef.current);
  }, [tab, searchMemory]);

  const stats = data?.stats;
  const successRate = stats && stats.success_rate != null ? `${Math.round(stats.success_rate * 100)}%` : "—";
  const tabLabel: Record<Tab, string> = {
    episodes: t("evo.tab.episodes"),
    reflections: t("evo.tab.reflections"),
    skills: t("evo.tab.skills"),
    memory: t("evo.tab.memory"),
  };

  const needle = search.trim().toLowerCase();
  const statusOk = useCallback((ok: boolean) => statusFilter === "all" || (statusFilter === "success" ? ok : !ok), [statusFilter]);

  const filteredEpisodes = useMemo(() => sortPinned((data?.episodes || []).filter((ep) =>
    statusOk(ep.success) && (!needle || `${ep.query} ${ep.response}`.toLowerCase().includes(needle))
  ), "episodes", (ep) => ep.id), [data?.episodes, needle, statusOk, sortPinned]);
  const filteredReflections = useMemo(() => sortPinned((data?.reflections || []).filter((rf) =>
    !needle || `${rf.failure_point} ${rf.root_cause} ${rf.strategy} ${rf.linked_skill || ""}`.toLowerCase().includes(needle)
  ), "reflections", (rf) => rf.id), [data?.reflections, needle, sortPinned]);
  const filteredSkills = useMemo(() => sortPinned((data?.skills || []).filter((sk) =>
    !needle || `${sk.name} ${sk.summary}`.toLowerCase().includes(needle)
  ), "skills", (sk) => sk.name), [data?.skills, needle, sortPinned]);
  const visibleMemory = useMemo(() => sortPinned(memoryItems, "memory", (item) => item.id), [memoryItems, sortPinned]);

  const activeTotal = tab === "episodes" ? filteredEpisodes.length : tab === "reflections" ? filteredReflections.length : tab === "skills" ? filteredSkills.length : visibleMemory.length;

  // ---- editing ----
  const openEditEpisode = (ep: EvolutionEpisode | MemoryEpisode) => setEditing({
    kind: tab === "memory" ? "memory" : "episode",
    id: ep.id,
    title: t("evo.episode.editTitle"),
    fields: [
      { key: "query", label: t("evo.episode.editQuery"), value: ep.query, multiline: true },
      { key: "response", label: t("evo.episode.editResponse"), value: ep.response, multiline: true },
    ],
  });
  const openEditReflection = (rf: EvolutionReflection) => setEditing({
    kind: "reflection",
    id: rf.id,
    title: t("evo.reflection.editTitle"),
    fields: [
      { key: "failure_point", label: t("evo.reflection.failurePoint"), value: rf.failure_point, multiline: true },
      { key: "root_cause", label: t("evo.reflection.rootCause"), value: rf.root_cause, multiline: true },
      { key: "strategy", label: t("evo.reflection.strategy"), value: rf.strategy, multiline: true },
    ],
  });
  const openEditSkill = (sk: EvolutionSkill) => setEditing({
    kind: "skill",
    id: sk.name,
    title: t("evo.skill.editTitle"),
    fields: [{ key: "summary", label: t("evo.skill.editTitle"), value: sk.summary, multiline: true }],
  });

  const saveEdit = async () => {
    if (!editing) return;
    const payload: Record<string, string> = {};
    for (const field of editing.fields) payload[field.key] = field.value.trim();
    try {
      if (editing.kind === "episode" || editing.kind === "memory") {
        await api.updateMemoryEpisode(Number(editing.id), { query: payload.query, response: payload.response });
        if (editing.kind === "memory") await searchMemory(memoryQueryRef.current);
        else await refresh();
      } else if (editing.kind === "reflection") {
        await api.updateEvolutionReflection(Number(editing.id), { failure_point: payload.failure_point, root_cause: payload.root_cause, strategy: payload.strategy });
        await refresh();
      } else {
        await api.updateEvolutionSkill(String(editing.id), payload.summary);
        await refresh();
      }
      setEditing(null);
      setToast({ ok: true, text: t("evo.saved") });
    } catch (e: any) {
      setToast({ ok: false, text: tf("evo.opFailed", { error: String(e?.message || e) }) });
    }
  };

  // ---- delete / archive ----
  const deleteEpisode = (id: number) => setConfirm({
    title: t("evo.episode.delete"),
    description: t("evo.episode.deleteConfirm"),
    confirmLabel: t("evo.episode.delete"),
    onConfirm: async () => {
      try { await api.deleteMemoryEpisode(id); await refresh(); setToast({ ok: true, text: t("evo.deleted") }); }
      catch (e: any) { setToast({ ok: false, text: tf("evo.opFailed", { error: String(e?.message || e) }) }); }
    },
  });
  const deleteMemory = (id: number) => setConfirm({
    title: t("evo.memory.delete"),
    description: t("evo.memory.deleteConfirm"),
    confirmLabel: t("evo.memory.delete"),
    onConfirm: async () => {
      try { await api.deleteMemoryEpisode(id); await searchMemory(memoryQueryRef.current); setToast({ ok: true, text: t("evo.memory.deletedToast") }); }
      catch (e: any) { setToast({ ok: false, text: tf("evo.opFailed", { error: String(e?.message || e) }) }); }
    },
  });
  const deleteReflection = (id: number) => setConfirm({
    title: t("evo.reflection.delete"),
    description: t("evo.reflection.deleteConfirm"),
    confirmLabel: t("evo.reflection.delete"),
    onConfirm: async () => {
      try { await api.deleteEvolutionReflection(id); await refresh(); setToast({ ok: true, text: t("evo.deleted") }); }
      catch (e: any) { setToast({ ok: false, text: tf("evo.opFailed", { error: String(e?.message || e) }) }); }
    },
  });
  const archiveSkill = (name: string) => setConfirm({
    title: t("evo.skill.archive"),
    description: tf("evo.skill.archiveConfirm", { name }),
    confirmLabel: t("evo.skill.archive"),
    onConfirm: async () => {
      try { await api.deleteEvolutionSkill(name); await refresh(); setToast({ ok: true, text: t("evo.deleted") }); }
      catch (e: any) { setToast({ ok: false, text: tf("evo.opFailed", { error: String(e?.message || e) }) }); }
    },
  });
  const archiveMemory = async (id: number) => {
    try {
      await api.updateMemoryEpisode(id, { archived: true });
      await searchMemory(memoryQueryRef.current);
      setToast({ ok: true, text: t("evo.memory.archivedToast") });
    } catch (e: any) {
      setToast({ ok: false, text: tf("evo.opFailed", { error: String(e?.message || e) }) });
    }
  };

  // ---- export ----
  const exportCurrent = () => {
    const stamp = new Date().toISOString().slice(0, 10);
    const payload = tab === "episodes" ? filteredEpisodes : tab === "reflections" ? filteredReflections : tab === "skills" ? filteredSkills : visibleMemory;
    const name = tab === "episodes" ? "episodes" : tab === "reflections" ? "reflections" : tab === "skills" ? "skills" : "memory";
    try {
      downloadJson(`entelechy-${name}-${stamp}.json`, payload);
      setToast({ ok: true, text: tf("evo.export.done", { count: payload.length }) });
    } catch (e: any) {
      setToast({ ok: false, text: tf("evo.export.failed", { error: String(e?.message || e) }) });
    }
  };
  const exportLabel = tab === "episodes" ? t("evo.export.episodes") : tab === "reflections" ? t("evo.export.reflections") : tab === "skills" ? t("evo.export.skills") : t("evo.export.memory");

  const pinnedBadge = (kind: keyof Pins, id: string | number) => (
    <button
      type="button"
      className={`evo-pin${pins[kind].includes(String(id)) ? " is-on" : ""}`}
      title={pins[kind].includes(String(id)) ? t("evo.pin.off") : t("evo.pin.on")}
      aria-label={pins[kind].includes(String(id)) ? t("evo.pin.off") : t("evo.pin.on")}
      aria-pressed={pins[kind].includes(String(id))}
      onClick={() => togglePin(kind, id)}
    >
      <Icon name="checkpoint" size={13} />
    </button>
  );

  return (
    <div className="settings-overlay" onClick={onClose}>
      <div
        className="settings-panel evo-panel"
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label={t("evo.aria")}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="settings-head">
          <div className="settings-title">
            <Icon name="brain" size={18} />
            <span>{t("evo.title")}</span>
            <span className="auto-count" title={t("evo.badge.episodesTip")} aria-label={tf("evo.badge.totalAria", { count: stats?.episodes ?? 0 })}>{stats?.episodes ?? 0}</span>
          </div>
          <div className="auto-head-ops">
            <button type="button" className="iconbtn" title={t("evo.refresh")} aria-label={t("evo.refresh")} onClick={refresh}>
              <Icon name="refresh" size={16} />
            </button>
            <button type="button" className="btn-ghost" title={t("evo.close")} aria-label={t("evo.close")} onClick={onClose}>
              <Icon name="x" size={16} />
            </button>
          </div>
        </div>

        {error && <div className="auto-error">{error}</div>}
        {toast && (
          <div className={`evo-toast${toast.ok ? " ok" : " err"}`} role="status">
            <Icon name={toast.ok ? "check" : "alert"} size={13} /> {toast.text}
          </div>
        )}

        <div className="settings-scroll">
          {loading && !data && <div className="muted">{t("evo.loading")}</div>}

          {data && (
            <>
              <div className="evo-stats">
                <StatCard label={t("evo.stat.episodes")} value={String(stats?.episodes ?? 0)} tone="ep" />
                <StatCard label={t("evo.stat.reflections")} value={String(stats?.reflections ?? 0)} tone="rf" />
                <StatCard label={t("evo.stat.skills")} value={String(stats?.skills ?? 0)} tone="sk" />
                <StatCard label={t("evo.stat.successRate")} value={successRate} tone="sr" />
              </div>

              <div className="evo-loop">
                <span className="evo-loop__node">{t("evo.loop.episodes")}</span>
                <Icon name="chevronRight" size={14} />
                <span className="evo-loop__node">{t("evo.loop.reflections")}</span>
                <Icon name="chevronRight" size={14} />
                <span className="evo-loop__node">{t("evo.loop.skills")}</span>
              </div>

              <div className="seg evo-tabs">
                {(["episodes", "reflections", "skills", "memory"] as Tab[]).map((tabId) => (
                  <button type="button"
                    key={tabId}
                    className={tab === tabId ? "active" : ""}
                    onClick={() => setTab(tabId)}
                  >
                    {tabLabel[tabId]}
                    <span className="evo-tab-count">
                      {tabId === "memory" ? visibleMemory.length : tabId === "episodes"
                        ? stats?.episodes ?? 0
                        : tabId === "reflections"
                        ? stats?.reflections ?? 0
                        : stats?.skills ?? 0}
                    </span>
                  </button>
                ))}
              </div>

              <div className="evo-toolbar">
                <div className="evo-toolbar__search">
                  <Icon name="search" size={13} />
                  <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder={t("evo.search.placeholder")} />
                </div>
                {(tab === "episodes" || tab === "memory") && (
                  <div className="evo-toolbar__filters" role="group">
                    {(["all", "success", "failure"] as StatusFilter[]).map((value) => (
                      <button type="button" key={value} className={statusFilter === value ? "active" : ""} onClick={() => setStatusFilter(value)}>
                        {value === "all" ? t("evo.filter.all") : value === "success" ? t("evo.filter.success") : t("evo.filter.failure")}
                      </button>
                    ))}
                  </div>
                )}
                <span className="evo-toolbar__count">{tf("evo.list.showing", { shown: Math.min(tab === "memory" ? memoryLimit : limit, activeTotal), total: activeTotal })}</span>
                <button type="button" className="btn evo-toolbar__export" onClick={exportCurrent}>
                  <Icon name="download" size={13} /> {exportLabel}
                </button>
              </div>

              {tab === "episodes" && (
                <>
                  {filteredEpisodes.length === 0 ? (
                    <EmptyHint icon="brain" title={needle || statusFilter !== "all" ? t("evo.empty.filtered.title") : t("evo.empty.episodes.title")} hint={needle || statusFilter !== "all" ? t("evo.empty.filtered.hint") : t("evo.empty.episodes.hint")} />
                  ) : (
                    <div className="evo-list">
                      {filteredEpisodes.slice(0, limit).map((ep) => (
                        <div key={ep.id} className="evo-card">
                          <div className="evo-card__head">
                            <span className={`evo-badge ${ep.success ? "ok" : "err"}`}>
                              {ep.success ? t("evo.episode.success") : t("evo.episode.failure")}
                            </span>
                            <span className="evo-card__id">#{ep.id}</span>
                            <span className="evo-card__date">{fmtDate(ep.created_at)}</span>
                            <span className="evo-card__ops">
                              {pinnedBadge("episodes", ep.id)}
                              <button type="button" className="evo-op" title={t("evo.episode.editTitle")} aria-label={t("evo.episode.editTitle")} onClick={() => openEditEpisode(ep)}><Icon name="penLine" size={13} /></button>
                              <button type="button" className="evo-op is-danger" title={t("evo.episode.delete")} aria-label={t("evo.episode.delete")} onClick={() => deleteEpisode(ep.id)}><Icon name="trash" size={13} /></button>
                            </span>
                          </div>
                          <div className="evo-card__q">{ep.query}</div>
                          {ep.response && <CollapsibleText className="evo-card__a" text={ep.response} />}
                        </div>
                      ))}
                      <LoadMore shown={limit} total={filteredEpisodes.length} onMore={() => setLimit((n) => n + PAGE_SIZE)} />
                    </div>
                  )}
                </>
              )}

              {tab === "reflections" && (
                <>
                  {filteredReflections.length === 0 ? (
                    <EmptyHint icon="sparkles" title={needle ? t("evo.empty.filtered.title") : t("evo.empty.reflections.title")} hint={needle ? t("evo.empty.filtered.hint") : t("evo.empty.reflections.hint")} />
                  ) : (
                    <div className="evo-list">
                      {filteredReflections.slice(0, limit).map((rf) => (
                        <div key={rf.id} className="evo-card">
                          <div className="evo-card__head">
                            <span className="evo-badge rf">{t("evo.reflection.badge")}</span>
                            <span className="evo-card__id">#{rf.id}</span>
                            {rf.linked_skill && <span className="evo-card__tag">↳ {rf.linked_skill}</span>}
                            <span className="evo-card__date">{fmtDate(rf.created_at)}</span>
                            <span className="evo-card__ops">
                              {pinnedBadge("reflections", rf.id)}
                              <button type="button" className="evo-op" title={t("evo.reflection.editTitle")} aria-label={t("evo.reflection.editTitle")} onClick={() => openEditReflection(rf)}><Icon name="penLine" size={13} /></button>
                              <button type="button" className="evo-op is-danger" title={t("evo.reflection.delete")} aria-label={t("evo.reflection.delete")} onClick={() => deleteReflection(rf.id)}><Icon name="trash" size={13} /></button>
                            </span>
                          </div>
                          <div className="evo-field"><span className="evo-field__k">{t("evo.reflection.failurePoint")}</span>{rf.failure_point}</div>
                          <div className="evo-field"><span className="evo-field__k">{t("evo.reflection.rootCause")}</span>{rf.root_cause}</div>
                          <div className="evo-field"><span className="evo-field__k">{t("evo.reflection.strategy")}</span>{rf.strategy}</div>
                        </div>
                      ))}
                      <LoadMore shown={limit} total={filteredReflections.length} onMore={() => setLimit((n) => n + PAGE_SIZE)} />
                    </div>
                  )}
                </>
              )}

              {tab === "skills" && (
                <>
                  {filteredSkills.length === 0 ? (
                    <EmptyHint icon="puzzle" title={needle ? t("evo.empty.filtered.title") : t("evo.empty.skills.title")} hint={needle ? t("evo.empty.filtered.hint") : t("evo.empty.skills.hint")} />
                  ) : (
                    <div className="evo-list">
                      {filteredSkills.slice(0, limit).map((sk) => (
                        <div key={sk.name} className="evo-card">
                          <div className="evo-card__head">
                            <span className="evo-badge sk">{t("evo.skill.badge")}</span>
                            <span className="evo-card__title">{sk.name}</span>
                            <span className="evo-card__tag">v{sk.version}</span>
                            <span className="evo-card__date">{sk.created_at}</span>
                            <span className="evo-card__ops">
                              {pinnedBadge("skills", sk.name)}
                              <button type="button" className="evo-op" title={t("evo.skill.editTitle")} aria-label={t("evo.skill.editTitle")} onClick={() => openEditSkill(sk)}><Icon name="penLine" size={13} /></button>
                              <button type="button" className="evo-op is-danger" title={t("evo.skill.archive")} aria-label={t("evo.skill.archive")} onClick={() => archiveSkill(sk.name)}><Icon name="archive" size={13} /></button>
                            </span>
                          </div>
                          <div className="evo-card__a">{sk.summary}</div>
                          <div className="evo-card__meta">
                            <span className="chip">{tf("evo.skill.uses", { count: String(sk.use_count) })}</span>
                            <span className={`chip ${sk.success_rate >= 0.8 ? "ok" : sk.success_rate < 0.5 ? "err" : ""}`}>
                              {tf("evo.skill.successRate", { rate: String(Math.round(sk.success_rate * 100)) })}
                            </span>
                          </div>
                        </div>
                      ))}
                      <LoadMore shown={limit} total={filteredSkills.length} onMore={() => setLimit((n) => n + PAGE_SIZE)} />
                    </div>
                  )}
                </>
              )}

              {tab === "memory" && (
                <div className="memory-center">
                  <div className="memory-center__subtabs" role="tablist" aria-label={t("evo.tab.memory")}>
                    <button type="button" role="tab" aria-selected={memorySubTab === "episodes"} className={memorySubTab === "episodes" ? "active" : ""} onClick={() => setMemorySubTab("episodes")}>{t("evo.memory.subtab.episodes")}</button>
                    <button type="button" role="tab" aria-selected={memorySubTab === "explicit"} className={memorySubTab === "explicit" ? "active" : ""} onClick={() => setMemorySubTab("explicit")}>{t("evo.memory.subtab.explicit")}</button>
                  </div>
                  {memorySubTab === "explicit" ? (
                    <ExplicitMemoryPane onToast={(ok, text) => setToast({ ok, text })} />
                  ) : (
                  <>
                  <div className="memory-center__search">
                    <Icon name="search" size={14} />
                    <input value={memoryQuery} onChange={(e) => setMemoryQuery(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") void searchMemory(memoryQuery); }} placeholder={t("evo.memory.searchPlaceholder")} />
                    <button type="button" onClick={() => void searchMemory(memoryQuery)} disabled={memoryLoading}>{memoryLoading ? t("evo.memory.searching") : t("evo.memory.search")}</button>
                  </div>
                  <div className="memory-center__filters">
                    <input value={memoryProject} onChange={(e) => setMemoryProject(e.target.value)} placeholder={t("evo.memory.project")} />
                    <input value={memoryTag} onChange={(e) => setMemoryTag(e.target.value)} placeholder={t("evo.memory.tag")} />
                    <label><input type="checkbox" checked={semanticMemory} onChange={(e) => setSemanticMemory(e.target.checked)} /> {t("evo.memory.semantic")}</label>
                    <label><input type="checkbox" checked={includeArchived} onChange={(e) => setIncludeArchived(e.target.checked)} /> {t("evo.memory.includeArchived")}</label>
                  </div>
                  <div className="memory-center__hint">
                    {semanticMemory ? t("evo.memory.hint.semantic") : t("evo.memory.hint.fts")} · {t("evo.memory.hint.filters")} · {tf("evo.memory.count", { count: visibleMemory.length })}
                  </div>
                  <div className="memory-center__list">
                    {visibleMemory.slice(0, memoryLimit).map((item) => (
                      <article className="memory-card" key={item.id}>
                        <div className="memory-card__head">
                          <span className={`evo-badge ${item.success ? "ok" : "err"}`}>{item.success ? t("evo.memory.success") : t("evo.memory.failure")}</span>
                          {item.archived && <span className="evo-badge">{t("evo.memory.archived")}</span>}
                          <span className="memory-card__id">#{item.id}</span>
                          <span className="memory-card__date">{fmtDate(item.created_at)}</span>
                          <span className="evo-card__ops">
                            {pinnedBadge("memory", item.id)}
                            <button className="memory-card__action" type="button" onClick={() => openEditEpisode(item)} title={t("evo.memory.editTitle")}>{t("evo.memory.edit")}</button>
                            <button className="memory-card__action" type="button" onClick={() => void archiveMemory(item.id)} title={t("evo.memory.archiveTitle")}>{t("evo.memory.archive")}</button>
                            <button className="memory-card__action is-danger" type="button" onClick={() => deleteMemory(item.id)} title={t("evo.memory.delete")}>{t("evo.memory.delete")}</button>
                          </span>
                        </div>
                        <div className="memory-card__query">{item.query}</div>
                        <div className="memory-card__tags"><span>{projectLabel(item.project)}</span>{(item.tags || []).map((tag) => <span key={tag}>#{tag}</span>)}</div>
                        <CollapsibleText className="memory-card__response" text={item.response || t("evo.memory.noResponse")} />
                        {item.score > 0 && <div className="memory-card__score">{tf("evo.memory.relevance", { score: item.score.toFixed(3) })}</div>}
                      </article>
                    ))}
                    {!visibleMemory.length && !memoryLoading && (
                      <EmptyHint icon="db" title={memoryQuery || memoryProject || memoryTag ? t("evo.memory.noMatch") : t("evo.memory.emptyTitle")} hint={t("evo.memory.emptyHint")} />
                    )}
                    {visibleMemory.length > memoryLimit && (
                      <div className="evo-more">
                        <span>{tf("evo.memory.showing", { shown: memoryLimit, total: visibleMemory.length })}</span>
                        <button type="button" className="btn" onClick={() => setMemoryLimit((n) => n + MEMORY_PAGE)}>{tf("evo.memory.loadMore", { count: visibleMemory.length - memoryLimit })}</button>
                      </div>
                    )}
                  </div>
                  </>
                  )}
                </div>
              )}
            </>
          )}
        </div>
      </div>

      {editing && (
        <div className="evo-edit-backdrop" onClick={(e) => { e.stopPropagation(); setEditing(null); }}>
          <div className="evo-edit" ref={editRef} role="dialog" aria-modal="true" aria-labelledby="evo-edit-title" onClick={(e) => e.stopPropagation()}>
            <div className="evo-edit__head">
              <strong id="evo-edit-title">{editing.title}</strong>
              <button type="button" className="iconbtn" onClick={() => setEditing(null)} aria-label={t("evo.cancel")}><Icon name="x" size={14} /></button>
            </div>
            <div className="evo-edit__body">
              {editing.fields.map((field) => (
                <label className="evo-edit__field" key={field.key}>
                  <span>{field.label}</span>
                  <textarea
                    value={field.value}
                    rows={field.multiline ? 4 : 1}
                    onChange={(e) => {
                      const value = e.target.value;
                      setEditing((cur) => cur ? { ...cur, fields: cur.fields.map((f) => (f.key === field.key ? { ...f, value } : f)) } : cur);
                    }}
                  />
                </label>
              ))}
            </div>
            <div className="evo-edit__foot">
              <button type="button" className="btn" onClick={() => setEditing(null)}>{t("evo.cancel")}</button>
              <button type="button" className="btn primary" onClick={() => void saveEdit()}>{t("evo.save")}</button>
            </div>
          </div>
        </div>
      )}

      <div onClick={(e) => e.stopPropagation()}>
        <ConfirmDialog
          open={Boolean(confirm)}
          title={confirm?.title || t("evo.confirm.title")}
          description={confirm?.description || ""}
          confirmLabel={confirm?.confirmLabel || t("evo.save")}
          cancelLabel={t("evo.cancel")}
          tone="danger"
          onConfirm={() => { const action = confirm?.onConfirm; setConfirm(null); void action?.(); }}
          onCancel={() => setConfirm(null)}
        />
      </div>
    </div>
  );
}
