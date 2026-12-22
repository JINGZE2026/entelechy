// C6: slim bottom bar with live cost / context / progress metrics from
// `metrics` SSE events (run.progress + run.context_compressed).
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
  if (!metrics || (metrics.totalTokens == null && metrics.elapsedS == null && !metrics.compressions)) {
    return null;
  }
  return (
    <div className="run-metrics" role="status" aria-label="运行指标">
      <span className="run-metrics__dot" data-busy={busy ? "1" : "0"} aria-hidden="true" />
      <span className="run-metrics__item">第 {metrics.iteration ?? 0} 轮</span>
      <span className="run-metrics__item">
        上下文 {fmtTokens(metrics.inputTokens)} · 生成 {fmtTokens(metrics.outputTokens)} · 合计{" "}
        {fmtTokens(metrics.totalTokens)} tokens
      </span>
      <span className="run-metrics__item">费用 ${(metrics.costUsd ?? 0).toFixed(4)}</span>
      <span className="run-metrics__item">耗时 {fmtElapsed(metrics.elapsedS)}</span>
      {metrics.compressions ? (
        <span className="run-metrics__item">上下文已压缩 {metrics.compressions} 次</span>
      ) : null}
    </div>
  );
}
