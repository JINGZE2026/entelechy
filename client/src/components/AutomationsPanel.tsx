import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import * as api from "../api";
import { t, tf, localeTag, useLocale, type StringKey } from "../i18n/strings";
import { useEscape, useFocusTrap } from "../lib/focus";
import PanelShell, { PanelState } from "./PanelShell";
import ConfirmDialog from "./ConfirmDialog";
import type { AutomationItem, GatewayChannelInfo } from "../api";
import type { ConfigResp } from "../types";

interface Props {
  onClose: () => void;
}

type Sched = "once" | "interval" | "daily" | "weekly";

const WEEKDAY_KEYS: StringKey[] = [
  "auto.weekday.mon", "auto.weekday.tue", "auto.weekday.wed", "auto.weekday.thu",
  "auto.weekday.fri", "auto.weekday.sat", "auto.weekday.sun",
];

const SCHED_LABEL_KEYS: Record<string, StringKey> = {
  once: "auto.sched.once",
  interval: "auto.sched.interval",
  daily: "auto.sched.daily",
  weekly: "auto.sched.weekly",
};

const SCHED_ICON: Record<string, string> = {
  once: "zap",
  interval: "refresh",
  daily: "sun",
  weekly: "clock",
};

const TASK_TEMPLATES: { icon: string; titleKey: StringKey; descKey: StringKey; promptKey: StringKey; schedule: Sched }[] = [
  { icon: "book", titleKey: "auto.tpl.weekly.title", descKey: "auto.tpl.weekly.desc", promptKey: "auto.tpl.weekly.prompt", schedule: "weekly" },
  { icon: "clock", titleKey: "auto.tpl.brief.title", descKey: "auto.tpl.brief.desc", promptKey: "auto.tpl.brief.prompt", schedule: "daily" },
  { icon: "globe", titleKey: "auto.tpl.news.title", descKey: "auto.tpl.news.desc", promptKey: "auto.tpl.news.prompt", schedule: "daily" },
  { icon: "search", titleKey: "auto.tpl.industry.title", descKey: "auto.tpl.industry.desc", promptKey: "auto.tpl.industry.prompt", schedule: "weekly" },
  { icon: "sliders", titleKey: "auto.tpl.words.title", descKey: "auto.tpl.words.desc", promptKey: "auto.tpl.words.prompt", schedule: "daily" },
  { icon: "coin", titleKey: "auto.tpl.price.title", descKey: "auto.tpl.price.desc", promptKey: "auto.tpl.price.prompt", schedule: "daily" },
];

function fmtTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso.includes("T") || iso.includes(" ") ? iso : `${iso}T00:00:00`);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(localeTag(), { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function fmtAgo(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const s = Math.max(0, Math.floor((Date.now() - d.getTime()) / 1000));
  if (s < 60) return t("auto.ago.justNow");
  if (s < 3600) return tf("auto.ago.minutes", { n: Math.floor(s / 60) });
  if (s < 86400) return tf("auto.ago.hours", { n: Math.floor(s / 3600) });
  return tf("auto.ago.days", { n: Math.floor(s / 86400) });
}

function fmtCountdown(iso: string | null | undefined, now: number): string {
  if (!iso) return t("auto.nextSoon");
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const s = Math.max(0, Math.floor((d.getTime() - now) / 1000));
  if (s <= 60) return s <= 0 ? t("auto.nextSoon") : tf("auto.secondsLater", { n: s });
  if (s < 3600) return tf("auto.minutesLater", { n: Math.floor(s / 60) });
  if (s < 86400) return tf("auto.hoursLater", { h: Math.floor(s / 3600), m: Math.floor((s % 3600) / 60) });
  return tf("auto.daysLater", { n: Math.floor(s / 86400) });
}

function scheduleSummary(a: AutomationItem): string {
  const time = `${String(a.hour ?? 9).padStart(2, "0")}:${String(a.minute ?? 0).padStart(2, "0")}`;
  switch (a.schedule_type) {
    case "once":
      return fmtTime(a.next_run_iso);
    case "interval":
      return tf("auto.schedule.everySeconds", { seconds: a.interval_seconds ?? 0 });
    case "daily":
      return tf("auto.schedule.dailyAt", { time });
    case "weekly": {
      const days = (a.weekdays || []).map((d) => (WEEKDAY_KEYS[d] ? t(WEEKDAY_KEYS[d]) : "?")).join(" ");
      return tf("auto.schedule.weeklyAt", { days, time });
    }
    default:
      return a.schedule_type;
  }
}

export default function AutomationsPanel({ onClose }: Props) {
  useLocale();
  const [items, setItems] = useState<AutomationItem[]>([]);
  const [gwChannels, setGwChannels] = useState<GatewayChannelInfo[]>([]);
  const [config, setConfig] = useState<ConfigResp | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [now, setNow] = useState(Date.now());
  const [showTemplates, setShowTemplates] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState<AutomationItem | null>(null);
  const timezone = useMemo(() => {
    try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "local"; } catch { return "local"; }
  }, []);

  // form state
  const [showForm, setShowForm] = useState(false);
  const modalRef = useRef<HTMLElement>(null);
  useFocusTrap(modalRef, showForm);
  const closeForm = useCallback(() => { setShowForm(false); }, []);
  useEscape(showForm, closeForm);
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
    setName(t(template.titleKey));
    setPrompt(t(template.promptKey));
    setSched(template.schedule);
    setShowForm(true);
  };

  const refresh = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [r, g, cfg] = await Promise.all([
        api.getAutomations(),
        api.getGatewayStatus().catch(() => null),
        api.getConfig().catch(() => null),
      ]);
      setItems(r.automations);
      if (cfg) setConfig(cfg);
      if (g) {
        const bound = Object.values(g.channels).filter((c) => c.bound);
        setGwChannels(bound);
        setNotifyChannel((prev) => (prev && bound.some((c) => c.id === prev) ? prev : g.default || ""));
      }
    } catch (e: any) {
      setError(e?.message || t("auto.toast.loadFailed"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  // Tick every 20s so countdowns stay fresh.
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 20000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    if (!loading) setShowTemplates(items.length === 0);
  }, [loading, items.length]);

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

  const closeAndReset = () => {
    resetForm();
    setShowForm(false);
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
      setMsg({ ok: true, text: t("auto.toast.created") });
      await refresh();
    } catch (e: any) {
      setError(tf("auto.toast.createFailed", { error: String(e?.message || e) }));
    } finally {
      setSubmitting(false);
    }
  };

  const runNow = async (id: string) => {
    setBusyId(id);
    setMsg(null);
    try {
      await api.runAutomationNow(id);
      setMsg({ ok: true, text: t("auto.toast.triggered") });
      await refresh();
    } catch (e: any) {
      setMsg({ ok: false, text: tf("auto.toast.runFailed", { error: String(e?.message || e) }) });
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
      setMsg({ ok: false, text: tf("auto.toast.opFailed", { error: String(e?.message || e) }) });
    } finally {
      setBusyId(null);
    }
  };

  const remove = async (a: AutomationItem) => {
    setBusyId(a.id);
    try {
      await api.deleteAutomation(a.id);
      setMsg({ ok: true, text: t("auto.toast.deleted") });
      await refresh();
    } catch (e: any) {
      setMsg({ ok: false, text: tf("auto.toast.deleteFailed", { error: String(e?.message || e) }) });
    } finally {
      setBusyId(null);
    }
  };

  const modelLabel = config ? tf("auto.form.modelValue", { provider: config.llm.provider, model: config.llm.model }) : t("auto.form.modelUnset");
  const channelLabel = (id?: string | null) => {
    if (!id) return t("auto.meta.noChannel");
    const ch = gwChannels.find((c) => c.id === id);
    return tf("auto.meta.channel", { channel: ch?.label || id });
  };

  return (
    <PanelShell
      className="auto-panel"
      icon="clock"
      title={t("auto.title")}
      subtitle={t("auto.subtitle")}
      badge={items.length}
      leading={
        <button type="button" className="iconbtn" onClick={onClose} title={t("auto.close")} aria-label={t("auto.close")}>
          <Icon name="x" />
        </button>
      }
      actions={
        <button type="button" className="btn primary" onClick={() => { if (showForm) resetForm(); setShowForm((v) => !v); }}>
          <Icon name="plus" size={15} />
          {t("auto.new")}
        </button>
      }
    >
      <div className="auto-body">
        {msg && (
          <div className={`gw-msg${msg.ok ? " ok" : " err"}`} role="status">
            <Icon name={msg.ok ? "check" : "alert"} size={13} /> {msg.text}
          </div>
        )}
        {error && <PanelState kind="error" title={error} onRetry={() => void refresh()} />}

        {/* Existing tasks come first: users mainly need to see what is scheduled. */}
        {items.length > 0 && (
          <>
            <div className="auto-stats">
              <div className="auto-stat"><strong>{stats.total}</strong><span>{t("auto.stats.total")}</span></div>
              <div className="auto-stat"><strong>{stats.enabled}</strong><span>{t("auto.stats.enabled")}</span></div>
              <div className="auto-stat"><strong>{stats.todayRuns}</strong><span>{t("auto.stats.today")}</span></div>
              <div className="auto-stat"><strong>{stats.successRate === null ? "—" : `${stats.successRate}%`}</strong><span>{t("auto.stats.successRate")}</span></div>
            </div>
            <div className="auto-section-head auto-created-head">
              <div>
                <h2>{t("auto.list.title")}</h2>
                <p>{t("auto.list.sub")}</p>
              </div>
              <span className="auto-created-count">{tf("auto.list.count", { count: items.length })}</span>
            </div>
          </>
        )}
        {loading && <PanelState kind="loading" title={t("evo.loading")} />}
        {!loading && items.length === 0 && (
          <div className="auto-empty">
            <Icon name="calendarClock" size={28} />
            <strong>{t("auto.empty.title")}</strong>
            <span>{t("auto.empty.desc")}</span>
          </div>
        )}
        <div className="auto-list">
          {items.map((a) => {
            const isBusy = busyId === a.id;
            const failedRun = a.last_status === "error" ? a.runs.find((r) => r.status !== "success" && r.error) : null;
            return (
              <div key={a.id} className={`auto-card${a.enabled ? "" : " off"}`}>
                <div className="auto-card-top">
                  <span className="auto-type-ic">
                    <Icon name={SCHED_ICON[a.schedule_type] || "clock"} size={13} />
                  </span>
                  <div className="auto-card-title">
                    <strong>{a.name || a.prompt.slice(0, 24)}</strong>
                    <span className="auto-badge">{SCHED_LABEL_KEYS[a.schedule_type] ? t(SCHED_LABEL_KEYS[a.schedule_type]) : a.schedule_type}</span>
                  </div>
                  <button type="button"
                    className={`switch${a.enabled ? " on" : ""}`}
                    title={a.enabled ? t("auto.action.toggleOff") : t("auto.action.toggleOn")}
                    aria-label={a.enabled ? t("auto.action.toggleOff") : t("auto.action.toggleOn")}
                    aria-checked={a.enabled}
                    role="switch"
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
                    <Icon name="arrowDown" size={12} /> {tf("auto.next", { countdown: fmtCountdown(a.next_run_iso, now) })}
                  </span>
                  <span className={`auto-meta-item ${a.last_status === "success" ? "ok" : a.last_status === "error" ? "err" : ""}`}>
                    <Icon name="check" size={12} />
                    {a.last_run_iso
                      ? `${a.last_status === "success" ? t("auto.last.success") : a.last_status === "error" ? t("auto.last.error") : t("auto.last.unknown")} · ${fmtAgo(a.last_run_iso)}`
                      : t("auto.last.never")}
                  </span>
                  {a.notify && (
                    <span className="auto-meta-item">
                      <Icon name="bell" size={12} /> {t("auto.meta.notify")}
                    </span>
                  )}
                  <span className="auto-meta-item">
                    <Icon name="model" size={12} /> {config ? tf("auto.meta.model", { model: `${config.llm.provider}/${config.llm.model}` }) : t("auto.meta.modelUnset")}
                  </span>
                  <span className="auto-meta-item">
                    <Icon name="globe" size={12} /> {tf("auto.meta.timezone", { tz: timezone })}
                  </span>
                  {a.notify && (
                    <span className="auto-meta-item">
                      <Icon name="channel" size={12} /> {channelLabel(a.notify_channel)}
                    </span>
                  )}
                </div>

                {failedRun?.error && (
                  <div className="auto-card-error" role="note">
                    <Icon name="alert" size={12} /> {tf("auto.last.errorPrefix", { error: failedRun.error })}
                  </div>
                )}

                {a.runs.length > 0 && (
                  <details className="auto-runs">
                    <summary>
                      {tf("auto.runs.title", { count: a.runs.length })}
                      <span className="browser-text-chevron"><Icon name="chevronDown" size={12} /></span>
                    </summary>
                    <div className="auto-runs-list">
                      <div className="auto-runs-limit">{t("auto.runs.limit")}</div>
                      {a.runs.slice(0, 5).map((r, i) => (
                        <div key={i} className="auto-run">
                          <span className={`auto-run-dot ${r.status === "success" ? "ok" : "err"}`} />
                          <span className="auto-run-time">{fmtTime(r.run_at)}</span>
                          <span className={`auto-run-status ${r.status === "success" ? "ok" : "err"}`}>
                            {r.status === "success" ? t("auto.last.success") : t("auto.last.error")}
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
                    {t("auto.action.runNow")}
                  </button>
                  <button type="button" className="chip danger" disabled={isBusy} onClick={() => setConfirmDelete(a)}>
                    <Icon name="trash" size={12} /> {t("auto.action.delete")}
                  </button>
                </div>
              </div>
            );
          })}
        </div>

        <section className="auto-recommend-section">
          <div className="auto-section-head">
            <div>
              <h2>{t("auto.templates.title")}</h2>
              <p>{t("auto.templates.sub")}</p>
            </div>
            {items.length > 0 && (
              <button type="button" className="btn auto-templates-toggle" aria-expanded={showTemplates} onClick={() => setShowTemplates((v) => !v)}>
                {showTemplates ? t("auto.templates.hide") : t("auto.templates.show")}
                <Icon name={showTemplates ? "chevronUp" : "chevronDown"} size={13} />
              </button>
            )}
          </div>
          {showTemplates && (
            <div className="auto-recommend-grid">
              {TASK_TEMPLATES.map((template) => (
                <button type="button" key={template.titleKey} className="auto-recommend-card" onClick={() => openTemplate(template)}>
                  <span className="auto-recommend-copy">
                    <strong>{t(template.titleKey)}</strong>
                    <span>{t(template.descKey)}</span>
                  </span>
                  <span className="auto-recommend-add"><Icon name="plus" size={16} /></span>
                </button>
              ))}
            </div>
          )}
        </section>
      </div>

      {showForm && (
        <div className="auto-modal-backdrop" onClick={closeAndReset}>
          <section className="auto-modal" ref={modalRef} onClick={(e) => e.stopPropagation()} role="dialog" aria-modal="true" aria-labelledby="auto-modal-title">
            <div className="auto-modal-head">
              <h2 id="auto-modal-title">{t("auto.form.title")}</h2>
              <button type="button" className="auto-modal-close" onClick={closeAndReset} title={t("auto.close")} aria-label={t("auto.close")}>
                <Icon name="x" size={18} />
              </button>
            </div>
            <div className="auto-modal-body">
              <input className="auto-modal-title-input" value={name} onChange={(e) => setName(e.target.value)} placeholder={t("auto.form.namePlaceholder")} autoFocus />
              <textarea className="auto-modal-prompt" value={prompt} onChange={(e) => setPrompt(e.target.value)} placeholder={t("auto.form.promptPlaceholder")} rows={4} />

              <div className="auto-setting-group">
                <div className="auto-setting-row">
                  <span><strong>{t("auto.form.repeat")}</strong><small>{t("auto.form.repeatSub")}</small></span>
                  <select aria-label={t("auto.form.repeat")} value={sched} onChange={(e) => setSched(e.target.value as Sched)}>
                    {(["once", "interval", "daily", "weekly"] as Sched[]).map((s) => <option key={s} value={s}>{t(SCHED_LABEL_KEYS[s])}</option>)}
                  </select>
                </div>
                {sched === "once" && (
                  <div className="auto-setting-row">
                    <span><strong>{t("auto.form.onceAt")}</strong><small>{t("auto.form.onceAtSub")}</small></span>
                    <input type="datetime-local" aria-label={t("auto.form.onceAt")} value={atIso} onChange={(e) => setAtIso(e.target.value)} />
                  </div>
                )}
                {sched === "interval" && (
                  <div className="auto-setting-row">
                    <span><strong>{t("auto.form.interval")}</strong><small>{t("auto.form.intervalSub")}</small></span>
                    <label className="auto-inline-control">
                      <input type="number" min={1} value={Math.max(1, Math.round(intervalSec / 60))} onChange={(e) => setIntervalSec(Number(e.target.value) * 60)} />
                      <em>{t("auto.form.intervalUnit")}</em>
                    </label>
                  </div>
                )}
                {(sched === "daily" || sched === "weekly") && (
                  <div className="auto-setting-row">
                    <span><strong>{t("auto.form.time")}</strong><small>{sched === "daily" ? t("auto.form.timeDailySub") : t("auto.form.timeWeeklySub")}</small></span>
                    <input type="time" aria-label={t("auto.form.time")} value={timeVal} onChange={(e) => setTimeVal(e.target.value)} />
                  </div>
                )}
                {sched === "weekly" && (
                  <div className="auto-setting-row auto-setting-row--days">
                    <span><strong>{t("auto.form.weekdays")}</strong><small>{t("auto.form.weekdaysSub")}</small></span>
                    <div className="auto-weekdays">
                      {WEEKDAY_KEYS.map((key, i) => (
                        <button type="button" key={key} onClick={() => toggleWeekday(i)} className={weekdays.includes(i) ? "active" : ""} aria-pressed={weekdays.includes(i)}>
                          {t(key)}
                        </button>
                      ))}
                    </div>
                  </div>
                )}
                <div className="auto-setting-row">
                  <span><strong>{t("auto.form.model")}</strong><small>{t("auto.form.modelSub")}</small></span>
                  <span className="auto-setting-static"><Icon name="model" size={14} /> {modelLabel}</span>
                </div>
                <div className="auto-setting-row">
                  <span><strong>{t("auto.form.timezone")}</strong><small>{t("auto.form.timezoneSub")}</small></span>
                  <span className="auto-setting-static"><Icon name="clock" size={14} /> {tf("auto.form.timezoneValue", { tz: timezone })}</span>
                </div>
                <div className="auto-setting-row">
                  <span><strong>{t("auto.form.env")}</strong><small>{t("auto.form.envSub")}</small></span>
                  <span className="auto-setting-static"><Icon name="db" size={14} /> {t("auto.form.envLocal")}</span>
                </div>
              </div>

              <label className="auto-notify-toggle">
                <input type="checkbox" checked={notify} onChange={(e) => setNotify(e.target.checked)} />
                <span><strong>{t("auto.form.notify")}</strong><small>{t("auto.form.notifySub")}</small></span>
              </label>
              {notify && gwChannels.length > 0 && (
                <select className="auto-notify-select" aria-label={t("auto.form.notifyChannel")} value={notifyChannel} onChange={(e) => setNotifyChannel(e.target.value)}>
                  {gwChannels.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
                </select>
              )}
              {notify && gwChannels.length === 0 && <div className="auto-notice">{t("auto.form.notifyNoChannel")}</div>}
              <div className="auto-notice auto-cron-note">{t("auto.form.cronNote")}</div>
            </div>
            <div className="auto-modal-foot">
              <button type="button" className="btn" onClick={closeAndReset}>{t("auto.form.cancel")}</button>
              <button type="button" className="btn primary" onClick={submit} disabled={submitting || !prompt.trim()}>
                {submitting ? t("auto.form.saving") : t("auto.form.save")}
              </button>
            </div>
          </section>
        </div>
      )}

      <div onClick={(e) => e.stopPropagation()}>
        <ConfirmDialog
          open={Boolean(confirmDelete)}
          title={t("auto.action.delete")}
          description={tf("auto.action.deleteConfirm", { name: confirmDelete ? (confirmDelete.name || confirmDelete.prompt.slice(0, 24)) : "" })}
          confirmLabel={t("auto.action.delete")}
          cancelLabel={t("dialog.cancel")}
          tone="danger"
          onConfirm={() => { const target = confirmDelete; setConfirmDelete(null); if (target) void remove(target); }}
          onCancel={() => setConfirmDelete(null)}
        />
      </div>
    </PanelShell>
  );
}
