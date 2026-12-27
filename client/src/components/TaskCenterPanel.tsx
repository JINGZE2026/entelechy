import { useCallback, useEffect, useMemo, useState, type CSSProperties } from "react";
import { Icon } from "../lib/icons";
import { t, tf, localeTag, useLocale } from "../i18n/strings";
import * as api from "../api";
import type { BackgroundTask, BackgroundTaskEvent, SessionItem } from "../types";

type Filter = "all" | "active" | BackgroundTask["state"];

const STATE_ICON: Record<BackgroundTask["state"], string> = {
  queued: "clock",
  running: "spinner",
  paused: "pause",
  succeeded: "check",
  failed: "alert",
  cancelled: "x",
};

function stateLabel(state: BackgroundTask["state"]): string {
  return t(`tasks.state.${state}` as "tasks.state.queued");
}

function normalizeTask(task: BackgroundTask): BackgroundTask {
  return {
    ...task,
    depends_on: task.depends_on || [],
    parent_task_id: task.parent_task_id ?? null,
    root_task_id: task.root_task_id ?? null,
    attempts: task.attempts || 0,
    max_retries: task.max_retries ?? 0,
    event_seq: task.event_seq || 0,
  };
}

interface TaskTreeRow {
  task: BackgroundTask;
  level: number;
  childCount: number;
  rootId: string;
}

/** Flatten tasks into a depth-first orchestration tree, keeping only rows
 * that match the active filter/query plus their ancestor chain. */
export function buildTaskTree(tasks: BackgroundTask[], matches: (task: BackgroundTask) => boolean): TaskTreeRow[] {
  const byId = new Map(tasks.map((task) => [task.id, task]));
  const children = new Map<string, BackgroundTask[]>();
  const roots: BackgroundTask[] = [];
  for (const task of tasks) {
    const parentId = task.parent_task_id;
    if (parentId && parentId !== task.id && byId.has(parentId)) {
      const list = children.get(parentId) || [];
      list.push(task);
      children.set(parentId, list);
    } else {
      roots.push(task);
    }
  }
  const included = new Set<string>();
  for (const task of tasks) {
    if (!matches(task)) continue;
    let cursor: BackgroundTask | undefined = task;
    let guard = 0;
    while (cursor && guard < 64) {
      if (included.has(cursor.id)) break;
      included.add(cursor.id);
      cursor = cursor.parent_task_id ? byId.get(cursor.parent_task_id) : undefined;
      guard += 1;
    }
  }
  const sortSiblings = (list: BackgroundTask[]) => list.filter((t) => included.has(t.id)).sort((a, b) => b.updated_at - a.updated_at);
  const orderedRoots = sortSiblings(roots);
  const out: TaskTreeRow[] = [];
  const visited = new Set<string>();
  const walk = (task: BackgroundTask, level: number, rootId: string) => {
    if (visited.has(task.id)) return;
    visited.add(task.id);
    const kids = sortSiblings(children.get(task.id) || []);
    out.push({ task, level, childCount: kids.length, rootId });
    for (const child of kids) walk(child, level + 1, rootId);
  };
  for (const root of orderedRoots) walk(root, 0, root.id);
  // Cycle-safe fallback: a task whose parent chain loops never appears in roots.
  for (const task of tasks) {
    if (!included.has(task.id) || visited.has(task.id)) continue;
    walk(task, 0, task.id);
  }
  return out;
}

function timeLabel(ts: number | string): string {
  if (!ts) return "—";
  const seconds = typeof ts === "number" ? ts : Date.parse(ts) / 1000;
  if (!seconds || Number.isNaN(seconds)) return "—";
  return new Date(seconds * 1000).toLocaleString(localeTag(), {
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  });
}

function actionLabel(task: BackgroundTask): string {
  if (task.state === "paused") return t("tasks.action.resume");
  if (task.state === "failed" || task.state === "cancelled") return t("tasks.action.retry");
  return t("tasks.action.pause");
}

