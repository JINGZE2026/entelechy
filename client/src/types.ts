// Shared types for the Entelechy desktop client.

export type ConnState = "unknown" | "online" | "offline";

export type StreamEventType =
  | "thought"
  | "action"
  | "observation"
  | "answer"
  | "error"
  | "raw"
  | "phase"
  | "metrics"
  | "plan"
  | "quality"
  | "done";

export type TaskPhase =
  | "understanding"
  | "planning"
  | "authorization"
  | "executing"
  | "delegating"
  | "verifying"
  | "delivering"
  | "completed"
  | "failed"
  | "paused"
  | "budget_exceeded"
  | "cancelled"
  | "unknown"
  | "waiting";

// C1: structured execution plan streamed via run.plan_created / plan_progress.
export interface PlanMilestone {
  id: string;
  title: string;
  actions?: string[];
  deliverables?: string[];
  acceptance?: string[];
  status: "pending" | "done" | "blocked" | "skipped";
  evidence?: string;
}

export interface TurnPlan {
  task_type: string;
  goal: string;
  milestones: PlanMilestone[];
  deliverables?: { name: string; kind?: string; path_hint?: string }[];
  assumptions?: string[];
  /** Acceptance gaps reported by the final verification gate (run.plan_gate). */
  gaps?: string[];
}

// C3: per-domain quality rubric report (run.rubric_gate / run.quality_report).
export interface QualityItem {
  id: string;
  title: string;
  passed: boolean;
  detail?: string;
  fix_hint?: string;
}

export interface TurnQuality {
  task_type: string;
  passed: boolean;
  score: number;
  summary?: string;
  items: QualityItem[];
  llm_review?: string;
}

// C4: execution report delivered with the final answer.
export interface ExecutionReport {
  goal?: string;
  task_type?: string;
  deliverables?: { name?: string; path?: string; kind?: string }[];
  sources?: string[];
  tools?: Record<string, number>;
  tool_calls?: number;
  iterations?: number;
  tokens?: Record<string, number>;
  elapsed_s?: number;
  unmet?: string[];
  quality?: TurnQuality | null;
}

export interface ApprovalPreviewDiff {
  unified: string;
  added_lines: number;
  removed_lines: number;
  truncated?: boolean;
}

export interface ApprovalPreviewRisk {
  code: string;
  reason: string;
  level: "low" | "medium" | "high" | string;
}

export interface ApprovalPreview {
  tool?: string;
  kind: string;
  title: string;
  target: string;
  summary: string;
  diff?: ApprovalPreviewDiff | null;
  risk: ApprovalPreviewRisk;
  details?: Record<string, unknown>;
}

export interface StreamEvent {
  type: StreamEventType;
  content?: string | null;
  tool?: string | null;
  arguments?: Record<string, unknown> | null;
  cached?: boolean | null;
  done?: boolean;
  session_id?: string;
  phase?: TaskPhase;
  detail?: string;
  success?: boolean;
  requires_confirmation?: boolean;
  request_id?: string;
  preview?: ApprovalPreview | null;
  run_id?: string;
  seq?: number;
  model_attempt?: number;
  message_id?: string;
  status?: string;
  // C6 metrics events (run.progress / run.context_compressed)
  event?: string;
  iteration?: number;
  input_tokens?: number;
  output_tokens?: number;
  total_tokens?: number;
  cost_usd?: number;
  elapsed_s?: number;
  count?: number;
  original_tokens?: number;
  compressed_tokens?: number;
  subagent?: string | null;
  total?: number;
  ok?: boolean | null;
  // C5 deliverables (done event / history projection)
  deliverables?: string[] | { name?: string; path?: string; kind?: string; title?: string }[];
  // C1 plan events
  plan?: TurnPlan | null;
  milestone_id?: string;
  evidence?: string;
  gaps?: string[];
  attempt?: number;
  reason?: string;
  // C3/C4 quality + execution report events
  report?: TurnQuality;
  quality?: TurnQuality;
  execution_report?: ExecutionReport;
  failed?: QualityItem[];
  score?: number;
  task_type?: string;
}

export interface SessionItem {
  id: string;
  title: string;
  preview?: string;
  message_count: number;
  created_at: string;
  updated_at: string;
  project: string;
  folder: string;
}

export interface MessageItem {
  role: string;
  content: string;
  timestamp: string;
  deliverables?: { name?: string; path?: string; kind?: string; title?: string }[] | null;
}

