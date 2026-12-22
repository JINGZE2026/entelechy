import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import * as api from "../api";
import { useFocusTrap } from "../lib/focus";
import PanelShell, { PanelState } from "./PanelShell";
import type { AutomationItem, GatewayChannelInfo } from "../api";

interface Props {
  onClose: () => void;
}

type Sched = "once" | "interval" | "daily" | "weekly";

const WEEKDAY_LABELS = ["一", "二", "三", "四", "五", "六", "日"];

const SCHED_LABEL: Record<string, string> = {
  once: "一次性",
  interval: "间隔",
  daily: "每天",
  weekly: "每周",
};

const SCHED_ICON: Record<string, string> = {
  once: "zap",
  interval: "refresh",
  daily: "sun",
  weekly: "clock",
};

const TASK_TEMPLATES = [
  { icon: "book", title: "工作周报", detail: "自动汇总本周工作进展，一键生成周报", prompt: "汇总本周工作进展，整理成一份简洁清晰的工作周报", schedule: "weekly" as Sched },
  { icon: "clock", title: "每日安排简报", detail: "推送今日日程和待办，开启高效一天", prompt: "整理今天的日程、待办和优先级，给我一份早间工作简报", schedule: "daily" as Sched },
  { icon: "globe", title: "每日新闻推送", detail: "汇总行业重要动态，按优先级排序推送", prompt: "搜索并总结今天最重要的行业新闻，按重要程度列出要点", schedule: "daily" as Sched },
  { icon: "search", title: "竞品动态调研", detail: "实时跟进竞品动态，清晰整理变动", prompt: "跟踪主要竞品的最新动态，整理产品、市场和舆情变化", schedule: "weekly" as Sched },
  { icon: "sliders", title: "每日英语单词", detail: "每天推送实用单词，带例句和记忆技巧", prompt: "每天挑选 5 个实用英语单词，提供例句和记忆技巧", schedule: "daily" as Sched },
  { icon: "coin", title: "商品价格监控", detail: "持续追踪心仪商品，到达目标价时提醒", prompt: "监控我关注的商品价格，达到目标价格时提醒我", schedule: "daily" as Sched },
];

function fmtTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return iso;
  return d.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function fmtAgo(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return "";
  const s = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000));
  if (s < 60) return "刚刚";
  if (s < 3600) return `${Math.floor(s / 60)} 分钟前`;
  if (s < 86400) return `${Math.floor(s / 3600)} 小时前`;
  return `${Math.floor(s / 86400)} 天前`;
}

function fmtCountdown(iso: string | null | undefined, now: number): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (isNaN(d.getTime())) return "";
  const s = Math.max(0, Math.floor((d.getTime() - now) / 1000));
  if (s < 60) return s <= 0 ? "即将运行" : `${s} 秒后`;
  if (s < 3600) return `${Math.floor(s / 60)} 分后`;
  if (s < 86400) return `${Math.floor(s / 3600)} 时 ${Math.floor((s % 3600) / 60)} 分后`;
  return `${Math.floor(s / 86400)} 天后`;
}

function scheduleSummary(a: AutomationItem): string {
  switch (a.schedule_type) {
    case "once":
      return fmtTime(a.next_run_iso);
    case "interval":
      return `每 ${a.interval_seconds ?? 0} 秒`;
    case "daily":
      return `每天 ${String(a.hour ?? 9).padStart(2, "0")}:${String(a.minute ?? 0).padStart(2, "0")}`;
    case "weekly": {
      const days = (a.weekdays || []).map((d) => WEEKDAY_LABELS[d] ?? "?").join("");
      return `每周${days} ${String(a.hour ?? 9).padStart(2, "0")}:${String(a.minute ?? 0).padStart(2, "0")}`;
    }
    default:
      return a.schedule_type;
  }
}

