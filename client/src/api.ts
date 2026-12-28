// Thin API client for the Entelechy FastAPI backend.
// All calls go to the configurable backend base (default http://localhost:8000).

import type {
  BackgroundTask,
  BackgroundTaskEvent,
  ApprovalPreview,
  BudgetConfigResp,
  ConfigResp,
  CostResp,
  ObservabilityBudget,
  ObservabilitySummaryResp,
  MessageItem,
  SessionItem,
  SessionRunsResp,
  SkillItem,
  StreamEvent,
  ToolInfo,
} from "./types";
import { SseParser } from "./lib/sse";
import { logIgnored } from "./lib/log";
import { tf } from "./i18n/strings";

export const DEFAULT_API = "http://localhost:8000";

const DEVICE_TOKEN_KEY = "entelechy_device_token";

function bootstrapDeviceToken(): void {
  if (typeof window === "undefined") return;
  const url = new URL(window.location.href);
  const fragment = new URLSearchParams(url.hash.replace(/^#/, ""));
  const token = fragment.get("device_token") || url.searchParams.get("device_token");
  if (!token) return;
  sessionStorage.setItem(DEVICE_TOKEN_KEY, token);
  // A paired LAN browser is served by the backend itself. Point API calls at
  // that origin instead of the desktop development default (localhost:8000,
  // which would mean the phone itself when opened remotely).
  localStorage.setItem("entelechy_api", url.origin);
  url.searchParams.delete("device_token");
  fragment.delete("device_token");
  url.hash = fragment.toString();
  window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
}

bootstrapDeviceToken();

function apiFetch(input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers || {});
  const token = typeof sessionStorage !== "undefined"
    ? sessionStorage.getItem(DEVICE_TOKEN_KEY)
    : null;
  if (token) headers.set("X-Device-Token", token);
  return globalThis.fetch(input, { ...init, headers });
}

/**
 * Resolve the backend base URL.
 *
 * Order: explicit localStorage override → same-origin when the frontend is
 * served over http(s) by the backend (e.g. 127.0.0.1:18755) → dev default.
 * Vite dev (5173/1420) and the Tauri webview keep localhost:8000; the desktop
 * shell injects its bundled sidecar URL through `setApiBase` after boot.
 */
export function getApiBase(): string {
  try {
    const saved = localStorage.getItem("entelechy_api");
    if (saved) return saved.replace(/\/+$/, "");
  } catch (err) {
    logIgnored("api.getApiBase", err);
  }
  if (typeof window !== "undefined" && /^https?:$/.test(window.location.protocol)) {
    const { hostname, port, origin } = window.location;
    const isDevServer =
      (hostname === "localhost" || hostname === "127.0.0.1") && (port === "5173" || port === "1420");
    if (!isDevServer && !isTauri()) return origin;
  }
  return DEFAULT_API;
}

export function setApiBase(url: string): void {
  localStorage.setItem("entelechy_api", url.trim().replace(/\/+$/, ""));
}

export type ApiErrorKind = "timeout" | "network" | "http" | "parse" | "auth";

export class ApiError extends Error {
  kind: ApiErrorKind;
  status?: number;
  path: string;
  base: string;

  constructor(message: string, kind: ApiErrorKind, opts?: { status?: number; path?: string; base?: string }) {
    super(message);
    this.name = "ApiError";
    this.kind = kind;
    this.status = opts?.status;
    this.path = opts?.path || "";
    this.base = opts?.base || "";
  }
}

const GET_TIMEOUT_MS = 15_000;
const POST_TIMEOUT_MS = 30_000;
const STREAM_CONNECT_TIMEOUT_MS = 30_000;
const GET_RETRIES = 2;
const RETRY_BASE_DELAY_MS = 250;

/** Link an optional caller signal with an internal timeout. */
function linkAbort(external: AbortSignal | undefined, timeoutMs: number) {
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);
  const onExternalAbort = () => controller.abort();
  if (external) {
    if (external.aborted) controller.abort();
    else external.addEventListener("abort", onExternalAbort, { once: true });
  }
  return {
    signal: controller.signal,
    timedOut: () => timedOut,
    /** Stop the timeout countdown while keeping external abort forwarding. */
    disarm: () => clearTimeout(timer),
    cleanup: () => {
      clearTimeout(timer);
      external?.removeEventListener("abort", onExternalAbort);
    },
  };
}

function normalizeFetchError(err: unknown, path: string, timedOut: boolean, timeoutMs: number): ApiError {
  if (err instanceof ApiError) return err;
  const base = getApiBase();
  if (timedOut) {
    return new ApiError(tf("api.timeout", { seconds: Math.round(timeoutMs / 1000), path }), "timeout", { path, base });
  }
  if (err instanceof SyntaxError) {
    return new ApiError(tf("api.parse", { path }), "parse", { path, base });
  }
  const detail = err instanceof Error && err.message ? err.message : "network error";
  return new ApiError(tf("api.network", { base, detail, path }), "network", { path, base });
}

/** Build a classified HTTP error: 401/403 become actionable auth errors. */
function httpError(status: number, path: string): ApiError {
  const base = getApiBase();
  if (status === 401 || status === 403) {
    return new ApiError(tf("api.auth", { status }), "auth", { status, path, base });
  }
  return new ApiError(tf("api.http", { status, path }), "http", { status, path, base });
}

function isTransientStatus(status: number): boolean {
  return status === 429 || status >= 500;
}