// Canonical run projection returned by GET /sessions/{id}/runs.
export interface SessionRunApproval {
  request_id: string;
  invocation_id?: string;
  tool_name: string;
  arguments?: Record<string, unknown> | null;
  decision?: string | null;
  scope?: string | null;
  authorizer?: string | null;
  created_at?: number | null;
  decided_at?: number | null;
}

export interface SessionRunTool {
  invocation_id: string;
  tool_name: string;
  arguments?: Record<string, unknown> | null;
  status: string;
  error?: string | null;
  result_preview?: string | null;
  created_at?: number | null;
  finished_at?: number | null;
  approval?: SessionRunApproval | null;
}

export interface SessionRunRecord {
  run_id: string;
  session_id: string;
  status: string;
  task: string;
  answer: string;
  deliverables?: { name?: string; path?: string; kind?: string; title?: string }[];
  error?: string | null;
  termination_reason?: string | null;
  created_at: number;
  updated_at?: number | null;
  finished_at?: number | null;
  phase?: string | null;
  phase_history?: { phase: string; detail?: string; at?: string }[];
  plan?: TurnPlan | null;
  tools: SessionRunTool[];
  approvals: SessionRunApproval[];
  quality_report?: TurnQuality | null;
  execution_report?: ExecutionReport | null;
}

export interface SessionRunsResp {
  session_id: string;
  runs: SessionRunRecord[];
}

export interface ToolInfo {
  name: string;
  description: string;
  category: string;
  source?: string;
  parameters: Record<string, unknown>;
  requires_confirm: boolean;
  examples: unknown[];
}

export interface SkillItem {
  name: string;
  version: string;
  use_count: number;
  success_rate: number;
  created_at: string;
}

export interface ObservabilityCostSummary {
  calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
  cost_usd: number;
  cache_hit_tokens: number;
  cache_miss_tokens: number;
  cache_hit_rate: number;
  by_model?: Record<string, {
    calls?: number;
    prompt_tokens?: number;
    completion_tokens?: number;
    total_tokens?: number;
    cost_usd?: number;
    cache_hit_tokens?: number;
    cache_miss_tokens?: number;
  }>;
  by_session?: Record<string, { calls?: number; total_tokens?: number; cost_usd?: number }>;
}

export interface ObservabilityBudget {
  status: "ok" | "warn" | "block";
  reasons: string[];
  today: ObservabilityCostSummary;
  limits: {
    max_total_tokens: number | null;
    max_cost_usd: number | null;
    daily_cost_usd: number | null;
    daily_token_limit: number | null;
    budget_action: "warn" | "block";
    budget_warn_ratio: number;
  };
  ratios: { daily_cost: number; daily_tokens: number };
}

export interface ObservabilityRunRow {
  run_id: string;
  session_id?: string;
  status?: string;
  task?: string;
  created_at?: number;
  updated_at?: number;
  total_tokens: number;
  cost_usd: number;
  cache_hit_rate: number;
  iterations: number;
}

export interface ObservabilitySummaryResp {
  generated_at: number;
  window: { day_start: number; day_end: number };
  cost: {
    total: ObservabilityCostSummary;
    today: ObservabilityCostSummary;
    by_model: NonNullable<ObservabilityCostSummary["by_model"]>;
    by_session: NonNullable<ObservabilityCostSummary["by_session"]>;
  };
  budget: ObservabilityBudget;
  runs: {
    total: number;
    by_status: Record<string, number>;
    recent: ObservabilityRunRow[];
  };
  scorecards: { count: number; latest?: { label?: string; overall_score?: number; model?: string; finished_at?: string } | null };
}

export interface BudgetConfigResp {
  ok?: boolean;
  settings: ObservabilityBudget["limits"];
  status: ObservabilityBudget;
}

export interface ConfigResp {
  llm: {
    provider: string;
    model: string;
    base_url: string;
    temperature: number;
    max_tokens: number;
  };
  memory: Record<string, unknown>;
  evolution: Record<string, unknown>;
  tools: Record<string, unknown>;
}

export interface CostResp {
  total_calls: number;
  total_prompt_tokens: number;
  total_completion_tokens: number;
  total_tokens: number;
  total_cost_usd: number;
  by_model: Record<string, unknown>;
  by_session: Record<string, unknown>;
}

// ---- UI-side conversation model ----

export type StepKind = "thought" | "action" | "observation" | "error" | "approval";

