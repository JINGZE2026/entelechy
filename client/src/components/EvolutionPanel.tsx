// Self-evolution observability view (task D).
//
// Renders the previously-invisible evolution loop as a verifiable closed loop:
//   episodes (what the agent did) -> reflections (what went wrong + fix) -> skills (crystallised know-how).
// Data comes from GET /evolution which reads the real EpisodicStore + SkillMemory.
import { useCallback, useEffect, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import { t, tf, useLocale } from "../i18n/strings";
import * as api from "../api";
import { useFocusTrap } from "../lib/focus";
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

function fmtDate(iso?: string | null): string {
  if (!iso) return "—";
  const s = iso.replace("T", " ").replace(/\.\d+[+-]\d+$/, "").replace(/\+00:00$/, "");
  return s.slice(0, 19);
}

function StatCard({ label, value, tone }: { label: string; value: string; tone?: string }) {
  return (
    <div className={`evo-stat ${tone || ""}`}>
      <div className="evo-stat__value">{value}</div>
      <div className="evo-stat__label">{label}</div>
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

  const searchMemory = useCallback(async (query: string) => {
    setMemoryLoading(true);
    try {
      const result = await api.searchMemory(query, 40, { project: memoryProject, tag: memoryTag, semantic: semanticMemory });
      setMemoryItems(result.items || []);
    } catch {
      setMemoryItems([]);
    } finally {
      setMemoryLoading(false);
    }
  }, [memoryProject, memoryTag, semanticMemory]);

  const archiveMemory = useCallback(async (id: number) => {
    await api.updateMemoryEpisode(id, { archived: true });
    await searchMemory(memoryQuery);
  }, [memoryQuery, searchMemory]);

  const editMemory = useCallback(async (item: MemoryEpisode) => {
    const next = window.prompt(t("evo.memory.editTitle"), item.response);
    if (next == null || !next.trim() || next === item.response) return;
    await api.updateMemoryEpisode(item.id, { response: next.trim() });
    await searchMemory(memoryQuery);
  }, [memoryQuery, searchMemory]);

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
  const successRate =
    stats && stats.success_rate != null ? `${Math.round(stats.success_rate * 100)}%` : "—";
  const tabLabel: Record<Tab, string> = {
    episodes: t("evo.tab.episodes"),
    reflections: t("evo.tab.reflections"),
    skills: t("evo.tab.skills"),
    memory: t("evo.tab.memory"),
  };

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
            <span style={{ marginLeft: 8 }}>{t("evo.title")}</span>
            <span className="auto-count">{stats?.episodes ?? 0}</span>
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
                      {tabId === "memory" ? memoryItems.length : tabId === "episodes"
                        ? stats?.episodes ?? 0
                        : tabId === "reflections"
                        ? stats?.reflections ?? 0
                        : stats?.skills ?? 0}
                    </span>
                  </button>
                ))}
              </div>

              {tab === "episodes" && <EpisodeList items={data.episodes} />}
              {tab === "reflections" && <ReflectionList items={data.reflections} />}
              {tab === "skills" && <SkillList items={data.skills} />}
              {tab === "memory" && (
                <MemoryList query={memoryQuery} setQuery={setMemoryQuery} project={memoryProject} setProject={setMemoryProject} tag={memoryTag} setTag={setMemoryTag} semantic={semanticMemory} setSemantic={setSemanticMemory} items={memoryItems} loading={memoryLoading} onSearch={() => void searchMemory(memoryQuery)} onArchive={(id) => void archiveMemory(id)} onEdit={(item) => void editMemory(item)} />
              )}

              {data.episodes.length === 0 && tab === "episodes" && (
                <EmptyHint icon="brain" title={t("evo.empty.episodes.title")} hint={t("evo.empty.episodes.hint")} />
              )}
              {data.reflections.length === 0 && tab === "reflections" && (
                <EmptyHint icon="sparkles" title={t("evo.empty.reflections.title")} hint={t("evo.empty.reflections.hint")} />
              )}
              {data.skills.length === 0 && tab === "skills" && (
                <EmptyHint icon="puzzle" title={t("evo.empty.skills.title")} hint={t("evo.empty.skills.hint")} />
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}

function EpisodeList({ items }: { items: EvolutionEpisode[] }) {
  return (
    <div className="evo-list">
      {items.map((ep) => (
        <div key={ep.id} className="evo-card">
          <div className="evo-card__head">
            <span className={`evo-badge ${ep.success ? "ok" : "err"}`}>
              {ep.success ? t("evo.episode.success") : t("evo.episode.failure")}
            </span>
            <span className="evo-card__id">#{ep.id}</span>
            <span className="evo-card__date">{fmtDate(ep.created_at)}</span>
          </div>
          <div className="evo-card__q">{ep.query}</div>
          {ep.response && <div className="evo-card__a">{ep.response}</div>}
        </div>
      ))}
    </div>
  );
}

function ReflectionList({ items }: { items: EvolutionReflection[] }) {
  return (
    <div className="evo-list">
      {items.map((rf) => (
        <div key={rf.id} className="evo-card">
          <div className="evo-card__head">
            <span className="evo-badge rf">{t("evo.reflection.badge")}</span>
            <span className="evo-card__id">#{rf.id}</span>
            {rf.linked_skill && <span className="evo-card__tag">↳ {rf.linked_skill}</span>}
            <span className="evo-card__date">{fmtDate(rf.created_at)}</span>
          </div>
          <div className="evo-field"><span className="evo-field__k">{t("evo.reflection.failurePoint")}</span>{rf.failure_point}</div>
          <div className="evo-field"><span className="evo-field__k">{t("evo.reflection.rootCause")}</span>{rf.root_cause}</div>
          <div className="evo-field"><span className="evo-field__k">{t("evo.reflection.strategy")}</span>{rf.strategy}</div>
        </div>
      ))}
    </div>
  );
}

function SkillList({ items }: { items: EvolutionSkill[] }) {
  return (
    <div className="evo-list">
      {items.map((sk) => (
        <div key={sk.name} className="evo-card">
          <div className="evo-card__head">
            <span className="evo-badge sk">{t("evo.skill.badge")}</span>
            <span className="evo-card__title">{sk.name}</span>
            <span className="evo-card__tag">v{sk.version}</span>
            <span className="evo-card__date">{sk.created_at}</span>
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
    </div>
  );
}

function MemoryList({
  query,
  setQuery,
  items,
  loading,
  onSearch,
  onArchive,
  onEdit,
  project,
  setProject,
  tag,
  setTag,
  semantic,
  setSemantic,
}: {
  query: string;
  setQuery: (value: string) => void;
  items: MemoryEpisode[];
  loading: boolean;
  onSearch: () => void;
  onArchive: (id: number) => void;
  onEdit: (item: MemoryEpisode) => void;
  project: string;
  setProject: (value: string) => void;
  tag: string;
  setTag: (value: string) => void;
  semantic: boolean;
  setSemantic: (value: boolean) => void;
}) {
  return (
    <div className="memory-center">
      <div className="memory-center__search">
        <Icon name="search" size={14} />
        <input value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") onSearch(); }} placeholder={t("evo.memory.searchPlaceholder")} />
        <button type="button" onClick={onSearch} disabled={loading}>{loading ? t("evo.memory.searching") : t("evo.memory.search")}</button>
      </div>
      <div className="memory-center__filters">
        <input value={project} onChange={(e) => setProject(e.target.value)} placeholder={t("evo.memory.project")} />
        <input value={tag} onChange={(e) => setTag(e.target.value)} placeholder={t("evo.memory.tag")} />
        <label><input type="checkbox" checked={semantic} onChange={(e) => setSemantic(e.target.checked)} /> {t("evo.memory.semantic")}</label>
      </div>
      <div className="memory-center__hint">
        {semantic ? t("evo.memory.hint.semantic") : t("evo.memory.hint.fts")} · {t("evo.memory.hint.filters")}
      </div>
      <div className="memory-center__list">
        {items.map((item) => (
          <article className="memory-card" key={item.id}>
            <div className="memory-card__head">
              <span className={`evo-badge ${item.success ? "ok" : "err"}`}>{item.success ? t("evo.memory.success") : t("evo.memory.failure")}</span>
              <span className="memory-card__id">#{item.id}</span>
              <span className="memory-card__date">{fmtDate(item.created_at)}</span>
              <button className="memory-card__action" type="button" onClick={() => onEdit(item)} title={t("evo.memory.editTitle")}>{t("evo.memory.edit")}</button>
              <button className="memory-card__action" type="button" onClick={() => onArchive(item.id)} title={t("evo.memory.archiveTitle")}>{t("evo.memory.archive")}</button>
            </div>
            <div className="memory-card__query">{item.query}</div>
            <div className="memory-card__tags"><span>{item.project || "default"}</span>{(item.tags || []).map((tag) => <span key={tag}>#{tag}</span>)}</div>
            <div className="memory-card__response">{item.response || t("evo.memory.noResponse")}</div>
            {item.score > 0 && <div className="memory-card__score">{tf("evo.memory.relevance", { score: item.score.toFixed(3) })}</div>}
          </article>
        ))}
        {!items.length && !loading && <EmptyHint icon="db" title={t("evo.memory.emptyTitle")} hint={t("evo.memory.emptyHint")} />}
      </div>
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