function delay(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

async function parseJson<T>(res: Response, path: string): Promise<T> {
  try {
    return (await res.json()) as T;
  } catch (err) {
    throw normalizeFetchError(err, path, false, 0);
  }
}

/**
 * Idempotent GET with a 15s timeout and up to 2 retries (network errors,
 * timeouts, 429 and 5xx). Mutations intentionally use `postJSON` without
 * retries so side effects are never replayed.
 */
async function getJSON<T>(path: string, signal?: AbortSignal): Promise<T> {
  let lastError: ApiError | null = null;
  for (let attempt = 0; attempt <= GET_RETRIES; attempt++) {
    if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
    const linked = linkAbort(signal, GET_TIMEOUT_MS);
    try {
      const res = await apiFetch(`${getApiBase()}${path}`, {
        headers: { Accept: "application/json" },
        signal: linked.signal,
      });
      if (!res.ok) {
        const err = httpError(res.status, path);
        if (!isTransientStatus(res.status) || attempt === GET_RETRIES) throw err;
        lastError = err;
        linked.cleanup();
        await delay(RETRY_BASE_DELAY_MS * 2 ** attempt, signal);
        continue;
      }
      return await parseJson<T>(res, path);
    } catch (err) {
      if (signal?.aborted) throw err;
      const normalized = normalizeFetchError(err, path, linked.timedOut(), GET_TIMEOUT_MS);
      const retryable = normalized.kind === "timeout" || normalized.kind === "network";
      if (!retryable || attempt === GET_RETRIES) throw normalized;
      lastError = normalized;
      linked.cleanup();
      await delay(RETRY_BASE_DELAY_MS * 2 ** attempt, signal);
    } finally {
      linked.cleanup();
    }
  }
  throw lastError || new ApiError(`请求失败：${path}`, "network", { path });
}

async function postJSON<T>(path: string, body: unknown): Promise<T> {
  const linked = linkAbort(undefined, POST_TIMEOUT_MS);
  try {
    const res = await apiFetch(`${getApiBase()}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: linked.signal,
    });
    if (!res.ok) {
      throw httpError(res.status, path);
    }
    return await parseJson<T>(res, path);
  } catch (err) {
    throw normalizeFetchError(err, path, linked.timedOut(), POST_TIMEOUT_MS);
  } finally {
    linked.cleanup();
  }
}

export const getHealth = () => getJSON<any>("/health");
export const getConfig = () => getJSON<ConfigResp>("/config");
export interface ModelProviderInfo {
  provider: string;
  label: string;
  emoji?: string;
  models: string[];
  default_model?: string | null;
  base_url?: string | null;
  env_key?: string | null;
  has_key?: boolean;
}

export const getModels = () =>
  getJSON<{ providers: ModelProviderInfo[] }>("/config/models");

export async function setLLM(provider: string, model: string): Promise<ConfigResp["llm"]> {
  const res = await apiFetch(`${getApiBase()}/config/llm`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ provider, model }),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const cfg = (await res.json()) as ConfigResp["llm"];
  return cfg;
}

export interface LLMConfigDetail {
  provider: string;
  model: string;
  base_url: string;
  temperature: number;
  max_tokens: number;
  timeout: number;
  has_api_key: boolean;
  masked_key: string | null;
  key_source: string | null;
  keychain_backend: string | null;
}

export const getLLMConfig = () => getJSON<LLMConfigDetail>("/config/llm");

// ---- Entelechy 托管试用（无需用户自备 Key） ----------------------------

export interface ProxyQuota {
  tier: string;
  expires_at: number;
  token_limit: number;
  tokens_used: number;
  token_remaining: number;
  request_limit: number;
  requests_used: number;
  request_remaining: number;
  active: boolean;
}

export interface ProxyStatus {
  active: boolean;
  quota: ProxyQuota | null;
  error?: string;
}

export interface ProxyActivation extends ProxyStatus {
  ok: boolean;
  provider?: string;
  model?: string;
  base_url?: string;
  persisted?: boolean;
  code?: string;
}

export async function activateProxy(): Promise<ProxyActivation> {
  const res = await apiFetch(`${getApiBase()}/llm/proxy/activate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: "{}",
  });
  const data = (await res.json().catch(() => ({}))) as ProxyActivation;
  if (!res.ok || !data?.ok) {
    throw new Error(data?.error || `托管服务暂不可用（HTTP ${res.status}）`);
  }
  return data;
}

export const getProxyQuota = () => getJSON<ProxyStatus>("/llm/proxy/quota");

export async function deactivateProxy(): Promise<{ ok: boolean; removed?: boolean }> {
  const res = await apiFetch(`${getApiBase()}/llm/proxy/deactivate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: "{}",
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as { ok: boolean; removed?: boolean };
}

// ---- 产物预览 -----------------------------------------------------------

export interface ArtifactPreviewData {
  name: string;
  ext: string;
  kind: "pdf" | "image" | "html" | "table" | "text" | "slides" | "unsupported";
  size: number;
  modified_at: number;
  download_url: string;
  url?: string;
  pdf_url?: string;
  thumb_url?: string;
  pages?: number | null;
  rows?: string[][];
  row_count?: number;
  paragraphs?: string[];
  slides?: { title: string; lines: string[] }[];
  slide_count?: number;
  renderer?: string;
  truncated?: boolean;
  warning?: string | null;
}

export async function getArtifactPreview(
  name: string,
  signal?: AbortSignal
): Promise<ArtifactPreviewData> {
  const res = await apiFetch(
    `${getApiBase()}/artifacts/preview?name=${encodeURIComponent(name)}`,
    { signal }
  );
  const data = (await res.json().catch(() => ({}))) as ArtifactPreviewData & { error?: string };
  if (!res.ok) throw new Error(data?.error || `HTTP ${res.status}`);
  return data;
}

// ---- Artifact model: versioned deliverables, partial edits, export (W11) ----

export interface ArtifactCapabilities {
  kind?: string;
  inline_preview?: boolean;
  preview_renderer?: string | null;
  editable?: string[];
  export?: boolean;
  external_editor?: boolean;
  [key: string]: unknown;
}

export interface ArtifactVersionInfo {
  version: number;
  name: string;
  uri: string;
  mime: string;
  size: number;
  content_hash: string;
  source_run_id?: string | null;
  lineage: Record<string, unknown>;
  preview_capabilities: ArtifactCapabilities;
  validation_status: string;
  validation_meta?: Record<string, unknown>;
  created_at: number;
}

export interface ArtifactInfo {
  artifact_id: string;
  title: string;
  kind: string;
  latest_version: number;
  source_run_id?: string | null;
  created_at: number;
  updated_at: number;
  metadata?: Record<string, unknown>;
  version: ArtifactVersionInfo;
  versions?: ArtifactVersionInfo[];
  name?: string;
  uri?: string;
  mime?: string;
  size?: number;
  content_hash?: string;
  lineage?: Record<string, unknown>;
  preview_capabilities?: ArtifactCapabilities;
  validation_status?: string;
}

export interface ArtifactTemplate {
  id: string;
  kind: "docx" | "pptx";
  name: string;
  description: string;
  [key: string]: unknown;
}

function artifactError(data: any, status: number, path: string): Error {
  const msg = data?.error || data?.detail || `HTTP ${status} from ${path}`;
  return new Error(String(msg));
}

export const getArtifactTemplates = () =>
  getJSON<{ templates: ArtifactTemplate[]; count: number }>("/artifacts/templates");

export const getArtifact = (artifactId: string) =>
  getJSON<ArtifactInfo>(`/artifacts/${encodeURIComponent(artifactId)}`);

export const listArtifacts = (limit = 50) =>
  getJSON<{ artifacts: ArtifactInfo[]; count: number }>(`/artifacts?limit=${Math.max(1, Math.min(200, limit))}`);

export const adoptArtifact = (name: string, sourceRunId?: string | null) =>
  postJSON<ArtifactInfo>("/artifacts/adopt", { name, source_run_id: sourceRunId || null });

export async function generateArtifact(payload: Record<string, unknown>): Promise<ArtifactInfo> {
  const res = await apiFetch(`${getApiBase()}/artifacts/generate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw artifactError(data, res.status, "/artifacts/generate");
  return data as ArtifactInfo;
}

export async function editArtifact(
  artifactId: string,
  payload: Record<string, unknown>
): Promise<ArtifactInfo> {
  const res = await apiFetch(`${getApiBase()}/artifacts/${encodeURIComponent(artifactId)}/edit`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw artifactError(data, res.status, "/artifacts/edit");
  return data as ArtifactInfo;
}

export async function rewriteArtifactSlide(
  artifactId: string,
  payload: { slide_index: number; instruction?: string }
): Promise<ArtifactInfo> {
  const res = await apiFetch(`${getApiBase()}/artifacts/${encodeURIComponent(artifactId)}/rewrite`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw artifactError(data, res.status, "/artifacts/rewrite");
  return data as ArtifactInfo;
}

export async function exportArtifact(
  artifactId: string,
  payload: { target_dir?: string; filename?: string; overwrite?: boolean } = {}
): Promise<{ ok: boolean; artifact_id: string; version: number; path: string; filename: string; content_hash: string; size: number; mime: string }> {
  const res = await apiFetch(`${getApiBase()}/artifacts/${encodeURIComponent(artifactId)}/export`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw artifactError(data, res.status, "/artifacts/export");
  return data;
}

export async function handoffArtifact(
  artifactId: string,
  dryRun = false
): Promise<{ ok: boolean; path?: string; command?: string[]; dry_run?: boolean; error?: string }> {
  const res = await apiFetch(`${getApiBase()}/artifacts/${encodeURIComponent(artifactId)}/handoff`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ dry_run: dryRun }),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw artifactError(data, res.status, "/artifacts/handoff");
  return data;
}

// ---- 后台常驻与持久任务队列 ---------------------------------------------

export interface DaemonStatus {
  supported: boolean;
  installed: boolean;
  loaded: boolean;
  running: boolean;
  active: boolean;
  version: string | null;
  port: number;
  plist: string;
  log_dir: string;
}

export interface TaskQueueStats {
  total: number;
  counts: Record<string, number>;
  running: number;
  queued: number;
  paused: number;
  failed: number;
  active: number;
  recent: { task_id: string; type: string; status: string; updated_at: number } | null;
}

export async function getDaemonStatus(): Promise<DaemonStatus> {
  return getJSON<DaemonStatus>("/daemon/status");
}

export async function enableDaemon(): Promise<DaemonStatus & { ok: boolean; note?: string }> {
  return postJSON("/daemon/install", {});
}

export async function disableDaemon(): Promise<{ ok: boolean; restart_required?: boolean }> {
  return postJSON("/daemon/uninstall", {});
}

export async function getTaskQueueStats(): Promise<TaskQueueStats> {
  return getJSON<TaskQueueStats>("/tasks/queue/stats");
}

export async function setLLMConfig(payload: {
  provider?: string;
  model?: string;
  base_url?: string;
  temperature?: number;
  max_tokens?: number;
  timeout?: number;
  api_key?: string;
}): Promise<LLMConfigDetail & { stored_with?: string; persisted?: boolean }> {
  const res = await apiFetch(`${getApiBase()}/config/llm`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as LLMConfigDetail & { stored_with?: string; persisted?: boolean };
}

export async function testLLMConfig(): Promise<{
  ok: boolean;
  provider?: string;
  model?: string;
  latency_ms?: number;
  sample?: string;
  error?: string;
}> {
  const res = await apiFetch(`${getApiBase()}/config/llm/test`, { method: "POST" });
  return (await res.json()) as any;
}

export const deleteLLMKey = (provider?: string) =>
  getJSON<{ ok: boolean; deleted: boolean }>(
    `/config/llm/key?provider=${encodeURIComponent(provider || "")}`,
    undefined
  );
export const getTools = () =>
  getJSON<{ count: number; categories: string[]; by_source?: Record<string, number>; tools: ToolInfo[] }>("/tools");
export interface PermissionAuditEntry {
  timestamp: number;
  action: string;
  target: string;
  allowed: boolean;
  requires_confirmation: boolean;
  reason: string;
}
export interface PermissionStatus {
  mode: "suggest" | "auto_edit" | "full_auto" | "plan";
  rules_count: number;
  denied_count: number;
  approved_count: number;
  workspace: string;
  writable_paths: string[];
  blocked_commands_count: number;
  audit_count: number;
  recent_audit: PermissionAuditEntry[];
}
export const getPermissions = () => getJSON<PermissionStatus>("/permissions");

export interface SandboxStatus {
  available: boolean;
  degraded: boolean;
  backend: string;
  reason?: string | null;
  network_default?: boolean | string | null;
}
export const getSandboxStatus = () => getJSON<SandboxStatus>("/sandbox/status");

export interface WorkspaceTrustStatus {
  workspace: string;
  status: string;
  trusted: boolean;
  project_instructions_allowed?: boolean;
  auto_execution_allowed?: boolean;
}
export const getWorkspaceTrust = (folder = "") =>
  getJSON<WorkspaceTrustStatus>(`/workspace/trust${folder ? `?folder=${encodeURIComponent(folder)}` : ""}`);
export const setWorkspaceTrust = (folder: string, trusted: boolean) =>
  postJSON<WorkspaceTrustStatus>("/workspace/trust", { folder, trusted });
export const getPermissionAudit = (limit = 50) =>
  getJSON<{ items: PermissionAuditEntry[]; total: number }>(`/permissions/audit?limit=${Math.max(1, Math.min(200, Math.round(limit)))}`);
export interface TraceSummary {
  trace_id: string;
  session_id: string;
  recorded_at: number;
  total_duration_ms: number | null;
  span_count: number;
  event_count: number;
  tool_calls: number;
  errors: number;
  mode?: string | null;
  span_details?: {
    name: string;
    duration_ms: number | null;
    status: string;
    event_count: number;
  }[];
}
export const getTraceHistory = async (limit = 30): Promise<{ items: TraceSummary[]; total: number }> => {
  const raw = await getJSON<{ items?: TraceSummary[]; total?: number }>(`/trace/history?limit=${Math.max(1, Math.min(100, Math.round(limit)))}`);
  const items = Array.isArray(raw?.items) ? raw.items : [];
  return { items, total: typeof raw?.total === "number" ? raw.total : items.length };
};
export const setPermissionMode = (mode: PermissionStatus["mode"]) =>
  postJSON<{ mode: PermissionStatus["mode"]; status: string; updated_sessions?: number }>(
    `/permissions/mode?mode=${encodeURIComponent(mode)}`,
    {}
  );
export const approvePermission = (tool: string, scope: "once" | "project", sessionId?: string | null) =>
  postJSON<{ ok: boolean; tool: string; scope: string; updated_sessions: number }>("/permissions/approve", {
    tool, scope, session_id: sessionId || null,
  });

export type ApprovalDecision = "allowed_once" | "denied" | "expired" | "unavailable";
export interface PendingApproval {
  request_id: string;
  run_id: string;
  invocation_id: string;
  tool_name: string;
  arguments?: Record<string, unknown>;
  preview?: ApprovalPreview | null;
  session_id?: string;
  run_status?: string;
  folder?: string;
  task?: string | null;
  expires_at?: number | null;
  created_at?: number;
}
export const decideApproval = (
  requestId: string,
  decision: ApprovalDecision,
  authorizer = "local-ui"
) =>
  postJSON<{ ok: boolean; request_id: string; decision: string; run_id?: string }>(
    "/permissions/approve",
    { request_id: requestId, decision, authorizer }
  );
export const getPendingApprovals = (sessionId?: string | null) => {
  const q = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
  return getJSON<{ approvals: PendingApproval[]; count: number }>(`/approvals/pending${q}`);
};
export interface BatchApprovalItem {
  request_id: string;
  decision: "allowed_once" | "denied";
  reason?: string;
}
export interface BatchApprovalResp {
  ok: boolean;
  batch_id: string;
  results: { request_id: string; ok: boolean; decision?: string; run_id?: string; error_code?: string; error?: string }[];
  succeeded: number;
  failed: number;
  scheduled_runs?: string[];
}
export const batchDecideApprovals = (items: BatchApprovalItem[], authorizer = "local-ui") =>
  postJSON<BatchApprovalResp>("/approvals/batch", { items, authorizer });
export const notifyApproval = (requestId: string) =>
  postJSON<{ ok: boolean; channel?: string; title?: string }>(
    `/approvals/${encodeURIComponent(requestId)}/notify`,
    {}
  );
export const getObservability = (sessionId?: string | null) => {
  const q = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
  return getJSON<ObservabilitySummaryResp>(`/observability/summary${q}`);
};
export const getBudgetConfig = () => getJSON<BudgetConfigResp>("/config/budget");
export const updateBudgetConfig = (payload: Partial<ObservabilityBudget["limits"]>) =>
  postJSON<BudgetConfigResp & { path?: string }>("/config/budget", payload);

export interface RunControlResponse {
  run_id: string;
  status: string;
  pause_requested?: number;
  cancel_requested?: number;
  session_id?: string;
}

export interface ActiveRun {
  run_id: string;
  session_id?: string;
  status: string;
  task?: string;
  created_at?: number;
  updated_at?: number;
}

/** Non-terminal runs (running / waiting_approval / paused / queued) for live sidebar status. */
export const getActiveRuns = () => getJSON<{ runs: ActiveRun[] }>("/runs/active");

/** Request canonical Run pause at the next safe commit point (same Run id). */
export const pauseRun = (runId: string) =>
  postJSON<RunControlResponse>(`/runs/${encodeURIComponent(runId)}/pause`, {});

/** Resume a paused canonical Run; backend schedules the same Run to continue. */
export const resumeRun = (runId: string) =>
  postJSON<RunControlResponse>(`/runs/${encodeURIComponent(runId)}/resume`, {});

/** Explicitly cancel a canonical Run (distinct from merely disconnecting SSE). */
export const cancelRun = (runId: string, reason = "user_cancelled") =>
  postJSON<RunControlResponse>(`/runs/${encodeURIComponent(runId)}/cancel`, { reason });

/** Subscribe to a canonical Run's legacy-compatible SSE events (resumable). */
export async function streamRunEvents(
  runId: string,
  afterSeq: number,
  onEvent: (e: StreamEvent) => void,
  signal?: AbortSignal
): Promise<void> {
  const res = await apiFetch(
    `${getApiBase()}/runs/${encodeURIComponent(runId)}/events?format=legacy&after=${Math.max(0, afterSeq)}`,
    { method: "GET", signal }
  );
  if (!res.ok || !res.body) throw new Error(`HTTP ${res.status} from run events`);
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  const parser = new SseParser();
  const onFrame = (payload: string) => {
    try {
      onEvent(JSON.parse(payload) as StreamEvent);
    } catch (err) {
      logIgnored("api", err);
    }
  };
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    parser.feed(decoder.decode(value, { stream: true }), onFrame);
  }
  parser.feed(decoder.decode(), onFrame);
  parser.flush(onFrame);
}

export const getSkills = () => getJSON<SkillItem[]>("/skills");
export const getCost = () => getJSON<CostResp>("/cost");
export const getHistory = () => getJSON<SessionItem[]>("/history?limit=200");
export interface CheckpointMeta {
  id: string;
  session_id: string;
  created_at: number;
  history_length: number;
  label?: string | null;
}
export const getCheckpoints = () => getJSON<CheckpointMeta[]>("/checkpoint");
export const restoreCheckpoint = (checkpoint_id: string, session_id?: string) =>
  postJSON<{ ok: boolean; checkpoint_id: string; session_id: string }>("/checkpoint/restore", {
    checkpoint_id,
    session_id,
  });
export const listProjects = () => getJSON<{ projects: string[] }>("/projects");
export const getSession = (id: string) =>
  getJSON<MessageItem[]>(`/sessions/${id}?limit=200`);

export const getSessionRuns = (id: string) =>
  getJSON<SessionRunsResp>(`/sessions/${id}/runs`);

// P1-7: trace inspector (per-turn prompt / tools / duration / schema) + benchmark scorecards.
export interface InspectorToolCall {
  invocation_id?: string;
  tool_name: string;
  status: string;
  success?: boolean | null;
  iteration?: number | null;
  arguments_preview?: string;
  result_preview?: string;
  error?: string;
  duration_ms?: number | null;
  attempt_count?: number | null;
}

export interface InspectorPromptMessage {
  seq?: number;
  role: string;
  content_preview?: string;
  tool_call_id?: string | null;
  tool_calls?: string[];
}

export interface InspectorTurn {
  iteration: number;
  seq?: number;
  timestamp?: number | string | null;
  model_info?: Record<string, unknown>;
  tool_call_count: number;
  prompt: {
    message_count?: number;
    role_counts?: Record<string, number>;
    messages?: InspectorPromptMessage[];
  };
  tools: InspectorToolCall[];
}

export interface RunInspectorResp {
  run_id: string;
  session_id?: string;
  status?: string;
  kind?: string;
  spec?: { task_preview?: string; tool_profile?: string };
  summary: {
    turn_count: number;
    tool_call_count: number;
    tool_error_count: number;
    total_tool_duration_ms: number;
    event_counts: Record<string, number>;
    quality_passed?: boolean | null;
    has_execution_report?: boolean;
  };
  turns: InspectorTurn[];
  schema?: { tool_count?: number; tool_names?: string[]; serialized_chars?: number };
}

export interface ScorecardTask {
  id?: string;
  domain?: string;
  status?: string;
  elapsed_s?: number | null;
  iterations?: number | null;
  tool_calls?: number | null;
  score?: number | null;
  error?: string | null;
}

export interface Scorecard {
  label: string;
  overall_score?: number | null;
  suite?: string;
  version?: string;
  git_commit?: string;
  model?: string;
  provider?: string;
  finished_at?: string;
  tasks: ScorecardTask[];
}

export const getRunInspector = (
  runId: string,
  opts?: { includeMessages?: boolean; includeSchema?: boolean; maxResultChars?: number }
) => {
  const qs = new URLSearchParams();
  if (opts?.includeMessages === false) qs.set("include_messages", "false");
  if (opts?.includeSchema) qs.set("include_schema", "true");
  if (opts?.maxResultChars) qs.set("max_result_chars", String(opts.maxResultChars));
  const query = qs.toString();
  return getJSON<RunInspectorResp>(`/runs/${encodeURIComponent(runId)}/inspector${query ? `?${query}` : ""}`);
};

export const getScorecards = () =>
  getJSON<{ count: number; scorecards: Scorecard[] }>("/benchmarks/scorecards");

// C7: persistent goals + resume ("继续上次任务").
export interface GoalRecord {
  goal_id: string;
  session_id: string;
  run_id: string;
  task?: string;
  goal?: string;
  task_type?: string;
  status: string;
  run_status?: string;
  resumable?: boolean;
  resumed_count?: number;
  milestones?: { id: string; title: string; status: string; evidence?: string }[];
  progress?: Record<string, unknown>;
  updated_at?: number;
}

export interface GoalsResp {
  goals: GoalRecord[];
  count: number;
}

export const listGoals = (opts?: { session_id?: string; resumable_only?: boolean; limit?: number }) => {
  const qs = new URLSearchParams();
  if (opts?.session_id) qs.set("session_id", opts.session_id);
  if (opts?.resumable_only) qs.set("resumable_only", "true");
  if (opts?.limit) qs.set("limit", String(opts.limit));
  const query = qs.toString();
  return getJSON<GoalsResp>(`/goals${query ? `?${query}` : ""}`);
};

export const resumeGoal = (goalId: string) =>
  postJSON<{ goal: GoalRecord; run_id: string; mode: string; run: Record<string, unknown> }>(
    `/goals/${goalId}/resume`,
    {}
  );
export const deleteSession = async (id: string): Promise<void> => {
  const res = await apiFetch(`${getApiBase()}/sessions/${id}`, { method: "DELETE" });
  if (!res.ok && res.status !== 404) throw new Error(`HTTP ${res.status}`);
};

export interface UploadedFile {
  file_id: string;
  file_name: string;
  file_path: string;
  file_size: number;
  mime_type?: string;
  sha256?: string;
}

/** Upload one attachment; the returned file_id is consumed by /chat, /task and /task/stream. */
export async function uploadFile(file: File): Promise<UploadedFile> {
  const form = new FormData();
  form.append("file", file, file.name);
  const res = await apiFetch(`${getApiBase()}/upload`, { method: "POST", body: form });
  if (!res.ok) {
    const detail = await res.text().catch(() => "");
    throw new Error(detail || `HTTP ${res.status} from /upload`);
  }
  return (await res.json()) as UploadedFile;
}

export interface StreamOpts {
  task: string;
  sessionId?: string | null;
  mode: "task" | "chat";
  project?: string;
  folder?: string;
  /** Uploaded attachment ids (W10) consumed by the backend attachment pipeline. */
  fileIds?: string[] | null;
  onEvent: (e: StreamEvent) => void;
  signal?: AbortSignal;
}

/**
 * POST to the streaming endpoint and parse Server-Sent Events.
 * Returns the session id captured from the terminal `done` event (the backend
 * creates a new session when none was supplied).
 */
export async function streamRun(opts: StreamOpts): Promise<{ sessionId?: string }> {
  const base = getApiBase();
  const isTask = opts.mode === "task";
  const path = isTask ? "/task/stream" : "/chat";
  const fileIds = opts.fileIds && opts.fileIds.length ? opts.fileIds : undefined;
  const body = isTask
    ? { task: opts.task, session_id: opts.sessionId ?? null, project: opts.project ?? "default", folder: opts.folder ?? "", ...(fileIds ? { file_ids: fileIds } : {}) }
    : { message: opts.task, session_id: opts.sessionId ?? null, stream: true, project: opts.project ?? "default", folder: opts.folder ?? "", ...(fileIds ? { file_ids: fileIds } : {}) };

  const linked = linkAbort(opts.signal, STREAM_CONNECT_TIMEOUT_MS);
  let res: Response;
  try {
    res = await apiFetch(`${base}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: linked.signal,
    });
  } catch (err) {
    throw normalizeFetchError(err, path, linked.timedOut(), STREAM_CONNECT_TIMEOUT_MS);
  } finally {
    linked.disarm();
  }
  if (!res.ok || !res.body) {
    linked.cleanup();
    throw httpError(res.status, path);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let sessionId: string | undefined;
  const parser = new SseParser();

  const onFrame = (payload: string) => {
    try {
      const evt = JSON.parse(payload) as StreamEvent;
      if (evt.session_id) sessionId = evt.session_id;
      opts.onEvent(evt);
    } catch (err) {
      logIgnored("api", err);
    }
  };

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      parser.feed(decoder.decode(value, { stream: true }), onFrame);
    }
    // Flush any trailing frame without a blank line.
    parser.feed(decoder.decode(), onFrame);
    parser.flush(onFrame);
  } finally {
    linked.cleanup();
  }

  return { sessionId };
}

// ---------------------------------------------------------------------------
// Filesystem, version, config persistence, session export (desktop client)
// ---------------------------------------------------------------------------

export interface FsNode {
  name: string;
  path: string;
  type: "dir" | "file";
  size: number | null;
  children?: FsNode[];
}

export const getFsTree = async (path = "", depth = 3): Promise<{ root: string; tree: FsNode[] }> => {
  const raw = await getJSON<{ root?: string; tree?: FsNode[] }>(
    `/fs/tree?path=${encodeURIComponent(path)}&depth=${depth}`
  );
  return { root: typeof raw?.root === "string" ? raw.root : path, tree: Array.isArray(raw?.tree) ? raw.tree : [] };
};

export const authorizeWorkspace = (path: string) =>
  postJSON<{ ok: boolean; root: string }>("/fs/roots/authorize", { path });

export const readFile = (path: string, limit = 200000) =>
  getJSON<{
    path: string;
    content: string;
    truncated: boolean;
    size: number;
    language: string;
  }>(`/fs/read?path=${encodeURIComponent(path)}&limit=${limit}`);

export const writeFile = async (path: string, content: string) => {
  const res = await apiFetch(`${getApiBase()}/fs/write`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path, content }),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
};

export interface TerminalResult {
  ok: boolean;
  exec_id?: string;
  command: string;
  cwd: string;
  exit_code: number;
  stdout: string;
  stderr: string;
  duration_ms: number;
  timed_out: boolean;
  cancelled?: boolean;
  truncated: boolean;
}

/** Run one bounded, non-interactive shell command inside an authorized workspace. */
export const terminalExec = (command: string, cwd = "", timeout = 15, execId?: string) =>
  postJSON<TerminalResult>("/terminal/exec", { command, cwd, timeout, exec_id: execId });

/** Cancel a running terminal command (kills its process group). */
export const terminalCancel = (execId: string) =>
  postJSON<{ ok: boolean; cancelled: boolean; exec_id?: string; detail?: string }>(
    `/terminal/cancel/${encodeURIComponent(execId)}`,
    {}
  );

export interface TerminalSessionInfo {
  session_id: string;
  cwd: string;
  shell: string;
  exited: boolean;
  exit_code: number | null;
}

export interface TerminalPollResult {
  session_id: string;
  alive: boolean;
  exited: boolean;
  exit_code: number | null;
  offset: number;
  chunk: string;
}

/** Open an interactive PTY shell inside an authorized workspace. */
export const createTerminalSession = (cwd = "") =>
  postJSON<TerminalSessionInfo>("/terminal/session", { cwd });

/** Send raw input to an interactive PTY session. */
export const sendTerminalInput = (sessionId: string, data: string) =>
  postJSON<{ ok: boolean }>(`/terminal/session/${encodeURIComponent(sessionId)}/input`, { data });

/** Poll incremental output from an interactive PTY session. */
export const pollTerminalSession = (sessionId: string, after = 0) =>
  getJSON<TerminalPollResult>(`/terminal/session/${encodeURIComponent(sessionId)}?after=${after}`);

/** Close an interactive PTY session and kill its process group. */
export const closeTerminalSession = async (sessionId: string) => {
  const res = await apiFetch(`${getApiBase()}/terminal/session/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as { ok: boolean; session_id?: string; detail?: string };
};

export const mkdir = async (path: string) => {
  const res = await apiFetch(`${getApiBase()}/fs/mkdir`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path }),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
};

export const renameFs = async (src: string, dst: string) => {
  const res = await apiFetch(`${getApiBase()}/fs/rename`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ src, dst }),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
};

export const deleteFs = async (path: string) => {
  const res = await apiFetch(
    `${getApiBase()}/fs/delete?path=${encodeURIComponent(path)}`,
    { method: "DELETE" }
  );
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
};

export const exportSession = async (id: string, format: "md" | "json" = "md") => {
  const res = await apiFetch(
    `${getApiBase()}/session/export?session_id=${id}&format=${format}`,
    { headers: { Accept: format === "json" ? "application/json" : "text/markdown" } }
  );
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return format === "json" ? await res.json() : await res.text();
};

export const getVersion = () =>
  getJSON<{ app: string; version: string; api: string }>("/version");

export const saveConfig = async () => {
  const res = await apiFetch(`${getApiBase()}/config/save`, { method: "POST" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
};

// ---------------------------------------------------------------------------
// Tauri integration: when running inside the desktop shell, the backend is a
// bundled sidecar whose URL is delivered via the `backend-ready` event.
// ---------------------------------------------------------------------------

export function isTauri(): boolean {
  if (typeof window === "undefined") return false;
  const w = window as any;
  return !!(w.__TAURI__ || w.__TAURI_INTERNALS__ || w.__TAURI_CORE__);
}

/** Invoke a Tauri command; silently no-op outside the Tauri shell (dev/browser). */
export async function tauriInvoke(cmd: string, args?: Record<string, unknown>): Promise<void> {
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    await invoke(cmd, args);
  } catch (err) {
    logIgnored("api", err);
  }
}

export async function getTauriBaseUrl(): Promise<string | null> {
  try {
    const { invoke } = await import("@tauri-apps/api/core");
    const v = await invoke<string>("get_backend_url");
    return v || null;
  } catch {
    return null;
  }
}

// ---------------------------------------------------------------------------
// Automations (scheduled background tasks)
// ---------------------------------------------------------------------------

export interface AutomationItem {
  id: string;
  name: string;
  prompt: string;
  schedule_type: string;
  at?: number | null;
  interval_seconds?: number | null;
  hour?: number | null;
  minute?: number | null;
  weekdays?: number[] | null;
  enabled: boolean;
  notify: boolean;
  notify_channel?: string | null;
  next_run_iso: string | null;
  last_run_iso: string | null;
  last_status: string | null;
  runs: { run_at: string; status: string; output: string; error?: string | null }[];
}

export interface GatewayChannelField {
  key: string;
  label: string;
  placeholder: string;
  secret?: boolean;
}
export interface GatewayChannelInfo {
  id: string;
  label: string;
  icon: string;
  desc: string;
  bind_url: string;
  docs_url?: string;
  create_url?: string;
  group?: string;
  scan_note?: string;
  features?: string[];
  bot_flow?: boolean;
  fields: GatewayChannelField[];
  qr_flow?: boolean;
  bound: boolean;
  enabled: boolean;
  tested_ok: boolean;
  bound_at: number | null;
  config: Record<string, string>;
  has_fields?: Record<string, boolean>;
  session_expired?: boolean;
}
export interface GatewayLog {
  id: string;
  channel: string;
  title: string;
  message: string;
  ok: boolean;
  error: string | null;
  at: number;
}
export interface GatewayStatus {
  ok: boolean;
  channels: Record<string, GatewayChannelInfo>;
  default: string | null;
  log_count: number;
  logs: GatewayLog[];
  inbox_count?: number;
  ilink_polling?: boolean;
}
export interface InboxItem {
  id: string;
  channel: string;
  channel_label?: string;
  from: string;
  text: string;
  created_at: number;
  replied: boolean;
  reply_text?: string | null;
}

// Normalize partial gateway responses so panels never render against undefined
// channels/logs (e.g. an older or minimal backend response).
const normalizeGatewayStatus = (raw: unknown): GatewayStatus => {
  const r = (raw && typeof raw === "object" ? raw : {}) as Partial<GatewayStatus>;
  const channels = r.channels && typeof r.channels === "object" && !Array.isArray(r.channels) ? r.channels : {};
  return {
    ok: r.ok !== false,
    channels,
    default: typeof r.default === "string" ? r.default : null,
    log_count: typeof r.log_count === "number" ? r.log_count : 0,
    logs: Array.isArray(r.logs) ? r.logs : [],
    inbox_count: typeof r.inbox_count === "number" ? r.inbox_count : undefined,
    ilink_polling: Boolean(r.ilink_polling),
  };
};
const wrapGatewayResult = async (pending: Promise<unknown>): Promise<GatewayStatus & { ok: boolean; error?: string }> => {
  const raw = (await pending) as (Partial<GatewayStatus> & { error?: string | null }) | null;
  return { ...normalizeGatewayStatus(raw), ok: raw?.ok !== false, error: raw?.error ?? undefined };
};

// P2-1: MCP 连接器（服务器配置 + 工具调用）
export type McpToolInfo = { name: string; prefixed: string; description: string };
export type McpServerInfo = {
  name: string;
  transport: string;
  url: string;
  connected: boolean;
  tool_count: number;
  configured: boolean;
  tools: McpToolInfo[];
};
export const getMcpServers = async (): Promise<McpServerInfo[]> =>
  (await getJSON<{ servers: McpServerInfo[] }>("/mcp/servers")).servers || [];
export const addMcpServer = (payload: { name: string; transport?: string; url?: string; command?: string; args?: string[]; oauth?: Record<string, unknown> }) =>
  postJSON<{ name: string; connected: boolean; server: McpServerInfo | null }>("/mcp/servers", payload);
export const removeMcpServer = async (name: string): Promise<{ ok: boolean; removed: boolean }> => {
  const path = `/mcp/servers/${encodeURIComponent(name)}`;
  const res = await apiFetch(`${getApiBase()}${path}`, { method: "DELETE" });
  if (!res.ok) throw httpError(res.status, path);
  return await parseJson<{ ok: boolean; removed: boolean }>(res, path);
};
export const callMcpTool = (server: string, tool: string, args: Record<string, unknown> = {}) =>
  postJSON<{ ok: boolean; result: unknown }>("/mcp/call", { server, tool, arguments: args });

export interface McpOAuthStatus {
  server: string;
  authorized: boolean;
  expires_at: number | null;
  expired: boolean;
  has_refresh_token?: boolean;
  scope?: string;
  configured?: boolean;
  oauth_configured?: boolean;
}
export interface McpOAuthStart {
  authorization_url: string;
  state: string;
  redirect_uri: string;
  expires_in: number;
}
export const getMcpOAuthStatus = (name: string) =>
  getJSON<McpOAuthStatus>(`/mcp/servers/${encodeURIComponent(name)}/oauth/status`);
export const startMcpOAuth = (name: string, redirectUri = "") =>
  postJSON<McpOAuthStart>(`/mcp/servers/${encodeURIComponent(name)}/oauth/start`, redirectUri ? { redirect_uri: redirectUri } : {});
export const completeMcpOAuth = (name: string, code: string, state: string) =>
  postJSON<McpOAuthStatus & { ok: boolean; connected: boolean }>(
    `/mcp/servers/${encodeURIComponent(name)}/oauth/callback`,
    { code, state },
  );
export const refreshMcpOAuth = (name: string) =>
  postJSON<McpOAuthStatus & { ok: boolean }>(`/mcp/servers/${encodeURIComponent(name)}/oauth/refresh`, {});

export const getGatewayStatus = async (): Promise<GatewayStatus> =>
  normalizeGatewayStatus(await getJSON<Partial<GatewayStatus>>("/gateway/status"));
export const configureGateway = (channel: string, fields: Record<string, string>, setDefault = false) =>
  wrapGatewayResult(postJSON<unknown>("/gateway/configure", {
    channel,
    fields,
    set_default: setDefault,
  }));
export const testGateway = (channel: string) =>
  postJSON<{ ok: boolean; error?: string | null }>("/gateway/test", { channel });
export const sendGateway = (message: string, title = "Entelechy 通知", channel = "") =>
  postJSON<{ ok: boolean; error?: string | null }>("/gateway/send", { message, title, channel });
export const removeGatewayChannel = (channel: string) =>
  wrapGatewayResult(postJSON<unknown>("/gateway/remove", { channel }));
export const setGatewayDefault = (channel: string) =>
  wrapGatewayResult(postJSON<unknown>("/gateway/set_default", { channel }));

// ---- iLink (微信官方) 扫码绑定 + 收件箱 ----
export const startIlinkQr = () =>
  postJSON<{ ok: boolean; qrcode: string; qr_data_uri: string; error?: string }>("/gateway/ilink/qr", {});
export const pollIlinkQr = async (qrcode: string) => {
  const raw = await postJSON<{ ok?: boolean; status?: string; error?: string } & Partial<GatewayStatus>>("/gateway/ilink/status", { qrcode });
  return { ...normalizeGatewayStatus(raw), ok: raw?.ok !== false, status: raw?.status || "wait", error: raw?.error };
};
export const getGatewayInbox = async (): Promise<{ ok: boolean; items: InboxItem[]; count: number }> => {
  const raw = await getJSON<{ ok?: boolean; items?: InboxItem[]; count?: number }>("/gateway/inbox");
  const items = Array.isArray(raw?.items) ? raw.items : [];
  return { ok: raw?.ok !== false, items, count: typeof raw?.count === "number" ? raw.count : items.length };
};
export const replyGatewayInbox = (id: string, text: string) =>
  postJSON<{ ok: boolean; error?: string | null }>("/gateway/inbox/reply", { id, text });
export const clearGatewayInbox = () =>
  postJSON<{ ok: boolean }>("/gateway/inbox/clear", {});

// ---- 企业微信扫码一键创建机器人（官方 ai/qc）----
export const startWecomScan = () =>
  postJSON<{ ok: boolean; scode: string; auth_url: string; qr_data_uri: string; error?: string }>("/gateway/wecom/scan", {});
export const pollWecomScan = async (scode: string) => {
  const raw = await postJSON<{ ok?: boolean; status?: string; error?: string } & Partial<GatewayStatus>>("/gateway/wecom/scan_status", { scode });
  return { ...normalizeGatewayStatus(raw), ok: raw?.ok !== false, status: raw?.status || "wait", error: raw?.error };
};

export const getAutomations = async (): Promise<{ count: number; automations: AutomationItem[] }> => {
  const raw = await getJSON<{ count?: number; automations?: AutomationItem[] }>("/automations");
  const automations = Array.isArray(raw?.automations) ? raw.automations : [];
  return { count: typeof raw?.count === "number" ? raw.count : automations.length, automations };
};

export async function createAutomation(payload: Record<string, unknown>): Promise<AutomationItem> {
  const res = await apiFetch(`${getApiBase()}/automations`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as AutomationItem;
}

export async function deleteAutomation(id: string): Promise<void> {
  const res = await apiFetch(`${getApiBase()}/automations/${id}`, { method: "DELETE" });
  if (!res.ok && res.status !== 404) throw new Error(`HTTP ${res.status}`);
}

export async function toggleAutomation(id: string, enabled: boolean): Promise<AutomationItem> {
  const res = await apiFetch(`${getApiBase()}/automations/${id}/toggle`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ enabled }),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as AutomationItem;
}

export async function runAutomationNow(id: string): Promise<AutomationItem> {
  const res = await apiFetch(`${getApiBase()}/automations/${id}/run`, { method: "POST" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as AutomationItem;
}

export interface FacetRerunResult {
  facet: string;
  findings: string;
  sources: {
    title?: string;
    url: string;
    quality?: { tier?: string; score?: number; domain?: string };
  }[];
  rounds: number;
}

export async function rerunResearchFacet(facet: string, maxSources = 4): Promise<FacetRerunResult> {
  const resp = await fetch(`${getApiBase()}/research/facet`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ facet, max_sources: maxSources, timeout_per: 120 }),
  });
  if (!resp.ok) throw new Error(`facet 重跑失败 (${resp.status})`);
  return (await resp.json()) as FacetRerunResult;
}

export interface ResearchResult {
  success: boolean;
  topic: string;
  facets?: string[];
  report: string;
  filename: string;
  url: string;
  sub_results?: any[];
  duration?: number;
  sources?: {
    title?: string;
    url: string;
    quality?: { tier?: string; score?: number; domain?: string };
  }[];
  source_count?: number;
  source_summary?: {
    total: number;
    authoritative: number;
    by_tier?: Record<string, number>;
  };
  citation_audit?: {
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
  report_complete?: boolean;
  evidence_ledger?: {
    claim: string;
    section?: string;
    sources: {
      title?: string;
      url: string;
      verified?: boolean;
      quality?: { tier?: string; score?: number; domain?: string };
    }[];
  }[];
  docx?: { filename?: string; url?: string };
  pptx?: { filename?: string; url?: string; slide_count?: number };
}

export interface SwarmResult {
  success: boolean;
  task: string;
  synthesis: string;
  sub_results: { role: string; answer: string; ok: boolean; error?: string | null }[];
  duration: number;
}

export async function startResearch(topic: string, maxSources = 8): Promise<ResearchResult> {
  const res = await apiFetch(`${getApiBase()}/research/run`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ topic, max_sources: maxSources }),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as ResearchResult;
}

export interface ResearchProgress {
  phase: "plan" | "facet" | "synthesize";
  detail: string;
  done: number;
  total: number;
}

/**
 * Stream a deep-research run inline (no modal): real progress events via
 * onProgress, then the final report via onDone.
 */
export async function planResearch(topic: string): Promise<{ topic: string; facets: string[] }> {
  const res = await apiFetch(`${getApiBase()}/research/plan`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ topic }),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status} from /research/plan`);
  return (await res.json()) as { topic: string; facets: string[] };
}

export async function streamResearch(opts: {
  topic: string;
  sessionId?: string | null;
  facets?: string[];
  signal?: AbortSignal;
  onProgress?: (ev: ResearchProgress) => void;
  onDone: (r: ResearchResult) => void;
}): Promise<void> {
  const res = await apiFetch(`${getApiBase()}/research/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      topic: opts.topic,
      session_id: opts.sessionId ?? null,
      ...(opts.facets && opts.facets.length ? { facets: opts.facets } : {}),
    }),
    signal: opts.signal,
  });
  if (!res.ok || !res.body) throw new Error(`HTTP ${res.status} from /research/stream`);

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  const parser = new SseParser();

  const onFrame = (payload: string) => {
    try {
      const evt = JSON.parse(payload);
      if (evt.type === "progress") {
        opts.onProgress?.(evt as ResearchProgress);
      } else if (evt.type === "done" && evt.result) {
        opts.onDone(evt.result as ResearchResult);
      }
    } catch (err) {
      logIgnored("api", err);
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    parser.feed(decoder.decode(value, { stream: true }), onFrame);
  }
  parser.feed(decoder.decode(), onFrame);
  parser.flush(onFrame);
}

