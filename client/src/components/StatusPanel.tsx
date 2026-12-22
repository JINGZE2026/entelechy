import { useEffect, useMemo, useState } from "react";
import { Icon } from "../lib/icons";
import type { ConfigResp, CostResp, SkillItem, ToolInfo } from "../types";
import { fmtTokens, fmtMoney } from "../lib/util";
import InspectorBrowser from "./InspectorBrowser";
import ArtifactsTab from "./workbench/ArtifactsTab";
import FilesTab from "./workbench/FilesTab";
import ChangesTab from "./workbench/ChangesTab";
import TerminalTab from "./workbench/TerminalTab";
import { getTraceHistory, type PermissionStatus, type TraceSummary } from "../api";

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
  sessionId?: string | null;
  folder?: string;
  onOpenView?: (view: "files" | "code") => void;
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
  };
  onQuoteToChat?: (text: string) => void;
}

const CAT_ICON: Record<string, string> = {
  搜索: "search", 文件: "book", 代码: "code", 记忆: "db", 网络: "arrowDown",
  推理: "brain", 系统: "settings", 工具: "tool", 数据: "layers",
};

export type WorkbenchTab = "monitor" | "artifacts" | "browser" | "files" | "changes" | "terminal";
type Tab = WorkbenchTab;

const WORKBENCH_TABS: { id: Tab; label: string; icon: string }[] = [
  { id: "monitor", label: "任务监控", icon: "zap" },
  { id: "artifacts", label: "产物", icon: "layers" },
  { id: "browser", label: "网页", icon: "globe" },
  { id: "files", label: "文件夹", icon: "folder" },
  { id: "changes", label: "变更", icon: "code" },
  { id: "terminal", label: "终端", icon: "terminal" },
];

