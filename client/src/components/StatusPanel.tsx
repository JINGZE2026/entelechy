import { useEffect, useMemo, useState } from "react";
import { Icon } from "../lib/icons";
import type { ConfigResp, CostResp, SkillItem, ToolInfo } from "../types";
import { fmtTokens, fmtMoney } from "../lib/util";
import InspectorBrowser from "./InspectorBrowser";
import ArtifactsTab from "./workbench/ArtifactsTab";
import FilesTab from "./workbench/FilesTab";
import ChangesTab from "./workbench/ChangesTab";
import TerminalTab from "./workbench/TerminalTab";
import { getTraceHistory, type PermissionStatus, type SandboxStatus, type TraceSummary, type WorkspaceTrustStatus } from "../api";
import { t, tf, useLocale, localeTag, type StringKey } from "../i18n/strings";

interface Props {
  config: ConfigResp | null;
  tools: ToolInfo[];
  skills: SkillItem[];
  cost: CostResp | null;
  toast: (msg: string, kind?: "ok" | "err" | "info") => void;
  onReconnect: () => void;
  onClose: () => void;
  width: number;
  permission: PermissionStatus | null;
  onPermissionModeChange: (mode: PermissionStatus["mode"]) => void;
  sandbox?: SandboxStatus | null;
  workspaceTrust?: WorkspaceTrustStatus | null;
  onSetWorkspaceTrust?: (trusted: boolean) => void;
  onOpenTrace?: () => void;
  sessionId?: string | null;
  folder?: string;
  onOpenView?: (view: "files" | "code" | "trace") => void;
  tab?: WorkbenchTab;
  onTabChange?: (tab: WorkbenchTab) => void;
  browserRequest?: { url: string; nonce: number } | null;
  runSummary?: {
    busy: boolean;
    activeRunId?: string | null;
    phase?: string;
    turns: number;
    tools: number;
    pending: number;
    task?: string;
  };
  onQuoteToChat?: (text: string) => void;
}

const CAT_ICON: Record<string, string> = {
  搜索: "search", 文件: "book", 代码: "code", 记忆: "db", 网络: "arrowDown",
  推理: "brain", 系统: "settings", 工具: "tool", 数据: "layers",
};

export type WorkbenchTab = "monitor" | "artifacts" | "browser" | "files" | "changes" | "terminal";
type Tab = WorkbenchTab;

const WORKBENCH_TABS: { id: Tab; labelKey: StringKey; icon: string }[] = [
  { id: "artifacts", labelKey: "status.tab.artifacts", icon: "layers" },
  { id: "monitor", labelKey: "status.tab.monitor", icon: "zap" },
  { id: "browser", labelKey: "status.tab.browser", icon: "globe" },
  { id: "files", labelKey: "status.tab.files", icon: "folder" },
  { id: "changes", labelKey: "status.tab.changes", icon: "code" },
  { id: "terminal", labelKey: "status.tab.terminal", icon: "terminal" },
];