export async function startSwarm(task: string): Promise<SwarmResult> {
  const res = await apiFetch(`${getApiBase()}/swarm/run`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ task }),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as SwarmResult;
}

// ---------------------------------------------------------------------------
// Skill marketplace (P1-2): discover / search / install / run community skills
// ---------------------------------------------------------------------------

export interface SkillMarketItem {
  name: string;
  version: string;
  description: string;
  author: string;
  category: string;
  triggers: string[];
  source: string; // "builtin" | "user" | "project" | "installed"
  path: string;
  has_scripts: boolean;
  installed: boolean;
  remote_slug: string;
}

export interface RemoteSkill {
  name: string;
  slug: string;
  version: string;
  description: string;
  author: string;
  category: string;
  score: number;
  downloads: number;
  stars: number;
  source: string;
  installed: boolean;
  remote_slug: string;
  install_cmd: string;
  url: string;
}

export interface SkillSearchResult {
  query: string;
  local: SkillMarketItem[];
  remote: RemoteSkill[];
  remote_available: boolean;
  note: string;
}

export const getSkillCatalog = () =>
  getJSON<{ count: number; skills: SkillMarketItem[] }>("/skills/market/catalog");

export const searchSkills = (q: string, limit = 20) =>
  getJSON<SkillSearchResult>(
    `/skills/market/search?q=${encodeURIComponent(q)}&limit=${limit}`
  );

