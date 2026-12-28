import { useCallback, useEffect, useMemo, useState } from "react";
import { Icon } from "../lib/icons";
import { t, tf, useLocale } from "../i18n/strings";
import * as api from "../api";
import type { RunInspectorResp, Scorecard } from "../api";
import type { SessionRunRecord } from "../types";
import ObservabilitySummary from "./ObservabilitySummary";

type Props = {
  onClose: () => void;
  sessionId?: string | null;
};

function formatMs(ms: number | null | undefined): string {
  if (ms == null) return "—";
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)} s`;
  return tf("trace.tool.duration", { ms: String(Math.round(ms)) });
}

function statusLabel(status: string | undefined): string {
  if (status === "succeeded") return t("trace.scorecards.status.succeeded");
  if (status === "failed") return t("trace.scorecards.status.failed");
  return status || t("trace.scorecards.status.other");
}

function qualityLabel(passed: boolean | null | undefined): string {
  if (passed === true) return t("trace.quality.passed");
  if (passed === false) return t("trace.quality.failed");
  return t("trace.quality.none");
}

export default function TracePanel({ onClose, sessionId }: Props) {
  useLocale();
  const [scorecards, setScorecards] = useState<Scorecard[]>([]);
  const [runs, setRuns] = useState<SessionRunRecord[]>([]);
  const [runId, setRunId] = useState("");
  const [inspector, setInspector] = useState<RunInspectorResp | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const inspect = useCallback(async (rawId: string) => {
    const id = rawId.trim();
    if (!id) return;
    setLoading(true);
    setError(null);
    try {
      const data = await api.getRunInspector(id, { includeSchema: true });
      setInspector(data);
      setRunId(id);
    } catch (err: any) {
      setError(tf("trace.error", { error: String(err?.message || err) }));
    } finally {
      setLoading(false);
    }
  }, []);

  const refresh = useCallback(async () => {
    setError(null);
    try {
      const [cards, sessionRuns] = await Promise.all([
        api.getScorecards(),
        sessionId ? api.getSessionRuns(sessionId) : Promise.resolve(null),
      ]);
      setScorecards(cards.scorecards || []);
      const list = sessionRuns?.runs || [];
      setRuns(list);
      if (list.length > 0) {
        void inspect(list[0].run_id);
      } else if (runId) {
        void inspect(runId);
      }
    } catch (err: any) {
      setError(tf("trace.error", { error: String(err?.message || err) }));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionId, inspect]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const summary = inspector?.summary;
  const schema = inspector?.schema || {};
  const scorecardTotals = useMemo(
    () => scorecards.reduce((n, card) => n + (card.tasks?.length || 0), 0),
    [scorecards]
  );

  return (
    <section className="trace-panel" aria-label={t("trace.title")}>
      <header className="trace-panel__head">
        <div>
          <div className="trace-panel__eyebrow">
            <Icon name="trace" size={14} /> {t("trace.eyebrow")}
          </div>
          <h1>{t("trace.title")}</h1>
          <p>{t("trace.subtitle")}</p>
        </div>
        <div className="trace-panel__head-actions">
          <button
            type="button"
            className="iconbtn"
            onClick={() => void refresh()}
            disabled={loading}
            aria-label={t("trace.refresh")}
            title={t("trace.refresh")}
          >
            <Icon name="refresh" size={16} className={loading ? "spin" : ""} />
          </button>
          <button
            type="button"
            className="iconbtn"
            onClick={onClose}
            aria-label={t("trace.close")}
            title={t("trace.close")}
          >
            <Icon name="x" size={16} />
          </button>
        </div>
      </header>

      <ObservabilitySummary sessionId={sessionId} />

      <div className="trace-panel__toolbar">
        <label className="trace-panel__search">
          <Icon name="trace" size={15} />
          <input
            value={runId}
            onChange={(e) => setRunId(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") void inspect(runId);
            }}
            placeholder={t("trace.runId.placeholder")}
            aria-label={t("trace.runId.label")}
          />
        </label>
        <button
          type="button"
          className="trace-panel__primary"
          onClick={() => void inspect(runId)}
          disabled={loading || !runId.trim()}
        >
          {t("trace.inspect")}
        </button>
      </div>

      {runs.length > 0 && (
        <div className="trace-panel__recent" aria-label={t("trace.recent")}>
          <span className="trace-panel__recent-label">{t("trace.recent")}</span>
          {runs.slice(0, 8).map((run) => (
            <button
              type="button"
              key={run.run_id}
              className={`trace-panel__run-chip${runId === run.run_id ? " is-active" : ""}`}
              onClick={() => void inspect(run.run_id)}
              title={run.run_id}
            >
              <code>{run.run_id.slice(-10)}</code>
              <span>{run.status || "—"}</span>
            </button>
          ))}
        </div>
      )}

      {error && (
        <div className="trace-panel__error" role="alert">
          <Icon name="alert" size={14} />
          {error}
        </div>
      )}

      {loading && !inspector && (
        <div className="trace-panel__empty">
          <span>{t("trace.loading")}</span>
        </div>
      )}

      {!loading && !inspector && !error && (
        <div className="trace-panel__empty">
          <div className="trace-panel__empty-icon">
            <Icon name="trace" size={32} />
          </div>
          <b>{t("trace.empty")}</b>
          {!sessionId && <span>{t("trace.noRecent")}</span>}
        </div>
      )}

      {inspector && summary && (
        <>
          <div className="trace-panel__stats">
            <div>
              <b>{summary.turn_count}</b>
              <span>{t("trace.summary.turns")}</span>
            </div>
            <div>
              <b>{summary.tool_call_count}</b>
              <span>{t("trace.summary.tools")}</span>
            </div>
            <div>
              <b>{summary.tool_error_count}</b>
              <span>{t("trace.summary.errors")}</span>
            </div>
            <div>
              <b>{formatMs(summary.total_tool_duration_ms)}</b>
              <span>{t("trace.summary.duration")}</span>
            </div>
            <div>
              <b>{qualityLabel(summary.quality_passed)}</b>
              <span>{t("trace.summary.quality")}</span>
            </div>
            <div>
              <b>{schema.tool_count ?? "—"}</b>
              <span>{t("trace.summary.schema")}</span>
            </div>
          </div>

          {schema.tool_count != null && (
            <div className="trace-panel__schema">
              <h3>{t("trace.schema.title")}</h3>
              <p>
                <span>{tf("trace.schema.tools", { count: String(schema.tool_count) })}</span>
                <span>{tf("trace.schema.chars", { chars: String(schema.serialized_chars ?? 0) })}</span>
                {inspector.spec?.tool_profile && <span>profile: {inspector.spec.tool_profile}</span>}
              </p>
            </div>
          )}

          <div className="trace-panel__section">
            <h2>{t("trace.turns.title")}</h2>
            {inspector.turns.length === 0 && (
              <div className="trace-panel__empty trace-panel__empty--compact">
                {t("trace.turns.empty")}
              </div>
            )}
            {inspector.turns.map((turn) => (
              <article className="trace-turn" key={`${turn.iteration}-${turn.seq ?? 0}`}>
                <header className="trace-turn__head">
                  <strong>{tf("trace.turn", { n: String(turn.iteration) })}</strong>
                  <span>
                    {tf("trace.turn.prompt", { count: String(turn.prompt?.message_count ?? 0) })}
                  </span>
                  <span>{tf("trace.turn.tools", { count: String(turn.tools.length) })}</span>
                  {turn.model_info && typeof turn.model_info.profile === "string" && (
                    <code>{turn.model_info.profile}</code>
                  )}
                  <code className="trace-turn__seq">#{turn.seq ?? "—"}</code>
                </header>

                {(turn.prompt?.messages?.length || 0) > 0 && (
                  <details className="trace-turn__prompt">
                    <summary>{t("trace.turn.messages")}</summary>
                    <ul>
                      {turn.prompt.messages!.map((msg, index) => (
                        <li key={`${msg.seq ?? index}-${msg.role}`}>
                          <span className={`trace-role trace-role--${msg.role}`}>{msg.role}</span>
                          <code>{msg.content_preview || "—"}</code>
                          {msg.tool_calls && msg.tool_calls.length > 0 && (
                            <span className="trace-turn__toolnames">{msg.tool_calls.join(", ")}</span>
                          )}
                        </li>
                      ))}
                    </ul>
                  </details>
                )}

                {turn.tools.length === 0 ? (
                  <p className="trace-turn__notools">{t("trace.turn.noTools")}</p>
                ) : (
                  <ul className="trace-turn__tools">
                    {turn.tools.map((tool, index) => (
                      <li key={tool.invocation_id || `${tool.tool_name}-${index}`}>
                        <div className="trace-tool__row">
                          <strong>{tool.tool_name}</strong>
                          <span className={`trace-tool__status trace-tool__status--${tool.status || "unknown"}`}>
                            {statusLabel(tool.status)}
                          </span>
                          <span className="trace-tool__duration">{formatMs(tool.duration_ms)}</span>
                          {tool.attempt_count != null && tool.attempt_count > 1 && (
                            <span className="trace-tool__attempts">×{tool.attempt_count}</span>
                          )}
                        </div>
                        {tool.arguments_preview && (
                          <div className="trace-tool__io">
                            <span>{t("trace.tool.args")}</span>
                            <code>{tool.arguments_preview}</code>
                          </div>
                        )}
                        {(tool.error || tool.result_preview) && (
                          <div className="trace-tool__io">
                            <span>{tool.error ? t("trace.tool.error") : t("trace.tool.result")}</span>
                            <code>{tool.error || tool.result_preview}</code>
                          </div>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
              </article>
            ))}
          </div>
        </>
      )}

      <div className="trace-panel__section">
        <h2>
          {t("trace.scorecards.title")}
          {scorecards.length > 0 && (
            <small> · {tf("trace.scorecards.tasks", { count: String(scorecardTotals) })}</small>
          )}
        </h2>
        {scorecards.length === 0 ? (
          <div className="trace-panel__empty trace-panel__empty--compact">
            {t("trace.scorecards.empty")}
          </div>
        ) : (
          <div className="trace-scorecards">
            {scorecards.map((card) => (
              <article className="trace-scorecard" key={card.label}>
                <header>
                  <strong>{card.label}</strong>
                  {card.suite && <span>{card.suite}</span>}
                  <b>
                    {card.overall_score != null
                      ? `${(card.overall_score * 100).toFixed(1)}%`
                      : t("trace.quality.none")}
                  </b>
                </header>
                <p className="trace-scorecard__meta">
                  <span>{t("trace.scorecards.overall")}</span>
                  {card.version && <code>v{card.version}</code>}
                  {card.model && <span>{card.model}</span>}
                </p>
                <ul>
                  {(card.tasks || []).map((task, index) => (
                    <li key={`${task.id || index}-${index}`}>
                      <span>{task.id || "—"}</span>
                      <span className={`trace-task__status trace-task__status--${task.status || "other"}`}>
                        {statusLabel(task.status)}
                      </span>
                      {task.score != null && <code>{Number(task.score).toFixed(2)}</code>}
                      {task.elapsed_s != null && <small>{Number(task.elapsed_s).toFixed(1)}s</small>}
                    </li>
                  ))}
                </ul>
              </article>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}