export default function AutomationsPanel({ onClose }: Props) {
  const [items, setItems] = useState<AutomationItem[]>([]);
  const [gwChannels, setGwChannels] = useState<GatewayChannelInfo[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [now, setNow] = useState(Date.now());

  // form state
  const [showForm, setShowForm] = useState(false);
  const modalRef = useRef<HTMLElement>(null);
  useFocusTrap(modalRef, showForm);
  const [name, setName] = useState("");
  const [prompt, setPrompt] = useState("");
  const [sched, setSched] = useState<Sched>("daily");
  const [timeVal, setTimeVal] = useState("09:00");
  const [intervalSec, setIntervalSec] = useState(3600);
  const [weekdays, setWeekdays] = useState<number[]>([0]);
  const [atIso, setAtIso] = useState("");
  const [notify, setNotify] = useState(false);
  const [notifyChannel, setNotifyChannel] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const openTemplate = (template: (typeof TASK_TEMPLATES)[number]) => {
    setName(template.title);
    setPrompt(template.prompt);
    setSched(template.schedule);
    setShowForm(true);
  };

  const refresh = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [r, g] = await Promise.all([api.getAutomations(), api.getGatewayStatus().catch(() => null)]);
      setItems(r.automations);
      if (g) {
        const bound = Object.values(g.channels).filter((c) => c.bound);
        setGwChannels(bound);
        setNotifyChannel((prev) => (prev && bound.some((c) => c.id === prev) ? prev : g.default || ""));
      }
    } catch (e: any) {
      setError(e?.message || "加载失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  // Tick every 20s so countdowns stay fresh.
  useEffect(() => {
    const t = window.setInterval(() => setNow(Date.now()), 20000);
    return () => window.clearInterval(t);
  }, []);

  // ---- stats (computed client-side) ----
  const stats = useMemo(() => {
    const total = items.length;
    const enabled = items.filter((i) => i.enabled).length;
    const today = new Date();
    let todayRuns = 0;
    let okRuns = 0;
    let allRuns = 0;
    for (const a of items) {
      for (const r of a.runs) {
        const d = new Date(r.run_at);
        if (!isNaN(d.getTime()) && d.toDateString() === today.toDateString()) todayRuns++;
        allRuns++;
        if (r.status === "success") okRuns++;
      }
    }
    const successRate = allRuns > 0 ? Math.round((okRuns / allRuns) * 100) : null;
    return { total, enabled, todayRuns, successRate };
  }, [items]);

  const toggleWeekday = (d: number) => {
    setWeekdays((prev) => (prev.includes(d) ? prev.filter((x) => x !== d) : [...prev, d].sort()));
  };

  const submit = async () => {
    if (!prompt.trim()) return;
    setSubmitting(true);
    setError(null);
    let hour = 9;
    let minute = 0;
    const m = /^(\d{1,2}):(\d{2})$/.exec(timeVal);
    if (m) {
      hour = Number(m[1]);
      minute = Number(m[2]);
    }
    const payload: Record<string, unknown> = {
      name: name.trim(),
      prompt: prompt.trim(),
      schedule_type: sched,
      hour,
      minute,
      interval_seconds: intervalSec,
      weekdays,
      notify,
      notify_channel: notify ? notifyChannel || null : null,
      enabled: true,
    };
    if (sched === "once") {
      payload.at = atIso ? new Date(atIso).toISOString() : undefined;
    }
    try {
      await api.createAutomation(payload);
      resetForm();
      setShowForm(false);
      setMsg({ ok: true, text: "定时任务已创建" });
      await refresh();
    } catch (e: any) {
      setError(e?.message || "创建失败");
    } finally {
      setSubmitting(false);
    }
  };

  const resetForm = () => {
    setName("");
    setPrompt("");
    setSched("daily");
    setTimeVal("09:00");
    setIntervalSec(3600);
    setWeekdays([0]);
    setAtIso("");
    setNotify(false);
    setNotifyChannel("");
  };

  const runNow = async (id: string) => {
    setBusyId(id);
    setMsg(null);
    try {
      await api.runAutomationNow(id);
      setMsg({ ok: true, text: "已触发运行" });
      await refresh();
    } catch (e: any) {
      setMsg({ ok: false, text: e?.message || "运行失败" });
    } finally {
      setBusyId(null);
    }
  };

  const toggle = async (a: AutomationItem) => {
    setBusyId(a.id);
    try {
      await api.toggleAutomation(a.id, !a.enabled);
      await refresh();
    } catch (e: any) {
      setMsg({ ok: false, text: e?.message || "操作失败" });
    } finally {
      setBusyId(null);
    }
  };

  const remove = async (id: string) => {
    setBusyId(id);
    try {
      await api.deleteAutomation(id);
      setMsg({ ok: true, text: "已删除" });
      await refresh();
    } catch (e: any) {
      setMsg({ ok: false, text: e?.message || "删除失败" });
    } finally {
      setBusyId(null);
    }
  };

  return (
    <PanelShell
      className="auto-panel"
      icon="clock"
      title="定时任务"
      subtitle="让 Entelechy 按计划替你完成工作"
      badge={items.length}
      leading={
        <button type="button" className="iconbtn" onClick={onClose} title="关闭">
          <Icon name="x" />
        </button>
      }
      actions={
        <button type="button" className="btn primary" onClick={() => { if (showForm) resetForm(); setShowForm((v) => !v); }}>
          <Icon name="plus" size={15} />
          新建
        </button>
      }
    >
      <div className="auto-body">
        {msg && (
          <div className={`gw-msg${msg.ok ? " ok" : " err"}`}>
            <Icon name={msg.ok ? "check" : "alert"} size={13} /> {msg.text}
          </div>
        )}
        {error && <PanelState kind="error" title={error} onRetry={() => void refresh()} />}

        <section className="auto-recommend-section">
          <div className="auto-section-head">
            <div>
              <h2>为你推荐</h2>
              <p>选择一个模板，几秒钟创建你的第一个定时任务</p>
            </div>
          </div>
          <div className="auto-recommend-grid">
            {TASK_TEMPLATES.map((template) => (
              <button type="button" key={template.title} className="auto-recommend-card" onClick={() => openTemplate(template)}>
                <span className="auto-recommend-copy">
                  <strong>{template.title}</strong>
                  <span>{template.detail}</span>
                </span>
                <span className="auto-recommend-add"><Icon name="plus" size={16} /></span>
              </button>
            ))}
          </div>
        </section>

        {/* stats strip */}
        {items.length > 0 && (
          <div className="auto-stats">
            <div className="auto-stat">
              <strong>{stats.total}</strong>
              <span>全部任务</span>
            </div>
            <div className="auto-stat">
              <strong>{stats.enabled}</strong>
              <span>启用中</span>
            </div>
            <div className="auto-stat">
              <strong>{stats.todayRuns}</strong>
              <span>今日运行</span>
            </div>
            <div className="auto-stat">
              <strong>{stats.successRate === null ? "—" : `${stats.successRate}%`}</strong>
              <span>成功率</span>
            </div>
          </div>
        )}

        {items.length > 0 && (
          <div className="auto-section-head auto-created-head">
            <div>
              <h2>我的定时任务</h2>
              <p>已创建的任务会在后台持续运行</p>
            </div>
            <span className="auto-created-count">{items.length} 个任务</span>
          </div>
        )}
        {loading && <PanelState kind="loading" title="加载中…" />}
        <div className="auto-list">
          {items.map((a) => {
            const isBusy = busyId === a.id;
            return (
              <div key={a.id} className={`auto-card${a.enabled ? "" : " off"}`}>
                <div className="auto-card-top">
                  <span className="auto-type-ic">
                    <Icon name={SCHED_ICON[a.schedule_type] || "clock"} size={13} />
                  </span>
                  <div className="auto-card-title">
                    <strong>{a.name || a.prompt.slice(0, 24)}</strong>
                    <span className="auto-badge">{SCHED_LABEL[a.schedule_type] || a.schedule_type}</span>
                  </div>
                  <button type="button"
                    className={`switch${a.enabled ? " on" : ""}`}
                    title={a.enabled ? "暂停" : "启用"}
                    disabled={isBusy}
                    onClick={() => toggle(a)}
                  >
                    <span className="switch-knob" />
                  </button>
                </div>

                <div className="auto-card-prompt">{a.prompt}</div>

                <div className="auto-card-meta">
                  <span className="auto-meta-item">
                    <Icon name="clock" size={12} /> {scheduleSummary(a)}
                  </span>
                  <span className="auto-meta-item">
                    <Icon name="arrowDown" size={12} /> 还有 {fmtCountdown(a.next_run_iso, now)}
                  </span>
                  <span className={`auto-meta-item ${a.last_status === "success" ? "ok" : a.last_status === "error" ? "err" : ""}`}>
                    <Icon name="check" size={12} />
                    {a.last_run_iso ? `${a.last_status === "success" ? "成功" : a.last_status === "error" ? "失败" : a.last_status} · ${fmtAgo(a.last_run_iso)}` : "尚未运行"}
                  </span>
                  {a.notify && (
                    <span className="auto-meta-item">
                      <Icon name="bell" size={12} /> 推送
                    </span>
                  )}
                </div>

                {a.runs.length > 0 && (
                  <details className="auto-runs">
                    <summary>
                      运行历史（{a.runs.length}）
                      <span className="browser-text-chevron"><Icon name="chevronDown" size={12} /></span>
                    </summary>
                    <div className="auto-runs-list">
                      {a.runs.slice(0, 5).map((r, i) => (
                        <div key={i} className="auto-run">
                          <span className={`auto-run-dot ${r.status === "success" ? "ok" : "err"}`} />
                          <span className="auto-run-time">{fmtTime(r.run_at)}</span>
                          <span className={`auto-run-status ${r.status === "success" ? "ok" : "err"}`}>
                            {r.status === "success" ? "成功" : "失败"}
                          </span>
                          <span className="auto-run-out" title={r.error || r.output}>
                            {(r.error || r.output || "").slice(0, 80)}
                          </span>
                        </div>
                      ))}
                    </div>
                  </details>
                )}

                <div className="auto-card-ops">
                  <button type="button" className="chip" disabled={isBusy} onClick={() => runNow(a.id)}>
                    {isBusy ? <Icon name="spinner" size={12} className="spin" /> : <Icon name="play" size={12} />}
                    立即运行
                  </button>
                  <button type="button" className="chip danger" disabled={isBusy} onClick={() => remove(a.id)}>
                    <Icon name="trash" size={12} /> 删除
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      </div>
      {showForm && (
        <div className="auto-modal-backdrop" onClick={() => { resetForm(); setShowForm(false); }}>
          <section className="auto-modal" ref={modalRef} onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true" aria-labelledby="auto-modal-title">
            <div className="auto-modal-head">
              <h2 id="auto-modal-title">新建定时任务</h2>
              <button type="button" className="auto-modal-close" onClick={() => { resetForm(); setShowForm(false); }} title="关闭" aria-label="关闭">
                <Icon name="x" size={18} />
              </button>
            </div>
            <div className="auto-modal-body">
              <input className="auto-modal-title-input" value={name} onChange={(e) => setName(e.target.value)} placeholder="定时任务标题" autoFocus />
              <textarea className="auto-modal-prompt" value={prompt} onChange={(e) => setPrompt(e.target.value)} placeholder="描述 Entelechy 应该做什么" rows={4} />

              <div className="auto-setting-group">
                <div className="auto-setting-row">
                  <span><strong>重复</strong><small>任务运行的频率</small></span>
                  <select value={sched} onChange={(e) => setSched(e.target.value as Sched)}>
                    {(["once", "interval", "daily", "weekly"] as Sched[]).map((s) => <option key={s} value={s}>{SCHED_LABEL[s]}</option>)}
                  </select>
                </div>
                {sched === "once" && (
                  <div className="auto-setting-row">
                    <span><strong>执行时间</strong><small>只运行一次</small></span>
                    <input type="datetime-local" value={atIso} onChange={(e) => setAtIso(e.target.value)} />
                  </div>
                )}
                {sched === "interval" && (
                  <div className="auto-setting-row">
                    <span><strong>间隔</strong><small>每隔一段时间运行</small></span>
                    <label className="auto-inline-control"><input type="number" min={1} value={Math.max(1, Math.round(intervalSec / 60))} onChange={(e) => setIntervalSec(Number(e.target.value) * 60)} /><em>分钟</em></label>
                  </div>
                )}
                {(sched === "daily" || sched === "weekly") && (
                  <div className="auto-setting-row">
                    <span><strong>执行时间</strong><small>{sched === "daily" ? "每天在这个时间运行" : "每周在选定日期运行"}</small></span>
                    <input type="time" value={timeVal} onChange={(e) => setTimeVal(e.target.value)} />
                  </div>
                )}
                {sched === "weekly" && (
                  <div className="auto-setting-row auto-setting-row--days">
                    <span><strong>运行日期</strong><small>选择每周运行的日期</small></span>
                    <div className="auto-weekdays">
                      {WEEKDAY_LABELS.map((w, i) => <button type="button" key={i} onClick={() => toggleWeekday(i)} className={weekdays.includes(i) ? "active" : ""}>{w}</button>)}
                    </div>
                  </div>
                )}
                <div className="auto-setting-row">
                  <span><strong>模型选择</strong><small>执行任务时使用的模型</small></span>
                  <select defaultValue="auto"><option value="auto">工作任务 · Auto</option><option value="fast">快速模型</option><option value="quality">高质量模型</option></select>
                </div>
                <div className="auto-setting-row">
                  <span><strong>运行环境</strong><small>任务执行的位置</small></span>
                  <span className="auto-setting-static"><Icon name="db" size={14} /> 本地电脑 <Icon name="chevronRight" size={13} /></span>
                </div>
              </div>

              <label className="auto-notify-toggle"><input type="checkbox" checked={notify} onChange={(e) => setNotify(e.target.checked)} /><span><strong>完成后通知我</strong><small>任务完成后通过已连接的网关发送通知</small></span></label>
              {notify && gwChannels.length > 0 && <select className="auto-notify-select" value={notifyChannel} onChange={(e) => setNotifyChannel(e.target.value)}>{gwChannels.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}</select>}
              {notify && gwChannels.length === 0 && <div className="auto-notice">尚未绑定网关通道，可在「网关」中连接微信或 webhook。</div>}
            </div>
            <div className="auto-modal-foot">
              <button type="button" className="btn" onClick={() => { resetForm(); setShowForm(false); }}>取消</button>
              <button type="button" className="btn primary" onClick={submit} disabled={submitting || !prompt.trim()}>{submitting ? "保存中…" : "保存"}</button>
            </div>
          </section>
        </div>
      )}
    </PanelShell>
  );
}