export default function TaskCenterPanel({ onClose, sessions, onOpenSession }: { onClose: () => void; sessions: SessionItem[]; onOpenSession: (id: string) => void }) {
  useLocale();
  const [tasks, setTasks] = useState<BackgroundTask[]>([]);
  const [events, setEvents] = useState<Record<string, BackgroundTaskEvent[]>>({});
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [filter, setFilter] = useState<Filter>("all");
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState<Set<string>>(new Set());
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await api.listBackgroundTasks();
      setTasks(result.map(normalizeTask));
    } catch (err: any) {
      setError(String(err?.message || err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => void refresh(), 10000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const matches = (task: BackgroundTask) => {
      const stateOk = filter === "all" || (filter === "active" ? task.state === "queued" || task.state === "running" : task.state === filter);
      if (!stateOk) return false;
      return !needle || `${task.title} ${task.prompt} ${task.id}`.toLowerCase().includes(needle);
    };
    return buildTaskTree(tasks, matches);
  }, [tasks, filter, query]);

  const stats = useMemo(() => ({
    total: tasks.length,
    active: tasks.filter((task) => task.state === "running" || task.state === "queued").length,
    paused: tasks.filter((task) => task.state === "paused").length,
    failed: tasks.filter((task) => task.state === "failed").length,
  }), [tasks]);

  const markBusy = (id: string, value: boolean) => {
    setBusy((prev) => {
      const next = new Set(prev);
      value ? next.add(id) : next.delete(id);
      return next;
    });
  };

  const runAction = async (task: BackgroundTask) => {
    markBusy(task.id, true);
    try {
      let updated: BackgroundTask;
      if (task.state === "paused") updated = await api.resumeBackgroundTask(task.id);
      else if (task.state === "failed" || task.state === "cancelled") updated = await api.retryBackgroundTask(task.id);
      else updated = await api.pauseBackgroundTask(task.id);
      setTasks((prev) => prev.map((item) => item.id === task.id ? normalizeTask(updated) : item));
    } catch (err: any) {
      setError(tf("tasks.action.failed", { action: actionLabel(task), error: String(err?.message || err) }));
    } finally {
      markBusy(task.id, false);
    }
  };

  const cancel = async (task: BackgroundTask) => {
    markBusy(task.id, true);
    try {
      await api.cancelBackgroundTask(task.id);
      setTasks((prev) => prev.map((item) => item.id === task.id ? { ...item, state: "cancelled" } : item));
    } catch (err: any) {
      setError(tf("tasks.action.cancelFailed", { error: String(err?.message || err) }));
    } finally {
      markBusy(task.id, false);
    }
  };

  const bulkAction = async (kind: "pause" | "cancel") => {
    const targets = tasks.filter((task) => selected.has(task.id) && (kind === "cancel"
      ? !["succeeded", "failed", "cancelled"].includes(task.state)
      : task.state === "queued" || task.state === "running"));
    await Promise.allSettled(targets.map((task) => kind === "cancel" ? cancel(task) : api.pauseBackgroundTask(task.id)));
    setSelected(new Set());
    await refresh();
  };

  const toggleDetails = async (task: BackgroundTask) => {
    setExpanded((prev) => {
      const next = new Set(prev);
      next.has(task.id) ? next.delete(task.id) : next.add(task.id);
      return next;
    });
    if (!events[task.id]) {
      try {
        const detail = await api.getBackgroundTask(task.id);
        setEvents((prev) => ({ ...prev, [task.id]: detail.events }));
      } catch {
        setEvents((prev) => ({ ...prev, [task.id]: [] }));
      }
    }
  };

  const toggleSelected = (id: string) => {
    setSelected((prev) => {
      const next = new Set(prev);
      next.has(id) ? next.delete(id) : next.add(id);
      return next;
    });
  };

  return (
    <section className="task-center" aria-label={t("tasks.aria")}>
      <header className="task-center__head">
        <div>
          <div className="task-center__eyebrow"><Icon name="layers" size={14} /> {t("tasks.eyebrow")}</div>
          <h1>{t("tasks.title")}</h1>
          <p>{t("tasks.subtitle")}</p>
        </div>
        <div className="task-center__head-actions">
          <button type="button" className="iconbtn" onClick={() => void refresh()} disabled={loading} title={t("tasks.refresh")}>
            <Icon name="refresh" size={16} className={loading ? "spin" : ""} />
          </button>
          <button type="button" className="iconbtn" onClick={onClose} title={t("tasks.close")} aria-label={t("tasks.close")}><Icon name="x" size={16} /></button>
        </div>
      </header>

      <div className="task-center__stats">
        <button type="button" className={filter === "all" ? "is-active" : ""} onClick={() => setFilter("all")}><b>{stats.total}</b><span>{t("tasks.filter.all")}</span></button>
        <button type="button" className={filter === "active" ? "is-active" : ""} onClick={() => setFilter("active")}><b>{stats.active}</b><span>{t("tasks.filter.active")}</span></button>
        <button type="button" className={filter === "paused" ? "is-active" : ""} onClick={() => setFilter("paused")}><b>{stats.paused}</b><span>{t("tasks.filter.paused")}</span></button>
        <button type="button" className={filter === "failed" ? "is-active" : ""} onClick={() => setFilter("failed")}><b>{stats.failed}</b><span>{t("tasks.filter.failed")}</span></button>
      </div>

      <div className="task-center__toolbar">
        <label className="task-center__search"><Icon name="search" size={15} /><input value={query} onChange={(e) => setQuery(e.target.value)} placeholder={t("tasks.search.placeholder")} /></label>
        {selected.size > 0 && <div className="task-center__bulk"><span>{tf("tasks.selected", { count: String(selected.size) })}</span><button type="button" onClick={() => void bulkAction("pause")}><Icon name="pause" size={13} />{t("tasks.bulk.pause")}</button><button type="button" onClick={() => void bulkAction("cancel")}><Icon name="x" size={13} />{t("tasks.bulk.cancel")}</button></div>}
      </div>

      {error && <div className="task-center__error"><Icon name="alert" size={14} />{error}</div>}

      {sessions.length > 0 && (
        <div className="task-center__section">
          <h3 className="task-center__section-title">{t("tasks.recent")}</h3>
          <div className="task-center__recent-list">
            {sessions.slice(0, 5).map((s) => (
              <button type="button" key={s.id} className="task-center__recent-item" onClick={() => onOpenSession(s.id)}>
                <span className="task-center__recent-icon"><Icon name="message" size={16} /></span>
                <div className="task-center__recent-copy">
                  <strong>{s.title || t("tasks.unnamed")}</strong>
                  <span>{s.preview || s.project || "—"}</span>
                </div>
                <span className="task-center__recent-time">{timeLabel(s.updated_at)}</span>
              </button>
            ))}
          </div>
        </div>
      )}

      <div className="task-center__list">
        {visible.length === 0 && !loading && (
          <div className="task-center__empty">
            <div className="task-center__empty-icon"><Icon name="layers" size={32} /></div>
            <b>{t("tasks.empty.title")}</b>
            <span>{t("tasks.empty.desc")}</span>
            <div className="task-center__tips">
              <div className="task-center__tip"><Icon name="check" size={14} /><span><strong>{t("tasks.tip.data.title")}</strong>{t("tasks.tip.data.desc")}</span></div>
              <div className="task-center__tip"><Icon name="check" size={14} /><span><strong>{t("tasks.tip.code.title")}</strong>{t("tasks.tip.code.desc")}</span></div>
              <div className="task-center__tip"><Icon name="check" size={14} /><span><strong>{t("tasks.tip.content.title")}</strong>{t("tasks.tip.content.desc")}</span></div>
            </div>
            <div className="task-center__empty-hint">{t("tasks.empty.hint")}</div>
          </div>
        )}
        {visible.map(({ task, level, childCount, rootId }) => {
          const isBusy = busy.has(task.id);
          const isExpanded = expanded.has(task.id);
          const progress = task.progress == null ? null : Math.max(0, Math.min(100, task.progress));
          const label = stateLabel(task.state);
          const depth = Math.min(level, 8);
          return (
            <article
              className={`task-row task-row--${task.state}${depth > 0 ? " task-row--nested" : ""}${level > 0 && rootId !== task.id ? " task-row--branch" : ""}`}
              key={task.id}
              data-depth={depth}
              data-root-task={rootId}
              style={depth > 0 ? ({ "--task-depth": depth } as CSSProperties) : undefined}
            >
              <div className="task-row__main">
                {level > 0 && <span className="task-row__branch" aria-hidden="true">{level > 1 ? "└" : "├"}</span>}
                <input type="checkbox" checked={selected.has(task.id)} onChange={() => toggleSelected(task.id)} aria-label={tf("tasks.selectAria", { title: task.title })} />
                <button type="button" className="task-row__toggle" onClick={() => void toggleDetails(task)} aria-label={isExpanded ? t("tasks.collapse") : t("tasks.expand")}><Icon name={isExpanded ? "chevronDown" : "chevronRight"} size={15} /></button>
                <span className="task-row__icon"><Icon name={STATE_ICON[task.state]} size={16} /></span>
                <div className="task-row__copy">
                  <strong>{task.title}</strong>
                  <span>{task.prompt}</span>
                  <small>
                    {level > 0 ? `${tf("tasks.meta.depth", { depth: String(level) })} · ` : ""}{timeLabel(task.updated_at)} · {tf("tasks.meta.attempts", { attempts: String(task.attempts), total: String(task.max_retries + 1) })}
                    {childCount > 0 ? ` · ${tf("tasks.meta.children", { count: String(childCount) })}` : ""}
                    {task.depends_on.length ? ` · ${tf("tasks.meta.depends", { count: String(task.depends_on.length) })}` : ""}
                  </small>
                </div>
                <span className={`task-row__state task-row__state--${task.state}`}><Icon name={STATE_ICON[task.state]} size={12} />{label}</span>
                {progress != null && <span className="task-row__progress">{Math.round(progress)}%</span>}
                {(task.state === "queued" || task.state === "running" || task.state === "paused" || task.state === "failed" || task.state === "cancelled") && (
                  <button type="button" className="task-row__action" onClick={() => void runAction(task)} disabled={isBusy} title={actionLabel(task)}>
                    <Icon name={task.state === "paused" ? "play" : task.state === "failed" || task.state === "cancelled" ? "refresh" : "pause"} size={14} />
                    {isBusy ? t("tasks.processing") : actionLabel(task)}
                  </button>
                )}
                {(task.state === "queued" || task.state === "running" || task.state === "paused") && (
                  <button type="button" className="task-row__icon-action" onClick={() => void cancel(task)} disabled={isBusy} title={t("tasks.cancelTask")} aria-label={t("tasks.cancelTask")}>
                    <Icon name="x" size={15} />
                  </button>
                )}
              </div>
              {progress != null && <div className="task-row__bar"><span style={{ width: `${progress}%` }} /></div>}
              {isExpanded && (
                <div className="task-row__details">
                  <div className="task-row__detail-meta">
                    <code>{task.id}</code>
                    {task.parent_task_id && <span className="task-row__parent">{tf("tasks.detail.parent", { id: task.parent_task_id })}</span>}
                    {task.depends_on.length > 0 && <span className="task-row__deps">{tf("tasks.detail.depends", { ids: task.depends_on.join(", ") })}</span>}
                  </div>
                  {task.error && <div className="task-row__detail-error">{task.error}</div>}
                  <div className="task-row__events">
                    {(events[task.id] || []).slice(-12).map((event, index) => (
                      <div key={`${event.seq ?? index}`}>
                        <span>{event.type === "phase" ? tf("tasks.events.phase", { phase: event.phase || "—" }) : event.type}</span>
                        <em>{event.content || event.detail || event.state || ""}</em>
                      </div>
                    ))}
                    {!events[task.id] && <span>{t("tasks.events.loading")}</span>}
                  </div>
                </div>
              )}
            </article>
          );
        })}
      </div>
    </section>
  );
}
