import { useEffect, useState } from "react";
import type { TurnPlan } from "../types";
import { Icon } from "../lib/icons";
import { t, tf, useLocale, type StringKey } from "../i18n/strings";

const TYPE_KEYS: Record<string, StringKey> = {
  research: "plan.type.research",
  data: "plan.type.data",
  app: "plan.type.app",
  paper: "plan.type.paper",
  ppt: "plan.type.ppt",
  mixed: "plan.type.mixed",
  general: "plan.type.general",
};

const STATUS_META: Record<string, { icon: string; cls: string; key: StringKey }> = {
  pending: { icon: "clock", cls: "pending", key: "plan.status.pending" },
  done: { icon: "check", cls: "done", key: "plan.status.done" },
  blocked: { icon: "alert", cls: "blocked", key: "plan.status.blocked" },
  skipped: { icon: "arrowRight", cls: "skipped", key: "plan.status.skipped" },
};

/** C1: 内嵌执行计划卡片 — 里程碑进度、验收标准与收尾缺口。 */
export default function PlanCard({ plan, streaming }: { plan: TurnPlan; streaming: boolean }) {
  useLocale();
  const [open, setOpen] = useState(streaming);
  useEffect(() => setOpen(streaming), [streaming]);

  const total = plan.milestones.length;
  const done = plan.milestones.filter((m) => m.status === "done" || m.status === "skipped").length;
  const gaps = plan.gaps ?? [];

  return (
    <section className={`plan-card${streaming ? " plan-card--live" : ""}`} aria-label={t("plan.title")}>
      <button
        type="button"
        className="plan-card__head"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="plan-card__ic" aria-hidden="true"><Icon name="plan" size={15} /></span>
        <span className="plan-card__title">
          <b>{t("plan.title")}</b>
          <span className="plan-card__meta">
            {t(TYPE_KEYS[plan.task_type] || "plan.type.general")} · {tf("plan.progress", { done, total })}
          </span>
        </span>
        {streaming && <span className="plan-card__spin" aria-hidden="true" />}
        <Icon name={open ? "chevronDown" : "chevronRight"} size={13} className="plan-card__chev" />
      </button>
      {open && (
        <div className="plan-card__body">
          <div className="plan-card__goal"><span>{t("plan.goal")}</span>{plan.goal}</div>
          <ol className="plan-card__milestones" aria-label={t("plan.milestonesAria")}>
            {plan.milestones.map((m) => {
              const meta = STATUS_META[m.status] || STATUS_META.pending;
              return (
                <li key={m.id} className={`plan-card__m plan-card__m--${meta.cls}`}>
                  <span className="plan-card__m-ic" aria-hidden="true"><Icon name={meta.icon} size={13} /></span>
                  <div className="plan-card__m-main">
                    <div className="plan-card__m-title">
                      <b>{m.title}</b>
                      <span className="plan-card__m-status">{t(meta.key)}</span>
                    </div>
                    {m.acceptance && m.acceptance.length > 0 && (
                      <div className="plan-card__m-accept">{t("plan.acceptance")}：{m.acceptance.join("；")}</div>
                    )}
                    {m.evidence && (
                      <div className="plan-card__m-evidence">{t("plan.evidence")}：{m.evidence}</div>
                    )}
                  </div>
                </li>
              );
            })}
          </ol>
          {gaps.length > 0 && (
            <div className="plan-card__gaps" role="status">
              <b><Icon name="alert" size={13} /> {t("plan.gapsTitle")}</b>
              <ul>{gaps.map((g, i) => <li key={i}>{g}</li>)}</ul>
            </div>
          )}
          {plan.deliverables && plan.deliverables.length > 0 && (
            <div className="plan-card__deliverables">
              <span>{t("plan.deliverables")}</span>
              {plan.deliverables.map((d, i) => (
                <span key={i} className="plan-card__chip">{d.name}</span>
              ))}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