export default function StatusPanel({
  config,
  tools,
  skills,
  cost,
  permission,
  onPermissionModeChange,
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
  const [internalTab, setInternalTab] = useState<WorkbenchTab>("monitor");
  const tab = controlledTab ?? internalTab;
  const setTab = onTabChange ?? setInternalTab;
  const phaseLabel: Record<string, string> = {
    understanding: "理解", planning: "计划", authorization: "授权", executing: "执行",
    verifying: "验证", delivering: "交付", completed: "已完成", failed: "失败",
    paused: "已暂停", waiting: "等待审批", cancelled: "已取消", budget_exceeded: "预算暂停", unknown: "需核查",
  };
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

  const permissionActionLabel: Record<string, string> = {
    file_read: "读取文件", file_write: "写入文件", file_delete: "删除文件",
    command_exec: "执行命令", code_exec: "执行代码", web_search: "网页搜索",
    web_fetch: "读取网页", tool_call: "调用工具",
  };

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
          <div className="inspector__title">成果工作台</div>
        </div>
        <div className="inspector__actions">
          <span className="inspector__live"><i /> 实时</span>
          <button type="button" className="inspector__close" onClick={onClose} aria-label="收起工作台" title="收起工作台">
            <Icon name="panelRight" size={15} />
          </button>
        </div>
      </div>
      <div className="tabs" role="tablist" aria-label="成果工作台视图">
        {WORKBENCH_TABS.map((item) => (
          <button
            type="button"
            key={item.id}
            role="tab"
            aria-selected={tab === item.id}
            className={`tab ${tab === item.id ? "active" : ""}`}
            onClick={() => setTab(item.id)}
          >
            <Icon name={item.icon} size={13} /> {item.label}
          </button>
        ))}
      </div>

      <div className="insp-body">
        {!config && (
          <div className="inspector__offline" role="status">
            <div className="inspector__offline-icon"><Icon name="refresh" size={16} /></div>
            <div className="inspector__offline-title">等待服务连接</div>
            <div className="inspector__offline-copy">检查本地服务状态后重试</div>
            <button type="button" className="inspector__offline-action" onClick={onReconnect}>
              <Icon name="refresh" size={13} />
              重新连接
            </button>
          </div>
        )}
        {tab === "monitor" && (
          <>
            {runSummary && (
              <div className="monitor-summary" aria-label="当前任务摘要">
                <div className="monitor-summary__head">
                  <span className="monitor-summary__title"><Icon name="zap" size={13} /> 当前任务</span>
                  <span className={`monitor-summary__state${runSummary.busy ? " is-run" : ""}`}>
                    {runSummary.busy ? `执行中${runSummary.phase ? ` · ${phaseLabel[runSummary.phase] || runSummary.phase}` : ""}` : "空闲"}
                  </span>
                </div>
                <div className="monitor-summary__stats">
                  <div><b>{runSummary.turns}</b><span>对话轮次</span></div>
                  <div><b>{runSummary.tools}</b><span>工具调用</span></div>
                  <div><b>{runSummary.pending}</b><span>待审批</span></div>
                  <div><b>{phaseLabel[runSummary.phase || ""] || "—"}</b><span>当前阶段</span></div>
                </div>
                {runSummary.activeRunId && <div className="monitor-summary__run">Run · {runSummary.activeRunId.slice(0, 14)}</div>}
              </div>
            )}
            <div className="insp-section">
              <div className="insp-h"><Icon name="zap" size={13} /> 运行配置</div>
              {config ? (
                <>
                  <div className="kv"><span className="kv__k">Provider</span><span className="kv__v accent">{config.llm.provider}</span></div>
                  <div className="kv"><span className="kv__k">Model</span><span className="kv__v accent">{config.llm.model}</span></div>
                  <div className="kv"><span className="kv__k">Base URL</span><span className="kv__v">{config.llm.base_url}</span></div>
                  <div className="kv"><span className="kv__k">Max Tokens</span><span className="kv__v">{config.llm.max_tokens}</span></div>
                  <div className="kv"><span className="kv__k">温度</span><span className="kv__v">{config.llm.temperature}</span></div>
                </>
              ) : <div className="empty-insp">（未连接后端）</div>}
            </div>

            <div className="insp-section insp-permissions">
              <div className="insp-h"><Icon name="shield" size={13} /> 权限边界</div>
              {permission ? (
                <>
                  <label className="permission-mode">
                    <span>执行模式</span>
                    <select value={permission.mode} onChange={(e) => onPermissionModeChange(e.target.value as PermissionStatus["mode"])}>
                      <option value="suggest">每次确认</option>
                      <option value="auto_edit">自动编辑</option>
                      <option value="full_auto">全自动</option>
                      <option value="plan">仅规划</option>
                    </select>
                  </label>
                  <div className="kv"><span className="kv__k">已拦截</span><span className="kv__v">{permission.denied_count}</span></div>
                  <div className="kv"><span className="kv__k">已批准</span><span className="kv__v">{permission.approved_count}</span></div>
                  <div className="kv"><span className="kv__k">策略规则</span><span className="kv__v">{permission.rules_count}</span></div>
                  <div className="permission-audit__head">
                    <span>最近决策</span><span>{permission.audit_count} 条记录</span>
                  </div>
                  {permission.recent_audit?.length ? (
                    <div className="permission-audit" aria-label="最近权限决策">
                      {permission.recent_audit.slice(0, 4).map((entry, index) => (
                        <div className="permission-audit__item" key={`${entry.timestamp}-${index}`}>
                          <span className={`permission-audit__dot${entry.allowed ? " is-allowed" : " is-denied"}`} aria-hidden />
                          <span className="permission-audit__action">{permissionActionLabel[entry.action] || entry.action}</span>
                          <span className="permission-audit__target" title={entry.target}>{entry.target || "—"}</span>
                        </div>
                      ))}
                    </div>
                  ) : <div className="permission-audit__empty">尚无权限决策记录</div>}
                </>
              ) : <div className="empty-insp">（未连接后端）</div>}
            </div>

            <div className="insp-section insp-trace">
              <div className="insp-h"><Icon name="zap" size={13} /> 运行观测 <span className="trace-count">历史 {traceTotal}</span></div>
              {trace ? (
                <>
                  <div className="kv"><span className="kv__k">最近任务</span><span className="kv__v">{trace.session_id.slice(0, 14)}</span></div>
                  <div className="kv"><span className="kv__k">耗时</span><span className="kv__v accent">{trace.total_duration_ms == null ? "—" : `${Math.round(trace.total_duration_ms)} ms`}</span></div>
                  <div className="kv"><span className="kv__k">工具调用</span><span className="kv__v">{trace.tool_calls} · 事件 {trace.event_count}</span></div>
                  <div className="kv"><span className="kv__k">异常 span</span><span className={`kv__v${trace.errors ? " danger" : ""}`}>{trace.errors}</span></div>
                  <div className="trace-history" aria-label="最近运行历史">
                    <div className="trace-history__head"><span>最近运行</span><span>会话 / 耗时</span></div>
                    {traces.map((item) => {
                      const failed = item.errors > 0;
                      const time = new Date(item.recorded_at * 1000);
                      const timeLabel = Number.isNaN(time.getTime()) ? "—" : time.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
                      const duration = item.total_duration_ms == null ? "—" : `${Math.round(item.total_duration_ms)} ms`;
                      return (
                        <button
                          type="button"
                          className={`trace-history__item${expandedTraceId === item.trace_id ? " is-expanded" : ""}`}
                          key={`${item.trace_id}-${item.recorded_at}`}
                          onClick={() => setExpandedTraceId((current) => current === item.trace_id ? null : item.trace_id)}
                          title="展开运行详情"
                        >
                          <span className={`trace-history__dot${failed ? " is-error" : ""}`} aria-hidden />
                          <span className="trace-history__session" title={item.session_id}>{item.session_id.slice(0, 12)}</span>
                          <span className="trace-history__metrics"><span>{duration}</span><span>{item.tool_calls} 工具</span><span>{failed ? "异常" : "完成"}</span></span>
                          <span className="trace-history__time">{timeLabel}</span>
                          {expandedTraceId === item.trace_id && (
                            <span className="trace-history__detail">
                              {item.span_details?.length ? item.span_details.map((span, index) => (
                                <span className="trace-history__span" key={`${span.name}-${index}`}>
                                  <span className={`trace-history__span-dot${span.status === "ok" ? "" : " is-error"}`} />
                                  <span className="trace-history__span-name">{span.name}</span>
                                  <span className="trace-history__span-meta">{span.duration_ms == null ? "—" : `${Math.round(span.duration_ms)} ms`} · {span.event_count} 事件</span>
                                </span>
                              )) : <span className="trace-history__empty">此记录没有可展开的 span 摘要</span>}
                            </span>
                          )}
                        </button>
                      );
                    })}
                  </div>
                </>
              ) : <div className="empty-insp">尚无运行记录</div>}
            </div>

            <div className="insp-section">
              <div className="insp-h"><Icon name="sparkles" size={13} /> 能力概览</div>
              <div className="stat-grid">
                <div className="stat"><div className="stat__v">{tools.length}</div><div className="stat__l">已注册工具</div></div>
                <div className="stat"><div className="stat__v">{skills.length}</div><div className="stat__l">进化技能</div></div>
                <div className="stat"><div className="stat__v">{byCat.length}</div><div className="stat__l">工具分类</div></div>
                <div className="stat"><div className="stat__v">{cost ? fmtTokens(cost.total_tokens) : "—"}</div><div className="stat__l">累计 Token</div></div>
              </div>
              {bySource.length > 0 && (
                <div className="tool-source-summary" aria-label="工具来源">
                  {bySource.map(([source, count]) => <span className="chip" key={source}>{source} · {count}</span>)}
                </div>
              )}
              {cost && (
                <div className="kv" style={{ marginTop: 8 }}>
                  <span className="kv__k">预估费用</span>
                  <span className="kv__v accent">{fmtMoney(cost.total_cost_usd)}</span>
                </div>
              )}
            </div>

            <div className="insp-section">
              <div className="insp-h"><Icon name="layers" size={13} /> 记忆与进化</div>
              {config ? (
                <>
                  <div className="kv"><span className="kv__k">工作窗口</span><span className="kv__v">{String(config.memory.working_window ?? "—")}</span></div>
                  <div className="kv"><span className="kv__k">召回 Top-K</span><span className="kv__v">{String(config.memory.recall_top_k ?? "—")}</span></div>
                  <div className="kv"><span className="kv__k">复杂度阈值</span><span className="kv__v">{String(config.evolution.complexity_threshold ?? "—")}</span></div>
                </>
              ) : <div className="empty-insp">（未连接后端）</div>}
            </div>

            {/* tool inventory (collapsed) */}
            <details className="insp-fold">
              <summary><Icon name="tool" size={12} /> 工具清单 <span className="badge">{tools.length}</span></summary>
              <div className="insp-fold-body">
                {byCat.length === 0 && <div className="empty-insp">（未连接后端）</div>}
                {byCat.map(([cat, list]) => (
                  <div className="cat" key={cat}>
                    <div className="cat__h">
                      <span className="ci"><Icon name={CAT_ICON[cat] || "tool"} size={11} /></span>
                      {cat}
                      <span className="cat__count">{list.length}</span>
                    </div>
                    {list.slice(0, 30).map((t) => (
                      <div className="tool-item" key={t.name} title={t.description}>
                        {t.name}
                        {t.requires_confirm && <span className="req" title="需确认" />}
                      </div>
                    ))}
                  </div>
                ))}
              </div>
            </details>

            {/* skills (collapsed) */}
            <details className="insp-fold">
              <summary><Icon name="sparkles" size={12} /> 进化技能 <span className="badge">{skills.length}</span></summary>
              <div className="insp-fold-body">
                {skills.length === 0 && <div className="empty-insp">（暂无技能 / 未连接）</div>}
                {skills.slice(0, 30).map((s) => (
                  <div className="skill" key={s.name}>
                    <div>
                      <div className="skill__name">{s.name}</div>
                      <div className="skill__meta">v{s.version} · 使用 {s.use_count} 次</div>
                      <div className="meter"><i style={{ width: `${Math.round(s.success_rate * 100)}%` }} /></div>
                    </div>
                    <div className="skill__rate">{Math.round(s.success_rate * 100)}%</div>
                  </div>
                ))}
              </div>
            </details>

            {/* cost (collapsed) */}
            <details className="insp-fold">
              <summary><Icon name="coin" size={12} /> Token 与费用</summary>
              <div className="insp-fold-body">
                {cost ? (
                  <>
                    <div className="stat-grid">
                      <div className="stat"><div className="stat__v">{cost.total_calls}</div><div className="stat__l">调用次数</div></div>
                      <div className="stat"><div className="stat__v">{fmtTokens(cost.total_prompt_tokens)}</div><div className="stat__l">输入 Token</div></div>
                      <div className="stat"><div className="stat__v">{fmtTokens(cost.total_completion_tokens)}</div><div className="stat__l">输出 Token</div></div>
                    </div>
                    <div className="insp-h" style={{ marginTop: 12 }}><Icon name="layers" size={13} /> 按模型</div>
                    {Object.entries(cost.by_model || {}).slice(0, 8).map(([m, v]: any) => (
                      <div className="kv" key={m}>
                        <span className="kv__k">{m}</span>
                        <span className="kv__v">{fmtTokens(v?.tokens ?? 0)} · {fmtMoney(v?.cost_usd ?? 0)}</span>
                      </div>
                    ))}
                  </>
                ) : <div className="empty-insp">（未连接后端）</div>}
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
