// Self-evolution observability view (task D).
//
// Renders the previously-invisible evolution loop as a verifiable closed loop:
//   episodes (what the agent did) -> reflections (what went wrong + fix) -> skills (crystallised know-how).
// Data comes from GET /evolution which reads the real EpisodicStore + SkillMemory.
import { useCallback, useEffect, useRef, useState } from "react";
import { Icon } from "../lib/icons";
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
    const next = window.prompt("编辑经验内容", item.response);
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
      setError(e?.message || "加载失败");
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

  return (
    <div className="settings-overlay" onClick={onClose}>
      <div
        className="settings-panel evo-panel"
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label="自进化观测台"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="settings-head">
          <div className="settings-title">
            <Icon name="brain" size={18} />
            <span style={{ marginLeft: 8 }}>自进化观测台</span>
            <span className="auto-count">{stats?.episodes ?? 0}</span>
          </div>
          <div className="auto-head-ops">
            <button type="button" className="iconbtn" title="刷新" onClick={refresh}>
              <Icon name="refresh" size={16} />
            </button>
            <button type="button" className="btn-ghost" title="关闭" onClick={onClose}>
              <Icon name="x" size={16} />
            </button>
          </div>
        </div>

        {error && <div className="auto-error">{error}</div>}

        <div className="settings-scroll">
          {loading && !data && <div className="muted">加载中…</div>}

          {data && (
            <>
              {/* Stat strip — the loop's vital signs */}
              <div className="evo-stats">
                <StatCard label="经验条目" value={String(stats?.episodes ?? 0)} tone="ep" />
                <StatCard label="反思记录" value={String(stats?.reflections ?? 0)} tone="rf" />
                <StatCard label="技能结晶" value={String(stats?.skills ?? 0)} tone="sk" />
                <StatCard label="成功率" value={successRate} tone="sr" />
              </div>

              <div className="evo-loop">
                <span className="evo-loop__node">经验</span>
                <Icon name="chevronRight" size={14} />
                <span className="evo-loop__node">反思</span>
                <Icon name="chevronRight" size={14} />
                <span className="evo-loop__node">技能</span>
              </div>

              {/* Tabs */}
              <div className="seg evo-tabs">
                {(["episodes", "reflections", "skills", "memory"] as Tab[]).map((t) => (
                  <button type="button"
                    key={t}
                    className={tab === t ? "active" : ""}
                    onClick={() => setTab(t)}
                  >
                      {t === "episodes" ? "经验" : t === "reflections" ? "反思" : t === "skills" ? "技能" : "记忆"}
                    <span className="evo-tab-count">
                      {t === "memory" ? memoryItems.length : t === "episodes"
                        ? stats?.episodes ?? 0
                        : t === "reflections"
                        ? stats?.reflections ?? 0
                        : stats?.skills ?? 0}
                    </span>
                  </button>
                ))}
              </div>

              {tab === "episodes" && (
                <EpisodeList items={data.episodes} />
              )}
              {tab === "reflections" && (
                <ReflectionList items={data.reflections} />
              )}
              {tab === "skills" && (
                <SkillList items={data.skills} />
              )}
              {tab === "memory" && (
                <MemoryList query={memoryQuery} setQuery={setMemoryQuery} project={memoryProject} setProject={setMemoryProject} tag={memoryTag} setTag={setMemoryTag} semantic={semanticMemory} setSemantic={setSemanticMemory} items={memoryItems} loading={memoryLoading} onSearch={() => void searchMemory(memoryQuery)} onArchive={(id) => void archiveMemory(id)} onEdit={(item) => void editMemory(item)} />
              )}

              {data.episodes.length === 0 && tab === "episodes" && (
                <EmptyHint
                  icon="brain"
                  title="还没有经验记录"
                  hint="运行任意任务后，智能体会自动把成功/失败的执行过程沉淀为经验条目，这里即可见。"
                />
              )}
              {data.reflections.length === 0 && tab === "reflections" && (
                <EmptyHint
                  icon="sparkles"
                  title="暂无反思记录"
                  hint="当某次任务失败时，自进化引擎会生成失败点 / 根因 / 改进策略，并沉淀为反模式。"
                />
              )}
              {data.skills.length === 0 && tab === "skills" && (
                <EmptyHint
                  icon="puzzle"
                  title="暂无技能结晶"
                  hint="从高质量任务中提炼出的可复用技能（如 web_search）会出现在这里。"
                />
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
              {ep.success ? "成功" : "失败"}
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
            <span className="evo-badge rf">反思</span>
            <span className="evo-card__id">#{rf.id}</span>
            {rf.linked_skill && <span className="evo-card__tag">↳ {rf.linked_skill}</span>}
            <span className="evo-card__date">{fmtDate(rf.created_at)}</span>
          </div>
          <div className="evo-field"><span className="evo-field__k">失败点</span>{rf.failure_point}</div>
          <div className="evo-field"><span className="evo-field__k">根因</span>{rf.root_cause}</div>
          <div className="evo-field"><span className="evo-field__k">策略</span>{rf.strategy}</div>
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
            <span className="evo-badge sk">技能</span>
            <span className="evo-card__title">{sk.name}</span>
            <span className="evo-card__tag">v{sk.version}</span>
            <span className="evo-card__date">{sk.created_at}</span>
          </div>
          <div className="evo-card__a">{sk.summary}</div>
          <div className="evo-card__meta">
            <span className="chip">使用 {sk.use_count} 次</span>
            <span className={`chip ${sk.success_rate >= 0.8 ? "ok" : sk.success_rate < 0.5 ? "err" : ""}`}>
              成功率 {Math.round(sk.success_rate * 100)}%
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
        <input value={query} onChange={(e) => setQuery(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") onSearch(); }} placeholder="搜索经验、任务或回答" />
        <button type="button" onClick={onSearch} disabled={loading}>{loading ? "检索中…" : "检索"}</button>
      </div>
      <div className="memory-center__filters">
        <input value={project} onChange={(e) => setProject(e.target.value)} placeholder="项目筛选" />
        <input value={tag} onChange={(e) => setTag(e.target.value)} placeholder="标签" />
        <label><input type="checkbox" checked={semantic} onChange={(e) => setSemantic(e.target.checked)} /> 语义检索</label>
      </div>
      <div className="memory-center__hint">{semantic ? "混合语义 + FTS5 检索" : "FTS5 关键词检索"} · 支持项目与标签筛选</div>
      <div className="memory-center__list">
        {items.map((item) => (
          <article className="memory-card" key={item.id}>
            <div className="memory-card__head">
              <span className={`evo-badge ${item.success ? "ok" : "err"}`}>{item.success ? "成功经验" : "失败经验"}</span>
              <span className="memory-card__id">#{item.id}</span>
              <span className="memory-card__date">{fmtDate(item.created_at)}</span>
              <button className="memory-card__action" type="button" onClick={() => onEdit(item)} title="编辑经验">编辑</button>
              <button className="memory-card__action" type="button" onClick={() => onArchive(item.id)} title="归档经验">归档</button>
            </div>
            <div className="memory-card__query">{item.query}</div>
            <div className="memory-card__tags"><span>{item.project || "default"}</span>{(item.tags || []).map((tag) => <span key={tag}>#{tag}</span>)}</div>
            <div className="memory-card__response">{item.response || "（无回复内容）"}</div>
            {item.score > 0 && <div className="memory-card__score">相关度 {item.score.toFixed(3)}</div>}
          </article>
        ))}
        {!items.length && !loading && <EmptyHint icon="db" title="暂无匹配记忆" hint="运行任务后，成功与失败经验会自动沉淀到这里。" />}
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
