// C6: slim bottom bar with live cost / context / progress metrics from
// `metrics` SSE events (run.progress + run.context_compressed).
import { t, tf, useLocale } from "../i18n/strings";

export interface RunMetrics {
  iteration?: number;
  inputTokens?: number;
  outputTokens?: number;
  totalTokens?: number;
  costUsd?: number;
  elapsedS?: number;
  compressions?: number;
}

function fmtTokens(n?: number): string {
  if (n == null) return "—";
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
  if (n >= 1000) return `${(n / 1000).toFixed(1)}k`;
  return String(n);
}

function fmtElapsed(s?: number): string {
  if (s == null) return "—";
  if (s < 60) return `${Math.round(s)}s`;
  const m = Math.floor(s / 60);
  const rest = Math.round(s % 60);
  return `${m}m${String(rest).padStart(2, "0")}s`;
}

export default function RunMetricsBar({ metrics, busy }: { metrics: RunMetrics | null; busy: boolean }) {
  useLocale();
  if (!metrics || (metrics.totalTokens == null && metrics.elapsedS == null && !metrics.compressions)) {
    return null;
  }
  return (
    <div className="run-metrics" role="status" aria-label={t("metrics.aria")}>
      <span className="run-metrics__dot" data-busy={busy ? "1" : "0"} aria-hidden="true" />
      <span className="run-metrics__item">{tf("metrics.round", { n: metrics.iteration ?? 0 })}</span>
      <span className="run-metrics__item">
        {tf("metrics.tokens", {
          input: fmtTokens(metrics.inputTokens),
          output: fmtTokens(metrics.outputTokens),
          total: fmtTokens(metrics.totalTokens),
        })}
      </span>
      <span className="run-metrics__item">{tf("metrics.cost", { cost: (metrics.costUsd ?? 0).toFixed(4) })}</span>
      <span className="run-metrics__item">{tf("metrics.elapsed", { elapsed: fmtElapsed(metrics.elapsedS) })}</span>
      {metrics.compressions ? (
        <span className="run-metrics__item">{tf("metrics.compressed", { count: metrics.compressions })}</span>
      ) : null}
    </div>
  );
}