export interface InstallSkillOptions {
  namespace?: string;
  version?: string;
  name?: string;
  source?: string;
}

export const installSkill = (slug: string, opts: InstallSkillOptions | string = "skillhub") => {
  const options: InstallSkillOptions = typeof opts === "string" ? { source: opts } : opts;
  return postJSON<{ success: boolean; message: string; data?: any }>("/skills/market/install", {
    slug,
    source: options.source || "skillhub",
    namespace: options.namespace || "",
    version: options.version || "",
    name: options.name || "",
  });
};

export const uninstallSkill = (name: string) =>
  postJSON<{ success: boolean; message: string }>("/skills/market/uninstall", { name });

export const updateSkill = (name: string) =>
  postJSON<{ success: boolean; message: string }>("/skills/market/update", { name });

export const runSkill = (name: string, args?: Record<string, unknown>) =>
  postJSON<{
    success: boolean;
    mode: string;
    name: string;
    output: string;
    error: string;
    instructions: string;
    references: Record<string, string>;
  }>("/skills/market/run", { name, args });


// ---- P1-4: Browser automation ----------------------------------------
export interface BrowserStatus {
  available: boolean;
  browser_installed: boolean;
  running: boolean;
  message: string;
  native?: { frontend_connected: boolean; pending: number };
}

