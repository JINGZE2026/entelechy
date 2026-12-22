import { useCallback, useEffect, useMemo, useState } from "react";
import { Icon } from "../lib/icons";
import * as api from "../api";
import type { BackgroundTask, BackgroundTaskEvent, SessionItem } from "../types";

type Filter = "all" | "active" | BackgroundTask["state"];

const STATE_LABEL: Record<BackgroundTask["state"], string> = {
  queued: "排队中",
  running: "运行中",
  paused: "已暂停",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已取消",
};

const STATE_ICON: Record<BackgroundTask["state"], string> = {
  queued: "clock",
  running: "spinner",
  paused: "pause",
  succeeded: "check",
  failed: "alert",
  cancelled: "x",
};

function normalizeTask(task: BackgroundTask): BackgroundTask {
  return {
    ...task,
    depends_on: task.depends_on || [],
    attempts: task.attempts || 0,
    max_retries: task.max_retries ?? 0,
    event_seq: task.event_seq || 0,
  };
}

function timeLabel(ts: number | string): string {
  if (!ts) return "—";
  const seconds = typeof ts === "number" ? ts : Date.parse(ts) / 1000;
  if (!seconds || Number.isNaN(seconds)) return "—";
  return new Date(seconds * 1000).toLocaleString("zh-CN", {
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  });
}

function actionLabel(task: BackgroundTask): string {
  if (task.state === "paused") return "恢复";
  if (task.state === "failed" || task.state === "cancelled") return "重试";
  return "暂停";
}