export default function StatusPanel({
  config,
  tools,
  skills,
  cost,
  permission,
  onPermissionModeChange,
  sandbox,
  workspaceTrust,
  onSetWorkspaceTrust,
  onOpenTrace,
  toast,
  onReconnect,
  onClose,
  width,
  sessionId,
  folder,
  onOpenView,
  tab: controlledTab,
  onTabChange,
  browserRequest,
  runSummary,
  onQuoteToChat,
}: Props) {
  useLocale();
  const [internalTab, setInternalTab] = useState<WorkbenchTab>("artifacts");
  const tab = controlledTab ?? internalTab;
  const setTab = onTabChange ?? setInternalTab;
  const phaseKeys: Record<string, StringKey> = {
    understanding: "status.phase.understanding", planning: "status.phase.planning", authorization: "status.phase.authorization", executing: "status.phase.executing",
    verifying: "status.phase.verifying", delivering: "status.phase.delivering", completed: "status.phase.completed", failed: "status.phase.failed",
    paused: "status.phase.paused", waiting: "status.phase.waiting", cancelled: "status.phase.cancelled", budget_exceeded: "status.phase.budgetExceeded", unknown: "status.phase.unknown",
  };
  const phaseLabel = (phase?: string): string => (phase && phaseKeys[phase] ? t(phaseKeys[phase]) : "");
  const [traces, setTraces] = useState<TraceSummary[]>([]);
  const [traceTotal, setTraceTotal] = useState(0);
  const [expandedTraceId, setExpandedTraceId] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    const load = () => getTraceHistory(10).then((r) => {
      if (!alive) return;
      setTraces(r.items || []);
      setTraceTotal(r.total);
    }).catch(() => {});
    load();
    const timer = window.setInterval(load, 5000);
    return () => { alive = false; window.clearInterval(timer); };
  }, []);

  const trace = traces[0] || null;

  const permissionActionKeys: Record<string, StringKey> = {
    file_read: "status.action.fileRead", file_write: "status.action.fileWrite", file_delete: "status.action.fileDelete",
    command_exec: "status.action.commandExec", code_exec: "status.action.codeExec", web_search: "status.action.webSearch",
    web_fetch: "status.action.webFetch", tool_call: "status.action.toolCall",
  };
  const permissionActionLabel = (action: string): string => (permissionActionKeys[action] ? t(permissionActionKeys[action]) : action);

  const byCat = useMemo(() => {
    const m = new Map<string, ToolInfo[]>();
    for (const t of tools) {
      const arr = m.get(t.category) || [];
      arr.push(t);
      m.set(t.category, arr);
    }
    return [...m.entries()].sort((a, b) => b[1].length - a[1].length);
  }, [tools]);
  const bySource = useMemo(() => {
    const counts = new Map<string, number>();
    for (const tool of tools) {
      const source = tool.source || "builtin";
      counts.set(source, (counts.get(source) || 0) + 1);
    }
    return [...counts.entries()].sort((a, b) => b[1] - a[1]);
  }, [tools]);

  return (
    <aside className="inspector" style={{ width }}>
      <div className="inspector__head">
        <div>
          <div className="inspector__eyebrow">WORKBENCH</div>
          <div className="inspector__title">{t("status.title")}</div>
        </div>
        <div className="inspector__actions">
          <span className="inspector__live"><i /> {t("status.live")}</span>
          <button type="button" className="inspector__close" onClick={onClose} aria-label={t("status.collapse")} title={t("status.collapse")}>
            <Icon name="panelRight" size={15} />
          </button>
        </div>
      </div>
      <div className="tabs" role="tablist" aria-label={t("status.tabsAria")}>
        {WORKBENCH_TABS.map((item) => (
          <button
            type="button"
            key={item.id}
            role="tab"
            aria-selected={tab === item.id}
            className={`tab ${tab === item.id ? "active" : ""}`}
            onClick={() => setTab(item.id)}
          >
            <Icon name={item.icon} size={13} /> {t(item.labelKey)}
          </button>
        ))}
      </div>

      <div className="insp-body">
        {!config && (
          <div className="inspector__offline" role="status">
            <div className="inspector__offline-icon"><Icon name="refresh" size={16} /></div>
            <div className="inspector__offline-title">{t("status.offline.title")}</div>
            <div className="inspector__offline-copy">{t("status.offline.copy")}</div>
            <button type="button" className="inspector__offline-action" onClick={onReconnect}>
              <Icon name="refresh" size={13} />
              {t("status.offline.reconnect")}
            </button>
          </div>
        )}
        {tab === "monitor" && (
          <>
            {runSummary && (
              <div className="monitor-summary" aria-label={t("status.summary.aria")}>
                <div className="monitor-summary__head">
                  <span className="monitor-summary__title"><Icon name="zap" size={13} /> {t("status.summary.current")}</span>
                  <span className={`monitor-summary__state${runSummary.busy ? " is-run" : ""}`}>
                    {runSummary.busy
                      ? (runSummary.phase
                          ? tf("status.summary.runningPhase", { phase: phaseLabel(runSummary.phase) || runSummary.phase })
                          : t("status.summary.running"))
                      : t("status.summary.idle")}
                  </span>
                </div>
                {runSummary.task && (
                  <div className="monitor-summary__task">
                    <span>{t("status.currentTask")}</span>
                    <p title={runSummary.task}>{runSummary.task}</p>
                  </div>
                )}
                <div className="monitor-summary__stats">
                  <div><b>{runSummary.turns}</b><span>{t("status.stat.turns")}</span></div>
                  <div><b>{runSummary.tools}</b><span>{t("status.stat.toolCalls")}</span></div>
                  <div><b>{runSummary.pending}</b><span>{t("status.stat.pending")}</span></div>
                  <div><b>{phaseLabel(runSummary.phase) || "—"}</b><span>{t("status.stat.phase")}</span></div>
                </div>
              </div>
            )}
            <details className="insp-fold">
              <summary className="insp-fold__summary">
                <Icon name="sliders" size={13} />
                <span className="insp-fold__title">{t("status.debug.title")}</span>
                <small>{t("status.debug.sub")}</small>
                <Icon name="chevronDown" size={12} className="insp-fold__chev" />
              </summary>
              <div className="insp-fold__body">
                {config ? (
                  <>
                    <div className="kv"><span className="kv__k">Provider</span><span className="kv__v accent">{config.llm.provider}</span></div>
                    <div className="kv"><span className="kv__k">Model</span><span className="kv__v accent">{config.llm.model}</span></div>
                    <div className="kv"><span className="kv__k">Base URL</span><span className="kv__v" title={config.llm.base_url}>{config.llm.base_url}</span></div>
                    <div className="kv"><span className="kv__k">Max Tokens</span><span className="kv__v">{config.llm.max_tokens}</span></div>
                    <div className="kv"><span className="kv__k">{t("status.runtime.temperature")}</span><span className="kv__v">{config.llm.temperature}</span></div>
                  </>
                ) : <div className="empty-insp">{t("status.notConnected")}</div>}
                {runSummary?.activeRunId && (
                  <div className="kv"><span className="kv__k">Run</span><span className="kv__v"><code>{runSummary.activeRunId.slice(0, 18)}</code></span></div>
                )}
                {permission && (
                  <>
                    <div className="permission-audit__head">
                      <span>{t("status.perm.recent")}</span><span>{tf("status.perm.records", { count: permission.audit_count })}</span>
                    </div>
                    {permission.recent_audit?.length ? (
                      <div className="permission-audit" aria-label={t("status.perm.auditAria")}>
                        {permission.recent_audit.slice(0, 6).map((entry, index) => (
                          <div className="permission-audit__item" key={`${entry.timestamp}-${index}`}>
                            <span className={`permission-audit__dot${entry.allowed ? " is-allowed" : " is-denied"}`} aria-hidden />
                            <span className="permission-audit__action">{permissionActionLabel(entry.action)}</span>
                            <span className="permission-audit__target" title={entry.target}>{entry.target || "—"}</span>
                          </div>
                        ))}
                      </div>
                    ) : <div className="permission-audit__empty">{t("status.perm.empty")}</div>}
                  </>
                )}
              </div>
            </details>

            <details className="insp-fold insp-fold--advanced">
              <summary className="insp-fold__summary">
                <Icon name="shield" size={13} />
                <span className="insp-fold__title">{t("status.monitor.advanced")}</span>
                <small>{t("status.monitor.advancedSub")}</small>
                <Icon name="chevronDown" size={12} className="insp-fold__chev" />
              </summary>
              <div className="insp-fold__body insp-fold__body--stack">
            <div className="insp-section insp-permissions">
              <div className="insp-h"><Icon name="shield" size={13} /> {t("status.section.permissions")}</div>
              {permission ? (
                <>
                  <label className="permission-mode">
                    <span>{t("status.perm.mode")}</span>
                    <select value={permission.mode} onChange={(e) => onPermissionModeChange(e.target.value as PermissionStatus["mode"])}>
                      <option value="suggest">{t("status.perm.mode.suggest")}</option>
                      <option value="auto_edit">{t("status.perm.mode.autoEdit")}</option>
                      <option value="full_auto">{t("status.perm.mode.fullAuto")}</option>
                      <option value="plan">{t("status.perm.mode.plan")}</option>
                    </select>
                  </label>
                  {permission.mode === "full_auto" && (
                    <div className="permission-risk" role="note">
                      <Icon name="shieldAlert" size={13} />
                      <span>{t("status.perm.risk.fullAuto")}</span>
                    </div>
                  )}
                  {(sandbox || workspaceTrust) && (
                    <div className="permission-safety">
                      {sandbox && typeof sandbox.available === "boolean" && (
                        <div className="kv">
                          <span className="kv__k">{t("perm.sandbox.label")}</span>
                          <span className={`kv__v${sandbox.available && !sandbox.degraded ? " ok" : " danger"}`}>
                            {sandbox.available && !sandbox.degraded
                              ? tf("perm.sandbox.available", { backend: sandbox.backend || "seatbelt" })
                              : sandbox.degraded
                                ? tf("perm.sandbox.degraded", { reason: sandbox.reason || "—" })
                                : tf("perm.sandbox.unavailable", { reason: sandbox.reason || "—" })}
                          </span>
                        </div>
                      )}
                      {sandbox && typeof sandbox.available === "boolean" && (
                        <div className="kv">
                          <span className="kv__k">{t("perm.sandbox.network")}</span>
                          <span className="kv__v">
                            {sandbox.network_default === false || sandbox.network_default === "deny"
                              ? t("perm.sandbox.networkOff")
                              : t("perm.sandbox.networkOn")}
                          </span>
                        </div>
                      )}
                      {workspaceTrust && (
                        <div className="kv permission-workspace">
                          <span className="kv__k">{t("perm.workspace.label")}</span>
                          <span className={`kv__v${workspaceTrust.trusted ? " ok" : " danger"}`}>
                            {workspaceTrust.trusted ? t("perm.workspace.trusted") : t("perm.workspace.untrusted")}
                          </span>
                          {onSetWorkspaceTrust && (
                            <button type="button" className="chip permission-workspace__btn" onClick={() => onSetWorkspaceTrust(!workspaceTrust.trusted)}>
                              {workspaceTrust.trusted ? t("perm.workspace.untrust") : t("perm.workspace.trust")}
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  )}
                  <div className="kv"><span className="kv__k">{t("status.perm.denied")}</span><span className="kv__v">{permission.denied_count}</span></div>
                  <div className="kv"><span className="kv__k">{t("status.perm.approved")}</span><span className="kv__v">{permission.approved_count}</span></div>
                  <div className="kv"><span className="kv__k">{t("status.perm.rules")}</span><span className="kv__v">{permission.rules_count}</span></div>
                </>
              ) : <div className="empty-insp">{t("status.notConnected")}</div>}
            </div>

            <div className="insp-section insp-trace">
              <div className="insp-h">
                <Icon name="zap" size={13} /> {t("status.section.observe")} <span className="trace-count">{tf("status.observe.history", { count: traceTotal })}</span>
                {onOpenTrace && (
                  <button type="button" className="chip trace-open" onClick={onOpenTrace}>
                    <Icon name="trace" size={12} /> {t("status.perm.openTrace")}
                  </button>
                )}
              </div>
              {trace ? (
                <>
                  <div className="kv"><span className="kv__k">{t("status.observe.recentTask")}</span><span className="kv__v">{trace.session_id.slice(0, 14)}</span></div>
                  <div className="kv"><span className="kv__k">{t("status.observe.duration")}</span><span className="kv__v accent">{trace.total_duration_ms == null ? "—" : `${Math.round(trace.total_duration_ms)} ms`}</span></div>
                  <div className="kv"><span className="kv__k">{t("status.stat.toolCalls")}</span><span className="kv__v">{tf("status.observe.toolEvents", { calls: trace.tool_calls, events: trace.event_count })}</span></div>
                  <div className="kv"><span className="kv__k">{t("status.observe.errorSpans")}</span><span className={`kv__v${trace.errors ? " danger" : ""}`}>{trace.errors}</span></div>
                  <div className="trace-history" aria-label={t("status.runs.aria")}>
                    <div className="trace-history__head"><span>{t("status.runs.recent")}</span><span>{t("status.runs.cols")}</span></div>
                    {traces.map((item) => {
                      const failed = item.errors > 0;
                      const time = new Date(item.recorded_at * 1000);
                      const timeLabel = Number.isNaN(time.getTime()) ? "—" : time.toLocaleTimeString(localeTag(), { hour: "2-digit", minute: "2-digit", second: "2-digit" });
                      const duration = item.total_duration_ms == null ? "—" : `${Math.round(item.total_duration_ms)} ms`;
                      return (
                        <button
                          type="button"
                          className={`trace-history__item${expandedTraceId === item.trace_id ? " is-expanded" : ""}`}
                          key={`${item.trace_id}-${item.recorded_at}`}
                          onClick={() => setExpandedTraceId((current) => current === item.trace_id ? null : item.trace_id)}
                          title={t("status.runs.expandDetail")}
                        >
                          <span className={`trace-history__dot${failed ? " is-error" : ""}`} aria-hidden />
                          <span className="trace-history__session" title={item.session_id}>{item.session_id.slice(0, 12)}</span>
                          <span className="trace-history__metrics"><span>{duration}</span><span>{tf("status.runs.tools", { count: item.tool_calls })}</span><span>{failed ? t("status.runs.failed") : t("status.runs.done")}</span></span>
                          <span className="trace-history__time">{timeLabel}</span>
                          {expandedTraceId === item.trace_id && (
                            <span className="trace-history__detail">
                              {item.span_details?.length ? item.span_details.map((span, index) => (
                                <span className="trace-history__span" key={`${span.name}-${index}`}>
                                  <span className={`trace-history__span-dot${span.status === "ok" ? "" : " is-error"}`} />
                                  <span className="trace-history__span-name">{span.name}</span>
                                  <span className="trace-history__span-meta">{tf("status.runs.spanMeta", { duration: span.duration_ms == null ? "—" : `${Math.round(span.duration_ms)} ms`, events: span.event_count })}</span>
                                </span>
                              )) : <span className="trace-history__empty">{t("status.runs.noSpans")}</span>}
                            </span>
                          )}
                        </button>
                      );
                    })}
                  </div>
                </>
              ) : <div className="empty-insp">{t("status.runs.empty")}</div>}
            </div>

            <div className="insp-section">
              <div className="insp-h"><Icon name="sparkles" size={13} /> {t("status.section.capabilities")}</div>
              <div className="stat-grid">
                <div className="stat"><div className="stat__v">{tools.length}</div><div className="stat__l">{t("status.cap.tools")}</div></div>
                <div className="stat"><div className="stat__v">{skills.length}</div><div className="stat__l">{t("status.cap.skills")}</div></div>
                <div className="stat"><div className="stat__v">{byCat.length}</div><div className="stat__l">{t("status.cap.categories")}</div></div>
                <div className="stat"><div className="stat__v">{cost ? fmtTokens(cost.total_tokens) : "—"}</div><div className="stat__l">{t("status.cap.totalTokens")}</div></div>
              </div>
              {bySource.length > 0 && (
                <div className="tool-source-summary" aria-label={t("status.cap.sourcesAria")}>
                  {bySource.map(([source, count]) => <span className="chip" key={source}>{source} · {count}</span>)}
                </div>
              )}
              {cost && (
                <div className="kv" style={{ marginTop: 8 }}>
                  <span className="kv__k">{t("status.cap.estCost")}</span>
                  <span className="kv__v accent">{fmtMoney(cost.total_cost_usd)}</span>
                </div>
              )}
            </div>

            <div className="insp-section">
              <div className="insp-h"><Icon name="layers" size={13} /> {t("status.section.memory")}</div>
              {config ? (
                <>
                  <div className="kv"><span className="kv__k">{t("status.mem.workingWindow")}</span><span className="kv__v">{String(config.memory.working_window ?? "—")}</span></div>
                  <div className="kv"><span className="kv__k">{t("status.mem.recallTopK")}</span><span className="kv__v">{String(config.memory.recall_top_k ?? "—")}</span></div>
                  <div className="kv"><span className="kv__k">{t("status.mem.complexity")}</span><span className="kv__v">{String(config.evolution.complexity_threshold ?? "—")}</span></div>
                </>
              ) : <div className="empty-insp">{t("status.notConnected")}</div>}
            </div>

              </div>
            </details>

            {/* tool inventory (collapsed) */}
            <details className="insp-fold">
              <summary><Icon name="tool" size={12} /> {t("status.tools.title")} <span className="badge">{tools.length}</span></summary>
              <div className="insp-fold-body">
                {byCat.length === 0 && <div className="empty-insp">{t("status.notConnected")}</div>}
                {byCat.map(([cat, list]) => (
                  <div className="cat" key={cat}>
                    <div className="cat__h">
                      <span className="ci"><Icon name={CAT_ICON[cat] || "tool"} size={11} /></span>
                      {cat}
                      <span className="cat__count">{list.length}</span>
                    </div>
                    {list.slice(0, 30).map((tool) => (
                      <div className="tool-item" key={tool.name} title={tool.description}>
                        {tool.name}
                        {tool.requires_confirm && <span className="req" title={t("status.tools.requiresConfirm")} />}
                      </div>
                    ))}
                  </div>
                ))}
              </div>
            </details>

            {/* skills (collapsed) */}
            <details className="insp-fold">
              <summary><Icon name="sparkles" size={12} /> {t("status.cap.skills")} <span className="badge">{skills.length}</span></summary>
              <div className="insp-fold-body">
                {skills.length === 0 && <div className="empty-insp">{t("status.skills.empty")}</div>}
                {skills.slice(0, 30).map((s) => (
                  <div className="skill" key={s.name}>
                    <div>
                      <div className="skill__name">{s.name}</div>
                      <div className="skill__meta">{tf("status.skills.meta", { version: s.version, count: s.use_count })}</div>
                      <div className="meter"><i style={{ width: `${Math.round(s.success_rate * 100)}%` }} /></div>
                    </div>
                    <div className="skill__rate">{Math.round(s.success_rate * 100)}%</div>
                  </div>
                ))}
              </div>
            </details>

            {/* cost (collapsed) */}
            <details className="insp-fold">
              <summary><Icon name="coin" size={12} /> {t("status.cost.title")}</summary>
              <div className="insp-fold-body">
                {cost ? (
                  <>
                    <div className="stat-grid">
                      <div className="stat"><div className="stat__v">{cost.total_calls}</div><div className="stat__l">{t("status.cost.calls")}</div></div>
                      <div className="stat"><div className="stat__v">{fmtTokens(cost.total_prompt_tokens)}</div><div className="stat__l">{t("status.cost.input")}</div></div>
                      <div className="stat"><div className="stat__v">{fmtTokens(cost.total_completion_tokens)}</div><div className="stat__l">{t("status.cost.output")}</div></div>
                    </div>
                    <div className="insp-h" style={{ marginTop: 12 }}><Icon name="layers" size={13} /> {t("status.cost.byModel")}</div>
                    {Object.entries(cost.by_model || {}).slice(0, 8).map(([m, v]: any) => (
                      <div className="kv" key={m}>
                        <span className="kv__k">{m}</span>
                        <span className="kv__v">{fmtTokens(v?.tokens ?? 0)} · {fmtMoney(v?.cost_usd ?? 0)}</span>
                      </div>
                    ))}
                  </>
                ) : <div className="empty-insp">{t("status.notConnected")}</div>}
              </div>
            </details>
          </>
        )}

        {tab === "artifacts" && <ArtifactsTab toast={toast} onQuoteToChat={onQuoteToChat} />}
        {tab === "files" && (
          <FilesTab
            folder={folder}
            toast={toast}
            onQuoteToChat={onQuoteToChat}
            onOpenView={onOpenView}
          />
        )}
        {tab === "changes" && <ChangesTab toast={toast} onQuoteToChat={onQuoteToChat} onOpenView={onOpenView} />}
        {tab === "terminal" && <TerminalTab folder={folder} />}
        {tab === "browser" && <InspectorBrowser toast={toast} sessionId={sessionId} request={browserRequest} />}
      </div>
    </aside>
  );
}