export interface BrowserSnapshot {
  ok: boolean;
  title: string;
  url: string;
  text: string;
  links: string[];
  screenshot: string; // data:image/png;base64,...
  error?: string;
}

export const getBrowserStatus = () => getJSON<BrowserStatus>("/browser/status");

export interface BrowserPolicy {
  homepage: string;
  searchEngine: "bing" | "baidu" | "google";
  permission: "ask" | "read_only" | "allow";
  allowDomains: string;
  blockDomains: string;
}

export interface BrowserPolicyResponse extends BrowserPolicy {
  configured?: boolean;
}

export const getBrowserPolicy = () => getJSON<BrowserPolicyResponse>("/browser/policy");

export const saveBrowserPolicy = (policy: BrowserPolicy) =>
  postJSON<BrowserPolicy>("/browser/policy", policy);

export const browserOpen = (url: string) =>
  postJSON<BrowserSnapshot>("/browser/open", { url });

export const browserAct = (action: string, target = "", value = "") =>
  postJSON<BrowserSnapshot>("/browser/act", { action, target, value });

export const browserClose = () =>
  postJSON<{ ok: boolean; message: string }>("/browser/close", {});

export const browserInstall = () =>
  postJSON<{ ok: boolean; message: string }>("/browser/install", {});

export interface BrowserTab {
  id: string;
  title: string;
  url: string;
  active: boolean;
}

