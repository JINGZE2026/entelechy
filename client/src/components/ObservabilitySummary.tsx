import { useCallback, useEffect, useState } from "react";
import * as api from "../api";
import type { ObservabilitySummaryResp } from "../types";
import { Icon } from "../lib/icons";
import { t, tf, useLocale } from "../i18n/strings";
import { fmtMoney, fmtTokens } from "../lib/util";

function percent(value: number | undefined | null): string {
  const n = Number(value || 0);
  return `${(n * 100).toFixed(1)}%`;
}

function meterWidth(ratio: number | undefined | null): string {
  return `${Math.max(0, Math.min(100, Math.round((ratio || 0) * 100)))}%`;
}

export default function ObservabilitySummary({ sessionId }: { sessionId?: string | null }) {
  useLocale();
  const [data, setData] = useState<ObservabilitySummaryResp | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [dailyCost, setDailyCost] = useState("");
  const [dailyTokens, setDailyTokens] = useState("");
  const [budgetAction, setBudgetAction] = useState<"warn" | "block">("warn");
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const next = await api.getObservability(sessionId);
      setData(next);
      setError(null);
      if (!dirty) {
        const limits = next.budget.limits;
        setDailyCost(limits.daily_cost_usd == null ? "" : String(limits.daily_cost_usd));
        setDailyTokens(limits.daily_token_limit == null ? "" : String(limits.daily_token_limit));
        setBudgetAction(limits.budget_action === "block" ? "block" : "warn");
      }
    } catch (err: any) {
      setError(String(err?.message || err));
    } finally {
      setLoading(false);
    }
  }, [dirty, sessionId]);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => { void load(); }, 8000);
    return () => window.clearInterval(timer);
  }, [load]);

  const saveBudget = async () => {
    setSaving(true);
    setNotice(null);
    try {
      const costLimit = dailyCost.trim() === "" ? null : Number(dailyCost);
      const tokenLimit = dailyTokens.trim() === "" ? null : Math.round(Number(dailyTokens));
      if (costLimit != null && (!Number.isFinite(costLimit) || costLimit < 0)) {
        throw new Error(t("observ.dailyCostLimit"));
      }
      if (tokenLimit != null && (!Number.isFinite(tokenLimit) || tokenLimit < 1000)) {
        throw new Error(t("observ.dailyTokenLimit"));
      }
      const res = await api.updateBudgetConfig({
        daily_cost_usd: costLimit,
        daily_token_limit: tokenLimit,
        budget_action: budgetAction,
        budget_warn_ratio: data?.budget.limits.budget_warn_ratio ?? 0.8,
      });
      setDirty(false);
      setNotice(t("observ.saved"));
      setData((prev) => prev ? { ...prev, budget: { ...prev.budget, ...res.status } } : prev);
    } catch (err: any) {
      setError(tf("observ.saveFailed", { error: String(err?.message || err) }));
    } finally {
      setSaving(false);
    }
  };

  const budget = data?.budget;
  const today = data?.cost.today;
  const budgetKey = budget?.status === "block"
    ? "observ.budget.block"
    : budget?.status === "warn" ? "observ.budget.warn" : "observ.budget.ok";
  const models = data ? Object.entries(data.cost.by_model || {}).slice(0, 6) : [];
  const runs = data?.runs.recent || [];
  const statusEntries = data ? Object.entries(data.runs.by_status || {}) : [];

  return (
    <section className="observability-summary" aria-label={t("observ.title")}>
      <div className="observability-summary__head">
        <div>
          <h2><Icon name="zap" size={15} /> {t("observ.title")}</h2>
          <p>{t("observ.subtitle")}</p>
        </div>
        <button
          type="button"
          className="chip"
          onClick={() => void load()}
          disabled={loading}
          aria-label={t("observ.refresh")}
          title={t("observ.refresh")}
        >
          <Icon name="refresh" size={13} className={loading ? "spin" : ""} />
        </button>
      </div>
      {error && <div className="observability-summary__error" role="alert">{error}</div>}
      {notice && <div className="observability-summary__notice" role="status">{notice}</div>}
      {!data && !error && <div className="observability-summary__empty">{t("trace.loading")}</div>}
      {data && today && budget && (
        <>
          <div className={`observ-budget observ-budget--${budget.status}`}>
            <span className="observ-budget__badge">{t(budgetKey)}</span>
            <span className="observ-budget__label">{t("observ.budget")}</span>
            {budget.reasons?.length > 0 && <code>{budget.reasons.join(", ")}</code>}
            <span className="observ-budget__scorecards">
              {t("observ.scorecards")}: {data.scorecards.count}
            </span>
          </div>
          <div className="observ-grid">
            <div className="observ-card">
              <span className="observ-card__label">{t("observ.todayCost")}</span>
              <b>{fmtMoney(today.cost_usd)}</b>
              <small>
                {budget.limits.daily_cost_usd == null
                  ? t("observ.unlimited")
                  : `/ ${fmtMoney(budget.limits.daily_cost_usd)}`}
              </small>
              {budget.limits.daily_cost_usd != null && (
                <div className="meter" aria-label={t("observ.todayCost")}>
                  <i style={{ width: meterWidth(budget.ratios.daily_cost) }} />
                </div>
              )}
            </div>
            <div className="observ-card">
              <span className="observ-card__label">{t("observ.todayTokens")}</span>
              <b>{fmtTokens(today.total_tokens)}</b>
              <small>
                {budget.limits.daily_token_limit == null
                  ? t("observ.unlimited")
                  : `/ ${fmtTokens(budget.limits.daily_token_limit)}`}
              </small>
              {budget.limits.daily_token_limit != null && (
                <div className="meter" aria-label={t("observ.todayTokens")}>
                  <i style={{ width: meterWidth(budget.ratios.daily_tokens) }} />
                </div>
              )}
            </div>
            <div className="observ-card">
              <span className="observ-card__label">{t("observ.cacheHit")}</span>
              <b>{percent(today.cache_hit_rate)}</b>
              <small>{fmtTokens(today.cache_hit_tokens)} / {fmtTokens(today.cache_hit_tokens + today.cache_miss_tokens)}</small>
            </div>
            <div className="observ-card">
              <span className="observ-card__label">{t("observ.totalCalls")}</span>
              <b>{today.calls}</b>
              <small>{fmtTokens(today.total_tokens)}</small>
            </div>
          </div>

          <div className="observ-budget-form">
            <label>
              <span>{t("observ.dailyCostLimit")}</span>
              <input
                type="number"
                min="0"
                step="0.01"
                value={dailyCost}
                placeholder={t("observ.unlimited")}
                onChange={(e) => { setDailyCost(e.target.value); setDirty(true); }}
              />
            </label>
            <label>
              <span>{t("observ.dailyTokenLimit")}</span>
              <input
                type="number"
                min="1000"
                step="1000"
                value={dailyTokens}
                placeholder={t("observ.unlimited")}
                onChange={(e) => { setDailyTokens(e.target.value); setDirty(true); }}
              />
            </label>
            <label>
              <span>{t("observ.action")}</span>
              <select
                value={budgetAction}
                onChange={(e) => { setBudgetAction(e.target.value === "block" ? "block" : "warn"); setDirty(true); }}
              >
                <option value="warn">{t("observ.action.warn")}</option>
                <option value="block">{t("observ.action.block")}</option>
              </select>
            </label>
            <button type="button" className="chip chip--primary" onClick={() => void saveBudget()} disabled={saving}>
              {t("observ.saveBudget")}
            </button>
          </div>

          <div className="observ-columns">
            <div className="observ-col">
              <h3>{t("observ.byModel")}</h3>
              {models.length === 0 && <div className="observability-summary__empty">{t("observ.noData")}</div>}
              {models.map(([name, info]) => (
                <div className="kv" key={name}>
                  <span className="kv__k">{name}</span>
                  <span className="kv__v">{fmtTokens(info.total_tokens || 0)} · {fmtMoney(info.cost_usd || 0)}</span>
                </div>
              ))}
            </div>
            <div className="observ-col">
              <h3>{t("observ.runs")}</h3>
              {statusEntries.length === 0 && <div className="observability-summary__empty">{t("observ.noData")}</div>}
              <div className="observ-status-chips">
                {statusEntries.map(([status, count]) => (
                  <span className="chip" key={status}>{status} · {count}</span>
                ))}
              </div>
              <h3>{t("observ.recentRuns")}</h3>
              {runs.length === 0 && <div className="observability-summary__empty">{t("observ.noData")}</div>}
              {runs.slice(0, 5).map((run) => (
                <div className="observ-run" key={run.run_id}>
                  <code>{run.run_id.slice(-10)}</code>
                  <span>{run.status || "—"}</span>
                  <small>{fmtTokens(run.total_tokens)} · {percent(run.cache_hit_rate)}</small>
                </div>
              ))}
            </div>
          </div>
        </>
      )}
    </section>
  );
}
