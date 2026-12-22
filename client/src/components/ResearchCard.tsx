import { useState } from "react";
import type { Turn } from "../types";
import { Icon } from "../lib/icons";
import { getApiBase, rerunResearchFacet, type FacetRerunResult } from "../api";

const TIER_LABELS: Record<string, string> = {
  official: "官方/学术",
  authoritative_media: "权威媒体",
  general: "一般来源",
  unknown: "未知来源",
};

export default function ResearchCard({ research: r }: { research: NonNullable<Turn["research"]> }) {
  const [retrying, setRetrying] = useState<string | null>(null);
  const [rerun, setRerun] = useState<FacetRerunResult | null>(null);
  const [rerunError, setRerunError] = useState<string | null>(null);

  async function handleRerun(facet: string) {
    if (retrying) return;
    setRetrying(facet);
    setRerunError(null);
    try {
      const res = await rerunResearchFacet(facet, 4);
      setRerun(res);
    } catch (err) {
      setRerunError(err instanceof Error ? err.message : "重跑失败，请稍后再试");
    } finally {
      setRetrying(null);
    }
  }

  if (r.running) {
    return (
      <div className="report report--run" role="status" aria-live="polite">
        <div className="report__run-head">
          <span className="report__run-dot" />
          <span className="report__run-label">深度研究</span>
          <span className="report__run-detail">{r.detail || "研究中…"}</span>
          <span className="report__run-spin" />
        </div>
        {r.phase === "facet" && (
          <div className="report__facets">
            {(r.facets.length ? r.facets : [r.topic]).map((f, i) => (
              <span key={i} className="facet-chip">{f}</span>
            ))}
          </div>
        )}
      </div>
    );
  }

  const sources = r.sources || [];
  const audit = r.citationAudit;
  const downloads: { label: string; url: string }[] = [];
  if (r.url) downloads.push({ label: "Markdown", url: r.url });
  if (r.docx?.url) downloads.push({ label: "Word", url: r.docx.url });
  if (r.pptx?.url) downloads.push({ label: "PPT", url: r.pptx.url });

  return (
    <div className="report">
      <div className="report__head">
        <span className="report__ic"><Icon name="search" size={15} /></span>
        <div className="report__title">
          <b>深度研究报告 · {r.topic}</b>
          <span className="report__meta">
            {r.facets.length} 个研究角度 · {sources.length} 个来源
            {r.sourceSummary && r.sourceSummary.authoritative > 0
              ? `（${r.sourceSummary.authoritative} 个权威来源）`
              : ""}
            {audit ? ` · ${audit.verified_count}/${audit.cited_count} 引用已核验` : ""}
            {audit?.claim_coverage && audit.claim_coverage.total_claims > 0
              ? ` · 要点引用 ${audit.claim_coverage.cited_claims}/${audit.claim_coverage.total_claims}`
              : ""}
            {" · "}{r.duration}s
          </span>
        </div>
        <div className="report__downloads">
          {downloads.map((d) => (
            <a
              key={d.label}
              className="report__dl"
              href={`${getApiBase()}${d.url}`}
              target="_blank"
              rel="noreferrer"
            >
              <Icon name="download" size={13} /> {d.label}
            </a>
          ))}
        </div>
      </div>

      {(audit || r.reportComplete === false) && (
        <div className="report__badges">
          {audit && (
            <span className={`report__badge${audit.grounded ? " is-ok" : " is-warn"}`}>
              {audit.grounded
                ? `引用核验通过 ${audit.verified_count}/${audit.cited_count}`
                : `有 ${audit.unverified?.length || 0} 条引用待核实`}
            </span>
          )}
          {audit?.claim_coverage && audit.claim_coverage.total_claims > 0 && (
            <span className={`report__badge${audit.claim_coverage.coverage >= 0.6 ? " is-ok" : " is-warn"}`}>
              要点引用覆盖 {Math.round(audit.claim_coverage.coverage * 100)}%
            </span>
          )}
          {audit?.claim_support && audit.claim_support.checked > 0 && (
            <span className={`report__badge${audit.claim_support.unsupported > 0 ? " is-warn" : " is-ok"}`}>
              观点支持 {audit.claim_support.supported}/{audit.claim_support.checked}
            </span>
          )}
          {r.reportComplete === false && (
            <span className="report__badge is-warn">报告可能未完整生成，建议重试</span>
          )}
        </div>
      )}

      {r.facets.length > 0 && (
        <div className="report__facets">
          {r.facets.map((f, i) => (
            <span key={i} className="report__facet-row">
              <span className="facet-chip">{f}</span>
              <button
                type="button"
                className="report__facet-btn"
                disabled={retrying !== null}
                onClick={() => handleRerun(f)}
              >
                {retrying === f ? "重跑中…" : "重跑"}
              </button>
            </span>
          ))}
        </div>
      )}

      {rerunError && <div className="report__rerun-error" role="alert">{rerunError}</div>}
      {rerun && (
        <div className="report__rerun" aria-live="polite">
          <div className="report__rerun-head">
            <b>补充研究 · {rerun.facet}</b>
            <span>{rerun.rounds} 轮检索 · {rerun.sources.length} 个来源</span>
          </div>
          <div className="report__rerun-body">{rerun.findings}</div>
          {rerun.sources.length > 0 && (
            <ul className="report__rerun-sources">
              {rerun.sources.map((s, i) => (
                <li key={`${s.url}-${i}`}>
                  <a href={s.url} target="_blank" rel="noreferrer">{s.title || s.url}</a>
                  {s.quality?.tier && (
                    <span className={`report__tier report__tier--${s.quality.tier}`}>
                      {TIER_LABELS[s.quality.tier] || "来源"}{s.quality.score ? ` ${s.quality.score}/5` : ""}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {(r.evidenceLedger?.length || 0) > 0 && (
        <details className="report__evidence">
          <summary>证据核对表（{r.evidenceLedger!.length} 条要点）</summary>
          <ul>
            {r.evidenceLedger!.map((item, i) => (
              <li key={i}>
                <span className="report__claim">{item.claim}</span>
                <span className="report__claim-src">
                  {item.section ? `§${item.section} · ` : ""}
                  {item.sources.map((s, j) => (
                    <a key={j} href={s.url} target="_blank" rel="noreferrer">
                      {s.title || s.url}
                    </a>
                  ))}
                </span>
              </li>
            ))}
          </ul>
        </details>
      )}

      {sources.length > 0 && (
        <details className="report__sources" open={sources.length <= 4}>
          <summary>参考来源（{sources.length}）</summary>
          <ul>
            {sources.map((s, i) => {
              const q = s.quality;
              return (
                <li key={`${s.url}-${i}`}>
                  <a href={s.url} target="_blank" rel="noreferrer">
                    {s.title || s.url}
                  </a>
                  {q && (
                    <span className={`report__tier report__tier--${q.tier || "general"}`}>
                      {TIER_LABELS[q.tier || "general"] || "来源"}{q.score ? ` ${q.score}/5` : ""}
                    </span>
                  )}
                </li>
              );
            })}
          </ul>
        </details>
      )}
    </div>
  );
}