export const getBrowserTabs = () => getJSON<{ ok: boolean; tabs: BrowserTab[] }>("/browser/tabs");

export const browserTab = (action: "new" | "close" | "switch", tabId = "", url = "") =>
  postJSON<{ ok: boolean; id?: string; title?: string; url?: string; active?: boolean; tabs?: BrowserTab[] }>(
    "/browser/tab",
    {
      action,
      tab_id: tabId,
      url,
    }
  );

// ---- Built-in browser helpers (workspace 「网页」 tab) ----------------------
export type BrowserSearchEngine = BrowserPolicy["searchEngine"];

export const BROWSER_PREFS_KEY = "entelechy_browser_settings_v1";
export const SEARCH_ENDPOINTS: Record<BrowserSearchEngine, string> = {
  bing: "https://www.bing.com/search?q=",
  baidu: "https://www.baidu.com/s?wd=",
  google: "https://www.google.com/search?q=",
};

/** 读取本地缓存的浏览器偏好（主页 / 搜索引擎 / 域名策略）。 */
export function loadPrefs(): BrowserPolicy {
  const fallback: BrowserPolicy = {
    homepage: "",
    searchEngine: "bing",
    permission: "ask",
    allowDomains: "",
    blockDomains: "",
  };
  try {
    const raw = window.localStorage.getItem(BROWSER_PREFS_KEY);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw);
    return {
      homepage: typeof parsed.homepage === "string" ? parsed.homepage : "",
      searchEngine: ["bing", "baidu", "google"].includes(parsed.searchEngine) ? parsed.searchEngine : "bing",
      permission: ["ask", "read_only", "allow"].includes(parsed.permission) ? parsed.permission : "ask",
      allowDomains: typeof parsed.allowDomains === "string" ? parsed.allowDomains : "",
      blockDomains: typeof parsed.blockDomains === "string" ? parsed.blockDomains : "",
    };
  } catch {
    return fallback;
  }
}