export default function TaskCenterPanel({ onClose, sessions, onOpenSession }: { onClose: () => void; sessions: SessionItem[]; onOpenSession: (id: string) => void }) {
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
    return tasks
      .filter((task) => filter === "all" || (filter === "active" ? task.state === "queued" || task.state === "running" : task.state === filter))
      .filter((task) => !needle || `${task.title} ${task.prompt} ${task.id}`.toLowerCase().includes(needle))
      .sort((a, b) => b.updated_at - a.updated_at);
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
      setError(`${actionLabel(task)}失败：${String(err?.message || err)}`);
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
      setError(`取消失败：${String(err?.message || err)}`);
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
    <section className="task-center" aria-label="任务中心">
      <header className="task-center__head">
        <div>
          <div className="task-center__eyebrow"><Icon name="layers" size={14} /> 后台执行</div>
          <h1>任务中心</h1>
          <p>统一查看和控制所有后台 Agent 任务</p>
        </div>
        <div className="task-center__head-actions">
          <button type="button" className="iconbtn" onClick={() => void refresh()} disabled={loading} title="刷新任务">
            <Icon name="refresh" size={16} className={loading ? "spin" : ""} />
          </button>
          <button type="button" className="iconbtn" onClick={onClose} title="返回对话"><Icon name="x" size={16} /></button>
        </div>
      </header>

      <div className="task-center__stats">
        <button type="button" className={filter === "all" ? "is-active" : ""} onClick={() => setFilter("all")}><b>{stats.total}</b><span>全部任务</span></button>
        <button type="button" className={filter === "active" ? "is-active" : ""} onClick={() => setFilter("active")}><b>{stats.active}</b><span>执行中</span></button>
        <button type="button" className={filter === "paused" ? "is-active" : ""} onClick={() => setFilter("paused")}><b>{stats.paused}</b><span>已暂停</span></button>
        <button type="button" className={filter === "failed" ? "is-active" : ""} onClick={() => setFilter("failed")}><b>{stats.failed}</b><span>需处理</span></button>
      </div>

      <div className="task-center__toolbar">
        <label className="task-center__search"><Icon name="search" size={15} /><input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="搜索任务、描述或 ID" /></label>
        {selected.size > 0 && <div className="task-center__bulk"><span>已选 {selected.size}</span><button type="button" onClick={() => void bulkAction("pause")}><Icon name="pause" size={13} />暂停</button><button type="button" onClick={() => void bulkAction("cancel")}><Icon name="x" size={13} />取消</button></div>}
      </div>

      {error && <div className="task-center__error"><Icon name="alert" size={14} />{error}</div>}

      {/* 最近对话 */}
      {sessions.length > 0 && (
        <div className="task-center__section">
          <h3 className="task-center__section-title">最近对话</h3>
          <div className="task-center__recent-list">
            {sessions.slice(0, 5).map((s) => (
              <button type="button" key={s.id} className="task-center__recent-item" onClick={() => onOpenSession(s.id)}>
                <span className="task-center__recent-icon"><Icon name="message" size={16} /></span>
                <div className="task-center__recent-copy">
                  <strong>{s.title || "未命名对话"}</strong>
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
            <b>暂无后台任务</b>
            <span>后台任务适合需要长时间运行、不阻塞对话的场景</span>
            <div className="task-center__tips">
              <div className="task-center__tip"><Icon name="check" size={14} /><span><strong>数据处理</strong>批量分析 CSV、整理会议纪要</span></div>
              <div className="task-center__tip"><Icon name="check" size={14} /><span><strong>代码扫描</strong>扫描项目结构、查找重复代码</span></div>
              <div className="task-center__tip"><Icon name="check" size={14} /><span><strong>内容生成</strong>生成长文档、翻译、研究报告</span></div>
            </div>
            <div className="task-center__empty-hint">在对话中发送任务时，勾选「后台执行」即可在此管理</div>
          </div>
        )}
        {visible.map((task) => {
          const isBusy = busy.has(task.id);
          const isExpanded = expanded.has(task.id);
          const progress = task.progress == null ? null : Math.max(0, Math.min(100, task.progress));
          return (
            <article className={`task-row task-row--${task.state}`} key={task.id}>
              <div className="task-row__main">
                <input type="checkbox" checked={selected.has(task.id)} onChange={() => toggleSelected(task.id)} aria-label={`选择 ${task.title}`} />
                <button type="button" className="task-row__toggle" onClick={() => void toggleDetails(task)} aria-label={isExpanded ? "收起详情" : "展开详情"}><Icon name={isExpanded ? "chevronDown" : "chevronRight"} size={15} /></button>
                <span className="task-row__icon"><Icon name={STATE_ICON[task.state]} size={16} /></span>
                <div className="task-row__copy"><strong>{task.title}</strong><span>{task.prompt}</span><small>{timeLabel(task.updated_at)} · 尝试 {task.attempts}/{task.max_retries + 1}{task.depends_on.length ? ` · 依赖 ${task.depends_on.length} 项` : ""}</small></div>
                <span className={`task-row__state task-row__state--${task.state}`}><Icon name={STATE_ICON[task.state]} size={12} />{STATE_LABEL[task.state]}</span>
                {progress != null && <span className="task-row__progress">{Math.round(progress)}%</span>}
                {(task.state === "queued" || task.state === "running" || task.state === "paused" || task.state === "failed" || task.state === "cancelled") && <button type="button" className="task-row__action" onClick={() => void runAction(task)} disabled={isBusy} title={actionLabel(task)}><Icon name={task.state === "paused" ? "play" : task.state === "failed" || task.state === "cancelled" ? "refresh" : "pause"} size={14} />{isBusy ? "处理中" : actionLabel(task)}</button>}
                {(task.state === "queued" || task.state === "running" || task.state === "paused") && <button type="button" className="task-row__icon-action" onClick={() => void cancel(task)} disabled={isBusy} title="取消任务"><Icon name="x" size={15} /></button>}
              </div>
              {progress != null && <div className="task-row__bar"><span style={{ width: `${progress}%` }} /></div>}
              {isExpanded && <div className="task-row__details"><div className="task-row__detail-meta"><code>{task.id}</code>{task.depends_on.length > 0 && <span>前置任务：{task.depends_on.join(", ")}</span>}</div>{task.error && <div className="task-row__detail-error">{task.error}</div>}<div className="task-row__events">{(events[task.id] || []).slice(-12).map((event, index) => <div key={`${event.seq ?? index}`}><span>{event.type === "phase" ? `阶段 · ${event.phase || "—"}` : event.type}</span><em>{event.content || event.detail || event.state || ""}</em></div>)}{!events[task.id] && <span>加载事件…</span>}</div></div>}
            </article>
          );
        })}
      </div>
    </section>
  );
}