export interface Step {
  kind: StepKind;
  text?: string;
  tool?: string;
  args?: Record<string, unknown> | null;
  cached?: boolean;
  /** Phase active when the step happened (drives activity grouping). */
  phase?: TaskPhase;
  /** ISO timestamp when the step arrived. */
  at?: string;
  /** Approval request id for inline approval steps. */
  request_id?: string;
}

export interface TurnFailure {
  kind: "auth" | "network" | "timeout" | "other";
  message: string;
  status?: number;
  base?: string;
}

export interface Turn {
  id: string;
  role: "user" | "assistant";
  content: string;
  steps: Step[];
  streaming?: boolean;
  ts?: string;
  /** Natural-language plan sentence shown before the activity list. */
  narrative?: string;
  /** Structured run failure rendered as an actionable card (retry / settings). */
  failure?: TurnFailure;
  /** Inline deep-research card (rendered inside the chat flow). */
  research?: {
    topic: string;
    facets: string[];
    duration: number;
    url: string;
    success?: boolean;
    running?: boolean;
    phase?: string;
    detail?: string;
    sources?: {
      title?: string;
      url: string;
      quality?: { tier?: string; score?: number; domain?: string };
    }[];
    citationAudit?: {
      cited_count: number;
      verified_count: number;
      unverified?: string[];
      grounded?: boolean;
      claim_coverage?: {
        total_claims: number;
        cited_claims: number;
        uncited_claims: number;
        coverage: number;
        sections_total: number;
        sections_with_citations: number;
        sections_missing_citations?: string[];
      };
      claim_support?: {
        checked: number;
        supported: number;
        partial: number;
        unsupported: number;
        details?: { claim: string; status: string; reason?: string }[];
      };
    };
    sourceSummary?: {
      total: number;
      authoritative: number;
      by_tier?: Record<string, number>;
    };
    evidenceLedger?: {
      claim: string;
      section?: string;
      sources: {
        title?: string;
        url: string;
        verified?: boolean;
        quality?: { tier?: string; score?: number; domain?: string };
      }[];
    }[];
    reportComplete?: boolean;
    docx?: { filename?: string; url?: string };
    pptx?: { filename?: string; url?: string; slide_count?: number };
  } | null;
  /** Inline execution-plan card (C1, rendered inside the chat flow). */
  plan?: TurnPlan | null;
  /** C3 quality self-check report (rendered inside the chat flow). */
  quality?: TurnQuality | null;
  /** C4 execution report delivered with the final answer. */
  executionReport?: ExecutionReport | null;
  /** Inline background-task card (rendered inside the chat flow). */
  bgTaskId?: string | null;
  /** Explicit task lifecycle state supplied by the streaming protocol. */
  phase?: TaskPhase;
  phaseHistory?: { phase: TaskPhase; detail?: string; at: string }[];
  verification?: { tool?: string; success: boolean; detail?: string }[];
  deliverables?: string[];
  /** Pending tool authorization surfaced inline in the conversation. */
  authorization?: {
    tool: string;
    arguments?: Record<string, unknown> | null;
    status: "pending" | "approved" | "denied" | "expired" | "needs_review";
    scope?: "once" | "project";
    reason?: string;
    request_id?: string;
    run_id?: string;
    seq?: number;
    preview?: ApprovalPreview | null;
  } | null;
  /** Replayed historical approvals (a single run may request several). */
  authorizations?: NonNullable<Turn["authorization"]>[];
}

// ---------------------------------------------------------------------------
// Background / async tasks (parallel sub-agents)
// ---------------------------------------------------------------------------

export type BackgroundTaskState = "queued" | "running" | "paused" | "succeeded" | "failed" | "cancelled";

export interface BackgroundTask {
  id: string;
  session_id: string;
  title: string;
  prompt?: string;
  state: BackgroundTaskState;
  depth: number;
  parent_task_id?: string | null;
  root_task_id?: string | null;
  created_at: number;
  finished_at: number | null;
  result: string | null;
  error: string | null;
  attempts: number;
  max_retries: number;
  priority: number;
  depends_on: string[];
  progress: number | null;
  current_step: string | null;
  updated_at: number;
  event_seq: number;
  checkpoint_id: string | null;
}

export interface BackgroundTaskEvent extends Omit<StreamEvent, "type"> {
  type: StreamEventType | "status" | "progress" | "retry" | "checkpoint";
  state?: BackgroundTaskState;
  task_id?: string;
  seq?: number;
  progress?: number;
  percent?: number;
  step?: string;
  phase?: TaskPhase;
  detail?: string;
  attempt?: number;
  delay?: number;
  resume?: boolean;
  checkpoint_id?: string;
  label?: string;
}
