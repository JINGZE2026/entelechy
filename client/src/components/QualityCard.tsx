import { useState } from "react";
import type { ExecutionReport, TurnQuality } from "../types";
import { Icon } from "../lib/icons";
import { t, tf, useLocale } from "../i18n/strings";

/** C3/C4: 交付质量自检卡片 — rubric 项通过情况 + 执行报告（交付物/来源/工具）。 */
export default function QualityCard({
  quality,
  report,
  streaming,
}: {
  quality: TurnQuality;
  report?: ExecutionReport | null;
  streaming?: boolean;
}) {
  useLocale();
  const [open, setOpen] = useState(false);
  const items = quality.items || [];
  const failed = items.filter((i) => !i.passed);
  const sources = report?.sources || [];
  const deliverables = report?.deliverables || [];
  const tools = report?.tools || {};
  const toolEntries = Object.entries(tools);
  const summary = quality.summary || `${items.length - failed.length}/${items.length}`;

  return (
    <section
      className={`quality-card${quality.passed ? " quality-card--ok" : " quality-card--warn"}${streaming ? " quality-card--live" : ""}`}
      aria-label={t("quality.title")}
    >
      <button
        type="button"
        className="quality-card__head"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="quality-card__ic" aria-hidden="true">
          <Icon name={quality.passed ? "shield" : "alert"} size={15} />
        </span>
        <span className="quality-card__title">
          <b>{t("quality.title")}</b>
          <span className="quality-card__meta">
            {quality.passed ? t("quality.passed") : t("quality.failed")} · {summary} ·{" "}
            {tf("quality.score", { score: Number(quality.score || 0).toFixed(2) })}
          </span>
        </span>
        <Icon name={open ? "chevronDown" : "chevronRight"} size={13} className="quality-card__chev" />
      </button>
      {open && (
        <div className="quality-card__body">
          <ul className="quality-card__items" aria-label={t("quality.itemsAria")}>
            {items.map((item) => (
              <li key={item.id} className={`quality-card__item${item.passed ? " is-pass" : " is-fail"}`}>
                <span className="quality-card__item-ic" aria-hidden="true">
                  <Icon name={item.passed ? "check" : "alert"} size={12} />
                </span>
                <span className="quality-card__item-title">{item.title}</span>
                {item.detail && <span className="quality-card__item-detail">{item.detail}</span>}
              </li>
            ))}
          </ul>
          {quality.llm_review && (
            <div className="quality-card__review">
              <span>{t("quality.review")}</span>
              <p>{quality.llm_review}</p>
            </div>
          )}
          {deliverables.length > 0 && (
            <div className="quality-card__deliverables">
              <span>{t("quality.deliverables")}</span>
              {deliverables.map((d, i) => (
                <span key={i} className="quality-card__chip" title={d.path || d.name || ""}>
                  {d.name || d.path || "file"}
                </span>
              ))}
            </div>
          )}
          {sources.length > 0 && (
            <div className="quality-card__sources">
              <span>{t("quality.sources")}</span>
              <ul>
                {sources.map((url, i) => (
                  <li key={i}>
                    <a href={url} target="_blank" rel="noreferrer noopener">{url}</a>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {(toolEntries.length > 0 || report?.iterations || report?.elapsed_s) && (
            <div className="quality-card__stats">
              {toolEntries.slice(0, 6).map(([name, count]) => (
                <span key={name} className="quality-card__stat">{name} ×{count}</span>
              ))}
              {report?.iterations ? (
                <span className="quality-card__stat">{tf("quality.iterations", { n: report.iterations })}</span>
              ) : null}
              {report?.elapsed_s != null ? (
                <span className="quality-card__stat">{tf("quality.elapsed", { s: Math.round(report.elapsed_s) })}</span>
              ) : null}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
