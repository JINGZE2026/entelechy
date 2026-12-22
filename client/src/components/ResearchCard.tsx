import { useState } from "react";
import type { Turn } from "../types";
import { Icon } from "../lib/icons";
import { getApiBase, rerunResearchFacet, type FacetRerunResult } from "../api";
import { t, tf, useLocale } from "../i18n/strings";

function tierLabel(tier: string): string {
  if (tier === "official") return t("research.tier.official");
  if (tier === "authoritative_media") return t("research.tier.authoritative_media");
  if (tier === "general") return t("research.tier.general");
  if (tier === "unknown") return t("research.tier.unknown");
  return t("research.tier.source");
}

export default function ResearchCard({ research: r }: { research: NonNullable<Turn["research"]> }) {
  useLocale();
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
      setRerunError(err instanceof Error ? err.message : t("research.rerunFailed"));
    } finally {
      setRetrying(null);
    }
  }

  if (r.running) {
    return (
      <div className="report report--run" role="status" aria-live="polite">
        <div className="report__run-head">
          <span className="report__run-dot" />
          <span className="report__run-label">{t("research.runningTitle")}</span>
          <span className="report__run-detail">{r.detail || t("research.researching")}</span>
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

  const metaParts = [
    tf("research.meta.angles", { count: r.facets.length }),
    tf("research.meta.sources", { count: sources.length }),
  ];
  let metaPrefix = "";
  if (r.sourceSummary && r.sourceSummary.authoritative > 0) {
    metaPrefix = tf("research.meta.authoritative", { count: r.sourceSummary.authoritative });
  }
  const metaAudit: string[] = [];
  if (audit) metaAudit.push(tf("research.meta.verified", { verified: audit.verified_count, total: audit.cited_count }));
  if (audit?.claim_coverage && audit.claim_coverage.total_claims > 0) {
    metaAudit.push(tf("research.meta.claims", {
      cited: audit.claim_coverage.cited_claims,
      total: audit.claim_coverage.total_claims,
    }));
  }

  return (
    <div className="report">
      <div className="report__head">
        <span className="report__ic"><Icon name="search" size={15} /></span>
        <div className="report__title">
          <b>{tf("research.reportTitle", { topic: r.topic })}</b>
          <span className="report__meta">
            {metaParts.join(" · ")}
            {metaPrefix}
            {metaAudit.length > 0 ? ` · ${metaAudit.join(" · ")}` : ""}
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
                ? tf("research.badge.groundedOk", { verified: audit.verified_count, total: audit.cited_count })
                : tf("research.badge.groundedWarn", { count: audit.unverified?.length || 0 })}
            </span>
          )}
          {audit?.claim_coverage && audit.claim_coverage.total_claims > 0 && (
            <span className={`report__badge${audit.claim_coverage.coverage >= 0.6 ? " is-ok" : " is-warn"}`}>
              {tf("research.badge.coverage", { pct: Math.round(audit.claim_coverage.coverage * 100) })}
            </span>
          )}
          {audit?.claim_support && audit.claim_support.checked > 0 && (
            <span className={`report__badge${audit.claim_support.unsupported > 0 ? " is-warn" : " is-ok"}`}>
              {tf("research.badge.support", {
                supported: audit.claim_support.supported,
                checked: audit.claim_support.checked,
              })}
            </span>
          )}
          {r.reportComplete === false && (
            <span className="report__badge is-warn">{t("research.badge.incomplete")}</span>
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
                {retrying === f ? t("research.rerunning") : t("research.rerun")}
              </button>
            </span>
          ))}
        </div>
      )}

      {rerunError && <div className="report__rerun-error" role="alert">{rerunError}</div>}
      {rerun && (
        <div className="report__rerun" aria-live="polite">
          <div className="report__rerun-head">
            <b>{tf("research.supplementTitle", { facet: rerun.facet })}</b>
            <span>{tf("research.supplementMeta", { rounds: rerun.rounds, sources: rerun.sources.length })}</span>
          </div>
          <div className="report__rerun-body">{rerun.findings}</div>
          {rerun.sources.length > 0 && (
            <ul className="report__rerun-sources">
              {rerun.sources.map((s, i) => (
                <li key={`${s.url}-${i}`}>
                  <a href={s.url} target="_blank" rel="noreferrer">{s.title || s.url}</a>
                  {s.quality?.tier && (
                    <span className={`report__tier report__tier--${s.quality.tier}`}>
                      {tierLabel(s.quality.tier)}{s.quality.score ? ` ${s.quality.score}/5` : ""}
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
          <summary>{tf("research.evidenceSummary", { count: r.evidenceLedger!.length })}</summary>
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
          <summary>{tf("research.sourcesSummary", { count: sources.length })}</summary>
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
                      {tierLabel(q.tier || "general")}{q.score ? ` ${q.score}/5` : ""}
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