/** 地址栏输入 → https 网址或搜索引擎查询地址（非网址视为搜索词）。 */
export function normalizeUrl(raw: string, engine: BrowserSearchEngine = "bing"): string {
  const u = raw.trim();
  if (/^https?:\/\//i.test(u)) return u;
  // Treat whitespace or bare words as search queries; otherwise assume a host.
  if (/\s/.test(u) || !/[./]/.test(u)) {
    return `${SEARCH_ENDPOINTS[engine] || SEARCH_ENDPOINTS.bing}${encodeURIComponent(u)}`;
  }
  return `https://${u}`;
}

function parseDomainList(value: string): string[] {
  return value.split(/[\n,，\s]+/).map((s) => s.trim().replace(/^www\./i, "").toLowerCase()).filter(Boolean);
}

/** 域名策略守卫（阻止列表 + 可选允许列表）：返回拦截原因，放行返回 null。 */
export function checkDomain(url: string, prefs: Pick<BrowserPolicy, "allowDomains" | "blockDomains">): string | null {
  try {
    const host = new URL(url).hostname.replace(/^www\./i, "").toLowerCase();
    const blocked = parseDomainList(prefs.blockDomains);
    if (blocked.some((d) => host === d || host.endsWith(`.${d}`))) {
      return `域名 ${host} 在阻止列表中，已拦截`;
    }
    const allow = parseDomainList(prefs.allowDomains);
    if (allow.length > 0 && !allow.some((d) => host === d || host.endsWith(`.${d}`))) {
      return `域名 ${host} 不在允许列表中，已拦截`;
    }
    return null;
  } catch {
    return null;
  }
}

// ------------------------------------------------------------------
// Voice input / speech-to-text (P2-3)
// ------------------------------------------------------------------
export interface VoiceStatus {
  available: boolean;
  backend: string;
  message: string;
}

export interface VoiceTranscript {
  text: string;
  language: string;
  backend: string;
  duration: number;
}

export const getVoiceStatus = () => getJSON<VoiceStatus>("/voice/status");

export async function transcribeVoice(
  blob: Blob,
  language = ""
): Promise<VoiceTranscript> {
  const form = new FormData();
  form.append("file", blob, "audio.wav");
  if (language) form.append("language", language);
  const res = await apiFetch(`${getApiBase()}/voice/transcribe`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    const e = (await res.json().catch(() => ({}))) as any;
    throw new Error(e.detail || `HTTP ${res.status}`);
  }
  return (await res.json()) as VoiceTranscript;
}

export const installVoice = () =>
  postJSON<{ ok: boolean; message: string }>("/voice/install", {});


// ------------------------------------------------------------------
// Code Agent (P2-1): isolated worktrees + test-gated implementation + PR/CI
// ------------------------------------------------------------------
export interface CodeSession {
  id: string;
  repo_path: string;
  task: string;
  base_branch: string;
  branch: string;
  worktree_path: string;
  status:
    | "created"
    | "running"
    | "implemented"
    | "needs_llm"
    | "verified"
    | "test_failed"
    | "pr_open"
    | "failed"
    | "cleaned";
  created_at: number;
  updated_at: number;
  log: string[];
  test_result: {
    ran: boolean;
    success: boolean;
    phase?: string;
    command?: string;
    exit_code?: number;
    output?: string;
    message?: string;
    failed_tests?: string[];
    new_failures?: string[];
    existing_failures?: string[];
    has_new_failures?: boolean;
    failure_analysis?: {
      baseline_available?: boolean;
      baseline_failed?: string[];
      post_failed?: string[];
      new_failures?: string[];
      existing_failures?: string[];
      fixed_failures?: string[];
      has_new_failures?: boolean;
    };
  } | null;
  baseline_test_result?: {
    ran: boolean;
    success: boolean;
    phase?: string;
    command?: string;
    exit_code?: number;
    output?: string;
    message?: string;
    failed_tests?: string[];
  } | null;
  test_command?: string | null;
  local_commit?: { sha?: string; branch?: string; message?: string; files?: string[]; note?: string } | null;
  user_accepted?: boolean | null;
  pr_url: string | null;
  pr_number: number | null;
  diff: string | null;
  error: string | null;
  repair_attempts?: number;
  repair_context?: string | null;
  run_id?: string | null;
  termination_reason?: string | null;
}

export const listCodeSessions = async (): Promise<{ count: number; sessions: CodeSession[] }> => {
  const raw = await getJSON<{ count?: number; sessions?: CodeSession[] }>("/code/sessions");
  const sessions = Array.isArray(raw?.sessions) ? raw.sessions : [];
  return { count: typeof raw?.count === "number" ? raw.count : sessions.length, sessions };
};

export const createCodeSession = (
  repo_path: string,
  task: string,
  base_branch = "main",
  test_command?: string
) =>
  postJSON<CodeSession>("/code/session", {
    repo_path,
    task,
    base_branch,
    ...(test_command && test_command.trim() ? { test_command: test_command.trim() } : {}),
  });

export const runCodeSession = (id: string, maxFixAttempts = 2, timeout = 600) =>
  postJSON<CodeSession>(`/code/${id}/run`, { max_fix_attempts: maxFixAttempts, timeout });

export const verifyCodeSession = (id: string) =>
  postJSON<{
    ran: boolean;
    success: boolean;
    command?: string;
    output?: string;
    message?: string;
    failure_analysis?: {
      baseline_available?: boolean;
      baseline_failed?: string[];
      new_failures?: string[];
      existing_failures?: string[];
      fixed_failures?: string[];
      has_new_failures?: boolean;
    };
  }>(`/code/${id}/verify`, {});

export const baselineCodeSession = (id: string) =>
  postJSON<{ ran: boolean; success: boolean; command?: string; output?: string; message?: string; failed_tests?: string[] }>(
    `/code/${id}/baseline`,
    {}
  );

export const commitCodeSession = (id: string, message?: string) =>
  postJSON<{ success: boolean; commit?: string; branch?: string; files?: string[]; message: string }>(
    `/code/${id}/commit`,
    { message }
  );

export const acceptCodeSession = (id: string, accepted = true) =>
  postJSON<{ success: boolean; session_id: string; user_accepted: boolean }>(
    `/code/${id}/accept`,
    { accepted }
  );

export const openPrCodeSession = (id: string, title?: string, body?: string) =>
  postJSON<{ success: boolean; url?: string; message?: string; commands?: string[] }>(
    `/code/${id}/pr`,
    { title, body }
  );

export const cleanupCodeSession = (id: string) =>
  postJSON<{ success: boolean; message: string }>(`/code/${id}/cleanup`, {});

export const resetCodeSession = (id: string) =>
  postJSON<{ success: boolean; message: string }>(`/code/${id}/reset`, {});

export interface CodeDiff {
  ok: boolean;
  branch?: string;
  files?: { name: string; added: number; removed: number }[];
  raw?: string;
  truncated?: boolean;
  error?: string;
}

export const getCodeDiff = (id: string) =>
  getJSON<CodeDiff>(`/code/${id}/diff`);
export const decideCodeDiffFile = (id: string, file: string, decision: "accept" | "reject" | "undo") =>
  postJSON<{ success: boolean; file: string; decision: string; message: string }>(`/code/${id}/diff/decision`, { file, decision });

// ---- Media generation (P2-4): text-to-video + text-to-3D ----
export interface MediaStatus {
  available: boolean;
  ffmpeg: boolean;
  video_api: boolean;
  glb: boolean;
  message: string;
}

export const getMediaStatus = () => getJSON<MediaStatus>("/media/status");

export const generateVideo = (req: {
  prompt: string;
  images?: string[];
  duration?: number;
  fps?: number;
  style?: string;
  provider?: string;
}) => postJSON<{ ok: boolean; url?: string; path?: string; backend?: string; message?: string }>("/media/video", req);

export const generateModel3d = (req: { prompt: string; format?: string }) =>
  postJSON<{ ok: boolean; url?: string; path?: string; backend?: string; message?: string }>("/media/3d", req);

// ---- Remote access bridge (P2-2): pair / LAN QR / cloud relay / push inbox ----
export interface RemoteStatus {
  enabled: boolean;
  mode: "off" | "lan" | "relay";
  device_token_masked: string | null;
  pairing_code: string | null;
  relay_url: string | null;
  bind_host: string;
  url: string;
  lan_ip: string | null;
  queue_len: number;
  pending_queue_len?: number;
  relay_connected: boolean;
}

export const getRemoteStatus = () => getJSON<RemoteStatus>("/remote/status");
export const pairRemote = () => postJSON<{ ok: boolean; device_token: string; pairing_code: string }>("/remote/pair", {});
export const setRemoteMode = (mode: string, relayUrl?: string, token?: string) =>
  postJSON<RemoteStatus & { ok: boolean; error?: string }>("/remote/set_mode", {
    mode,
    relay_url: relayUrl || "",
    token: token || "",
  });
export const getRemoteQr = () =>
  getJSON<{ ok: boolean; url: string; mode: string; qr_available: boolean; qr_data_uri: string | null }>("/remote/qr");
export const pushRemoteTask = (task: string, token?: string, fromDevice?: string) =>
  postJSON<{ ok: boolean; id: string; queued: number }>("/remote/push", {
    task,
    token: token || "",
    from_device: fromDevice || "phone",
  });
export const pullRemoteTasks = (token?: string, clear?: boolean) =>
  getJSON<{ ok: boolean; items: { id: string; from: string; task: string; created_at: number; status: string }[]; count: number }>(
    `/remote/pull?token=${encodeURIComponent(token || "")}&clear=${clear ? "true" : "false"}`
  );
export const executeRemoteTask = (id: string, token?: string, sessionId?: string) =>
  postJSON<{ ok: boolean; task_id: string; session_id?: string; answer?: string; error?: string }>(
    "/remote/execute",
    { id, token: token || "", session_id: sessionId || "" }
  );

// ------------------------------------------------------------------
// Self-evolution observability (D): episodes / reflections / skills
// ------------------------------------------------------------------
export interface EvolutionStats {
  episodes: number;
  reflections: number;
  skills: number;
  success_rate: number | null;
}

export interface EvolutionEpisode {
  id: number;
  query: string;
  response: string;
  success: boolean;
  created_at: string;
}

export interface EvolutionReflection {
  id: number;
  episode_id: number | null;
  failure_point: string;
  root_cause: string;
  strategy: string;
  linked_skill: string | null;
  created_at: string;
}

export interface EvolutionSkill {
  name: string;
  version: string;
  use_count: number;
  success_rate: number;
  created_at: string;
  summary: string;
}

export interface EvolutionOverview {
  ok: boolean;
  error: string | null;
  db_path: string;
  skill_dir: string;
  stats: EvolutionStats;
  episodes: EvolutionEpisode[];
  reflections: EvolutionReflection[];
  skills: EvolutionSkill[];
}

export const getEvolution = async (): Promise<EvolutionOverview> => {
  const raw = await getJSON<Partial<EvolutionOverview>>("/evolution?limit=50");
  const episodes = Array.isArray(raw?.episodes) ? raw.episodes : [];
  const reflections = Array.isArray(raw?.reflections) ? raw.reflections : [];
  const skills = Array.isArray(raw?.skills) ? raw.skills : [];
  const rawStats = (raw?.stats || {}) as Partial<EvolutionOverview["stats"]>;
  return {
    ok: raw?.ok !== false,
    error: raw?.error ?? null,
    db_path: raw?.db_path || "",
    skill_dir: raw?.skill_dir || "",
    stats: {
      episodes: typeof rawStats.episodes === "number" ? rawStats.episodes : episodes.length,
      reflections: typeof rawStats.reflections === "number" ? rawStats.reflections : reflections.length,
      skills: typeof rawStats.skills === "number" ? rawStats.skills : skills.length,
      success_rate: typeof rawStats.success_rate === "number" ? rawStats.success_rate : null,
    },
    episodes,
    reflections,
    skills,
  };
};

export interface MemoryEpisode {
  id: number;
  query: string;
  response: string;
  success: boolean;
  created_at: string;
  score: number;
  project?: string;
  tags?: string[];
  archived?: boolean;
}
export const searchMemory = (query = "", limit = 30, options?: { project?: string; tag?: string; semantic?: boolean; includeArchived?: boolean }) =>
  getJSON<{ ok: boolean; query: string; items: MemoryEpisode[]; error?: string }>(
    `/memory/search?query=${encodeURIComponent(query)}&limit=${Math.max(1, Math.min(100, Math.round(limit)))}${options?.project ? `&project=${encodeURIComponent(options.project)}` : ""}${options?.tag ? `&tag=${encodeURIComponent(options.tag)}` : ""}${options?.semantic === false ? "&semantic=false" : ""}${options?.includeArchived ? "&include_archived=true" : ""}`,
  );
export const updateMemoryEpisode = async (id: number, payload: { query?: string; response?: string; archived?: boolean }) => {
  const res = await apiFetch(`${getApiBase()}/memory/episodes/${id}`, {
    method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as { ok: boolean; id: number; archived?: boolean };
};
export const deleteMemoryEpisode = async (id: number): Promise<void> => {
  const res = await apiFetch(`${getApiBase()}/memory/episodes/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
};

// --- P3 explicit memory productization (retention / hard delete / project access) ---
export interface ExplicitMemoryItem {
  id: string;
  kind: "preference" | "correction" | "project_context" | string;
  content: string;
  project: string;
  source: string;
  status: string;
  version: number;
  expires_at?: number | null;
  created_at?: number;
  updated_at?: number;
  deleted_at?: number | null;
}
export const listExplicitMemories = (options?: { project?: string; kind?: string; includeDeleted?: boolean; includeExpired?: boolean }) =>
  getJSON<{ memories: ExplicitMemoryItem[]; count: number }>(
    `/memory/explicit?${[
      options?.project ? `project=${encodeURIComponent(options.project)}` : "",
      options?.kind ? `kind=${encodeURIComponent(options.kind)}` : "",
      options?.includeDeleted ? "include_deleted=true" : "",
      options?.includeExpired ? "include_expired=true" : "",
    ].filter(Boolean).join("&")}`,
  );
export const createExplicitMemory = (payload: { kind: string; content: string; project?: string; expires_at?: number | null }) =>
  postJSON<ExplicitMemoryItem>("/memory/explicit", payload);
export const updateExplicitMemory = (id: string, payload: { kind?: string; content?: string; project?: string; expires_at?: number | null }) =>
  postJSON<{ memory: ExplicitMemoryItem; versions: unknown[] }>(`/memory/explicit/${encodeURIComponent(id)}`, payload);
export const deleteExplicitMemory = async (id: string, hard = false): Promise<{ ok: boolean; hard?: boolean; purged?: boolean }> => {
  const res = await apiFetch(`${getApiBase()}/memory/explicit/${encodeURIComponent(id)}${hard ? "?hard=true" : ""}`, { method: "DELETE" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as { ok: boolean; hard?: boolean; purged?: boolean };
};
export const getMemoryRetentionPolicy = () =>
  getJSON<{ explicit_retention_days: number; policy: string }>("/memory/retention/policy");
export const cleanupMemoryRetention = (days?: number) =>
  postJSON<{ ok: boolean; purged: number; tombstones: number; expired: number; retention_days: number }>(
    "/memory/retention/cleanup",
    days === undefined ? {} : { days },
  );
export const getMemoryProjectAccess = (project: string) =>
  getJSON<{ project: string; allowed: boolean; disabled: boolean }>(
    `/memory/projects/access?project=${encodeURIComponent(project)}`,
  );
export const setMemoryProjectAccess = (project: string, allowed: boolean) =>
  postJSON<{ project: string; allowed: boolean; disabled: boolean }>("/memory/projects/access", { project, allowed });

export interface TelemetrySettings {
  enabled: boolean;
  anonymous_id: string | null;
  local_only: boolean;
  buffer_limit: number;
  event_count: number;
  updated_at: number | null;
  app_version: string;
}

export interface TelemetryEvent {
  kind: "crash" | "quality";
  ts: number;
  app_version: string;
  os: string;
  anonymous_id?: string | null;
  source?: string;
  error_type?: string;
  message?: string;
  component?: string;
  operation?: string;
  metric?: string;
  value?: number;
  unit?: string;
}

export const getTelemetrySettings = () => getJSON<TelemetrySettings>("/telemetry/settings");
export const setTelemetryEnabled = (enabled: boolean) =>
  postJSON<TelemetrySettings>("/telemetry/settings", { enabled });
export const listTelemetryEvents = (limit = 50) =>
  getJSON<{ events: TelemetryEvent[]; settings: TelemetrySettings }>(`/telemetry/events?limit=${limit}`);
export const clearTelemetryEvents = async (): Promise<{ ok: boolean; removed: number }> => {
  const res = await apiFetch(`${getApiBase()}/telemetry/events`, { method: "DELETE" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as { ok: boolean; removed: number };
};
export const reportTelemetryCrash = (payload: {
  error_type: string;
  message: string;
  stack?: string;
  source?: string;
  component?: string;
  operation?: string;
}) => postJSON<{ recorded: boolean }>("/telemetry/crash", payload);
export const updateEvolutionReflection = async (id: number, payload: { failure_point?: string; root_cause?: string; strategy?: string }) => {
  const res = await apiFetch(`${getApiBase()}/evolution/reflections/${id}`, {
    method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as { ok: boolean; id: number };
};
export const deleteEvolutionReflection = async (id: number): Promise<void> => {
  const res = await apiFetch(`${getApiBase()}/evolution/reflections/${id}`, { method: "DELETE" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
};
export const updateEvolutionSkill = async (name: string, summary: string) => {
  const res = await apiFetch(`${getApiBase()}/evolution/skills/${encodeURIComponent(name)}`, {
    method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ summary }),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return (await res.json()) as { ok: boolean; name: string };
};
export const deleteEvolutionSkill = async (name: string): Promise<void> => {
  const res = await apiFetch(`${getApiBase()}/evolution/skills/${encodeURIComponent(name)}`, { method: "DELETE" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
};

export interface SkillCandidate {
  candidate_id: string;
  name: string;
  content: string;
  preconditions: string[];
  plan: string[];
  tools: string[];
  validators: string[];
  permissions: string[];
  fallback: string;
  source_task_id: string | null;
  evidence_ids: string[];
  status: string;
  created_at: string;
}

export const listSkillCandidates = (status?: string) =>
  getJSON<{ candidates: SkillCandidate[]; count: number }>(
    `/evolution/candidates${status ? `?status=${encodeURIComponent(status)}` : ""}`,
  );

export async function promoteSkillCandidate(
  candidateId: string,
  evidence: {
    regression_total: number;
    regression_passed: number;
    attack_total: number;
    attack_passed: number;
    transfer_gain_confirmed: boolean;
    judge_approved?: boolean;
    evidence_ids?: string[];
    baseline_permissions?: string[];
  },
): Promise<{ promoted: boolean; status: string; reasons: string[]; candidate_id: string }> {
  return postJSON(`/evolution/candidates/${encodeURIComponent(candidateId)}/promote`, evidence);
}

// ---------------------------------------------------------------------------
// Background / async tasks (parallel sub-agents)
// ---------------------------------------------------------------------------

export async function spawnBackgroundTask(opts: {
  sessionId?: string | null;
  prompt: string;
  title?: string;
  priority?: number;
  maxRetries?: number;
  dependsOn?: string[];
  signal?: AbortSignal;
}): Promise<BackgroundTask> {
  const res = await apiFetch(`${getApiBase()}/tasks/background`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      session_id: opts.sessionId ?? null,
      prompt: opts.prompt,
      title: opts.title ?? "后台任务",
      priority: opts.priority ?? 0,
      max_retries: opts.maxRetries ?? 1,
      depends_on: opts.dependsOn ?? [],
    }),
    signal: opts.signal,
  });
  if (!res.ok) {
    const detail = await res.text().catch(() => "");
    throw new Error(`HTTP ${res.status} from /tasks/background: ${detail.slice(0, 200)}`);
  }
  const data = (await res.json()) as { task: BackgroundTask };
  return data.task;
}

export async function retryBackgroundTask(taskId: string): Promise<BackgroundTask> {
  const res = await apiFetch(`${getApiBase()}/tasks/background/${encodeURIComponent(taskId)}/retry`, { method: "POST" });
  if (!res.ok) throw new Error(`HTTP ${res.status} from retry`);
  const data = (await res.json()) as { task: BackgroundTask };
  return data.task;
}

export async function getBackgroundTask(taskId: string): Promise<{ task: BackgroundTask; events: BackgroundTaskEvent[] }> {
  return getJSON(`/tasks/background/${encodeURIComponent(taskId)}`);
}

export async function listBackgroundTasks(sessionId?: string | null): Promise<BackgroundTask[]> {
  const q = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : "";
  const data = await getJSON<{ tasks: BackgroundTask[] }>(`/tasks/background${q}`);
  return data.tasks;
}

export async function cancelBackgroundTask(taskId: string): Promise<boolean> {
  const res = await apiFetch(`${getApiBase()}/tasks/background/${encodeURIComponent(taskId)}/cancel`, {
    method: "POST",
  });
  if (!res.ok) throw new Error(`HTTP ${res.status} from cancel`);
  const data = (await res.json()) as { cancelled: boolean };
  return data.cancelled;
}

export async function pauseBackgroundTask(taskId: string): Promise<BackgroundTask> {
  const res = await apiFetch(`${getApiBase()}/tasks/background/${encodeURIComponent(taskId)}/pause`, {
    method: "POST",
  });
  if (!res.ok) throw new Error(`HTTP ${res.status} from pause`);
  const data = (await res.json()) as { task: BackgroundTask };
  return data.task;
}

export async function resumeBackgroundTask(taskId: string): Promise<BackgroundTask> {
  const res = await apiFetch(`${getApiBase()}/tasks/background/${encodeURIComponent(taskId)}/resume`, {
    method: "POST",
  });
  if (!res.ok) throw new Error(`HTTP ${res.status} from resume`);
  const data = (await res.json()) as { task: BackgroundTask };
  return data.task;
}

/**
 * Stream a background task's live events via SSE. The server replays buffered
 * history first, then follows live until a terminal status event.
 */
export async function streamBackgroundTask(opts: {
  taskId: string;
  signal?: AbortSignal;
  onEvent: (ev: BackgroundTaskEvent) => void;
}): Promise<void> {
  const res = await apiFetch(
    `${getApiBase()}/tasks/background/${encodeURIComponent(opts.taskId)}/stream`,
    { headers: { Accept: "text/event-stream" }, signal: opts.signal },
  );
  if (!res.ok || !res.body) throw new Error(`HTTP ${res.status} from task stream`);

  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  const parser = new SseParser();

  const onFrame = (payload: string) => {
    try {
      opts.onEvent(JSON.parse(payload) as BackgroundTaskEvent);
    } catch (err) {
      logIgnored("api", err);
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    parser.feed(decoder.decode(value, { stream: true }), onFrame);
  }
  parser.feed(decoder.decode(), onFrame);
  parser.flush(onFrame);
}

// ---- Capability center (DSH-style capability config + inventory) ----------
export type CapabilityValue = string | number;

export interface CapabilityFieldOption {
  value: string;
  label_key: string;
}

export interface CapabilityField {
  key: string;
  kind: "text" | "number" | "select" | "textarea";
  label_key: string;
  hint_key: string;
  placeholder?: string;
  options?: CapabilityFieldOption[];
  min?: number;
  max?: number;
  step?: number;
}

export interface CapabilityNamespace {
  id: string;
  title_key: string;
  desc_key: string;
  writable: boolean;
  configured?: boolean;
  values: Record<string, CapabilityValue>;
  defaults: Record<string, CapabilityValue>;
  overridden: Record<string, boolean>;
  fields: CapabilityField[];
}

export interface CapabilitiesConfig {
  revision: string;
  writable: boolean;
  namespaces: CapabilityNamespace[];
}

export const getCapabilitiesConfig = () => getJSON<CapabilitiesConfig>("/capabilities/config");

export const saveCapabilitiesConfig = (payload: {
  namespace: string;
  patch: Record<string, CapabilityValue>;
  revision: string;
}) => postJSON<{ ok: boolean; config: CapabilitiesConfig }>("/capabilities/config", payload);

export type CapabilityStatus = "enabled" | "disabled" | "conditional" | "failed";
export type CapabilityKind = "profile" | "skill" | "mcp" | "gateway" | "browser" | "computer";

export interface CapabilityItem {
  id: string;
  kind: CapabilityKind;
  group: string;
  name: string;
  short: string;
  status: CapabilityStatus;
  enabled: boolean;
  conditional: boolean;
  failed: boolean;
  source: string;
  description: string;
  condition_kind?: string | null;
  config_state: string;
  runtime?: string | null;
  counts?: Record<string, number> | null;
  tools?: { name: string; prefixed?: string; description?: string }[] | null;
  meta?: Record<string, any>;
}

export interface CapabilityGroup {
  id: string;
  title_key: string;
  subtitle_key: string;
  items: CapabilityItem[];
  errors: string[];
}

export interface CapabilitiesInventory {
  ok: boolean;
  generated_at: number;
  default_profile: string;
  counts: { total: number; enabled: number; failed: number };
  groups: CapabilityGroup[];
}

export const getCapabilitiesInventory = () =>
  getJSON<CapabilitiesInventory>("/capabilities/inventory");

export const refreshMcpServer = (name: string) =>
  postJSON<{ ok: boolean; tools: number }>(`/mcp/servers/${encodeURIComponent(name)}/refresh`, {});

// ---- Computer use status / permission guidance -----------------------------
export interface ComputerStatus {
  platform: string;
  supported: boolean;
  screen_recording: boolean;
  accessibility: boolean;
  ax_trusted?: boolean;
  screen?: { width: number; height: number; scale: number } | null;
  frontmost_app?: string | null;
  hint?: string;
  note?: string;
}

export interface ComputerPermissionResult {
  screen_recording: boolean;
  accessibility: boolean;
  prompted?: { screen_recording: boolean; accessibility: boolean };
  opened?: unknown;
  errors?: string[];
  hint?: string;
}

export const getComputerStatus = () => getJSON<ComputerStatus>("/computer/status");

export const requestComputerPermissions = (openSettings = false) =>
  postJSON<ComputerPermissionResult>("/computer/request-permissions", { open_settings: openSettings });

// ---- Capability market (local skills + SkillHub ecosystem) ------------------
export interface MarketRemoteSkill {
  name: string;
  slug: string;
  namespace?: string;
  canonical?: string;
  version?: string;
  description: string;
  category: string;
  category_label?: string;
  author: string;
  publisher?: string;
  verified?: boolean;
  source?: string;
  icon_url?: string;
  homepage?: string;
  stars: number;
  downloads: number;
  installs?: number;
  tags: string[];
  url: string;
  installed: boolean;
}

export interface MarketCategory {
  key: string;
  label: string;
  label_en: string;
}

export interface MarketLocalSkill {
  name: string;
  version?: string;
  description?: string;
  author?: string;
  category?: string;
  triggers?: string[];
  source: string;
  path?: string;
  has_scripts?: boolean;
  installed?: boolean;
  remote_slug?: string;
}

export interface CapabilitiesMarket {
  ok: boolean;
  configured: boolean;
  key_hint: string;
  query: string;
  local: MarketLocalSkill[];
  remote: MarketRemoteSkill[];
  total: number;
  source: string;
  categories?: MarketCategory[];
  note: string;
  errors: string[];
}

export interface MarketKeyResult {
  ok: boolean;
  configured: boolean;
  valid: boolean;
  note: string;
}

export const getCapabilitiesMarket = (query = "", limit = 24) => {
  const params = new URLSearchParams();
  if (query) params.set("query", query);
  params.set("limit", String(limit));
  return getJSON<CapabilitiesMarket>(`/capabilities/market?${params.toString()}`);
};

export const saveMarketKey = (apiKey: string) =>
  postJSON<MarketKeyResult>("/capabilities/market/key", { api_key: apiKey });
