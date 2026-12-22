// Entelechy VS Code 扩展 —— 本地 API 客户端（W13c 与桌面 API 对齐）。
// 与 entelechy/api_server.py 的 REST / SSE 端点对接：
// /health /version /task /task/stream /permissions/approve /approvals/pending
// /runs/{id} /runs/{id}/cancel /runs/{id}/events?format=legacy&after=N
import * as vscode from 'vscode';

/** 桌面 sidecar 默认端口。 */
export const DESKTOP_SERVER_URL = 'http://127.0.0.1:18755';
/** `entelechy serve` 默认端口。 */
export const CLI_SERVER_URL = 'http://127.0.0.1:8000';
export const AUTO_SERVER_CANDIDATES = [DESKTOP_SERVER_URL, CLI_SERVER_URL] as const;
export const DEFAULT_SERVER_URL = DESKTOP_SERVER_URL;

export interface HealthInfo {
  status: string;
  connected: boolean;
  needs_setup: boolean;
  components: Record<string, { status: string; provider?: string }>;
}

export interface VersionInfo {
  app: string;
  version: string;
  api: string;
}

export interface TaskResult {
  answer: string;
  iterations: number;
  tool_calls: Array<Record<string, unknown>>;
  session_id: string;
}

export interface ApprovalInfo {
  request_id: string;
  tool_name?: string;
  tool?: string;
  arguments?: Record<string, unknown>;
  run_id: string;
  invocation_id?: string;
  session_id?: string;
  run_status?: string;
  task?: string | null;
  folder?: string;
  decision?: string;
}

export interface PendingApprovalsResp {
  approvals: ApprovalInfo[];
  count: number;
}

export interface RunDetail {
  run_id: string;
  status: string;
  session_id?: string;
  error?: string | null;
  [key: string]: unknown;
}

export type ApprovalDecision = 'allowed_once' | 'denied' | 'expired' | 'unavailable';

export interface StreamResult {
  finalAnswer: string;
  sessionId?: string;
  runId?: string;
  lastSeq: number;
  finalStatus?: string;
}

export type StreamEvent =
  | { type: 'answer'; content: string }
  | { type: 'error'; content: string }
  | { type: 'raw'; content: string }
  | { type: string; [k: string]: unknown };

export interface TaskOptions {
  task: string;
  sessionId?: string;
  project?: string;
  folder?: string;
  /**
   * 仅显式 true 时才自动确认工具调用；默认 false（W13c）。
   * 工具副作用默认走持久审批，由面板审批卡/桌面审批处理。
   */
  autoConfirm?: boolean;
}

export class EntelechyClient {
  constructor(private baseUrl: string) {}

  /** 规范化后的服务器地址（去掉尾部斜杠）。 */
  get url(): string {
    return this.baseUrl.replace(/\/+$/, '');
  }

  private taskBody(opts: TaskOptions): Record<string, unknown> {
    const body: Record<string, unknown> = {
      task: opts.task,
      session_id: opts.sessionId,
      project: opts.project ?? 'vscode',
      folder: opts.folder ?? '',
    };
    // W13c: 不再默认 auto_confirm=true；只有调用方显式要求才发送 true。
    if (opts.autoConfirm === true) {
      body.auto_confirm = true;
    }
    return body;
  }

  /** GET /health —— 服务器可达性 + LLM 配置状态。 */
  async health(timeoutMs = 3000): Promise<HealthInfo> {
    const res = await fetch(`${this.url}/health`, { signal: AbortSignal.timeout(timeoutMs) });
    if (!res.ok) {
      throw new Error(`health ${res.status}`);
    }
    return (await res.json()) as HealthInfo;
  }

  /** GET /version —— 后端运行时版本。 */
  async version(): Promise<VersionInfo> {
    const res = await fetch(`${this.url}/version`, { signal: AbortSignal.timeout(3000) });
    if (!res.ok) {
      throw new Error(`version ${res.status}`);
    }
    return (await res.json()) as VersionInfo;
  }

  /** POST /task —— 非流式任务（ReAct + 工具）。 */
  async runTask(opts: TaskOptions): Promise<TaskResult> {
    const res = await fetch(`${this.url}/task`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(this.taskBody(opts)),
      signal: AbortSignal.timeout(600000),
    });
    if (!res.ok) {
      const body = await res.text().catch(() => '');
      throw new Error(`task ${res.status}: ${body.slice(0, 300)}`);
    }
    return (await res.json()) as TaskResult;
  }

  /**
   * POST /task/stream —— SSE 流式任务（Run + legacy 事件）。
   */
  async runTaskStream(
    opts: TaskOptions,
    onEvent: (e: StreamEvent) => void,
    signal?: AbortSignal,
  ): Promise<StreamResult> {
    const res = await fetch(`${this.url}/task/stream`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(this.taskBody(opts)),
      signal,
    });
    if (!res.ok || !res.body) {
      const body = await res.text().catch(() => '');
      throw new Error(`task/stream ${res.status}: ${body.slice(0, 300)}`);
    }
    return this.consumeSse(res, onEvent);
  }

  /**
   * GET /runs/{run_id}/events?format=legacy&after=N —— 审批后/重连时继续订阅同一 Run。
   */
  async streamRunEvents(
    runId: string,
    afterSeq: number,
    onEvent: (e: StreamEvent) => void,
    signal?: AbortSignal,
  ): Promise<StreamResult> {
    const res = await fetch(
      `${this.url}/runs/${encodeURIComponent(runId)}/events?format=legacy&after=${Math.max(0, Math.floor(afterSeq || 0))}`,
      { headers: { Accept: 'text/event-stream' }, signal },
    );
    if (!res.ok || !res.body) {
      const body = await res.text().catch(() => '');
      throw new Error(`runs/events ${res.status}: ${body.slice(0, 300)}`);
    }
    return this.consumeSse(res, onEvent, runId);
  }

  /** POST /permissions/approve —— 按 request_id 提交持久审批决定。 */
  async decideApproval(
    requestId: string,
    decision: ApprovalDecision,
    authorizer = 'vscode',
  ): Promise<{ request_id: string; decision: string; run_id?: string; status?: string }> {
    const res = await fetch(`${this.url}/permissions/approve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ request_id: requestId, decision, authorizer }),
      signal: AbortSignal.timeout(15000),
    });
    if (!res.ok) {
      const body = await res.text().catch(() => '');
      throw new Error(`permissions/approve ${res.status}: ${body.slice(0, 300)}`);
    }
    return (await res.json()) as { request_id: string; decision: string; run_id?: string; status?: string };
  }

  /** GET /approvals/pending —— 服务重启后仍可展示并继续的待审批任务。 */
  async pendingApprovals(sessionId?: string): Promise<PendingApprovalsResp> {
    const query = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : '';
    const res = await fetch(`${this.url}/approvals/pending${query}`, {
      signal: AbortSignal.timeout(5000),
    });
    if (!res.ok) {
      throw new Error(`approvals/pending ${res.status}`);
    }
    return (await res.json()) as PendingApprovalsResp;
  }

  /** GET /runs/{run_id} —— 查询 Run 状态、工具调用与审批。 */
  async getRun(runId: string): Promise<RunDetail> {
    const res = await fetch(`${this.url}/runs/${encodeURIComponent(runId)}`, {
      signal: AbortSignal.timeout(5000),
    });
    if (!res.ok) {
      throw new Error(`runs/${runId} ${res.status}`);
    }
    return (await res.json()) as RunDetail;
  }

  /** POST /runs/{run_id}/cancel —— 显式取消 Run（区别于仅断开 SSE）。 */
  async cancelRun(runId: string, reason = 'vscode_cancel'): Promise<RunDetail> {
    const res = await fetch(`${this.url}/runs/${encodeURIComponent(runId)}/cancel`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason }),
      signal: AbortSignal.timeout(10000),
    });
    if (!res.ok) {
      const body = await res.text().catch(() => '');
      throw new Error(`runs/cancel ${res.status}: ${body.slice(0, 300)}`);
    }
    return (await res.json()) as RunDetail;
  }

  private async consumeSse(
    res: Response,
    onEvent: (e: StreamEvent) => void,
    fixedRunId?: string,
  ): Promise<StreamResult> {
    if (!res.body) {
      return { finalAnswer: '', lastSeq: 0 };
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let finalAnswer = '';
    let sessionId: string | undefined;
    let runId: string | undefined = fixedRunId;
    let lastSeq = 0;
    let finalStatus: string | undefined;

    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        break;
      }
      buffer += decoder.decode(value, { stream: true });
      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = frames.pop() ?? '';
      for (const frame of frames) {
        const line = frame
          .split(/\r?\n/)
          .find((l) => l.startsWith('data:'));
        if (!line) {
          continue;
        }
        const payload = line.slice(5).trim();
        if (!payload) {
          continue;
        }
        let ev: StreamEvent;
        try {
          ev = JSON.parse(payload) as StreamEvent;
        } catch {
          onEvent({ type: 'raw', content: payload });
          continue;
        }
        const evAny = ev as Record<string, unknown>;
        if (typeof evAny.run_id === 'string' && evAny.run_id) {
          runId = evAny.run_id;
        }
        if (typeof evAny.seq === 'number' && evAny.seq > lastSeq) {
          lastSeq = evAny.seq;
        }
        if (ev.type === 'answer') {
          const c = evAny.content;
          if (typeof c === 'string') {
            finalAnswer = c;
          }
        }
        if (ev.type === 'done') {
          const sid = evAny.session_id;
          if (typeof sid === 'string' && sid !== '') {
            sessionId = sid;
          }
          const status = evAny.status;
          if (typeof status === 'string' && status !== '') {
            finalStatus = status;
          }
        }
        onEvent(ev);
      }
    }
    return { finalAnswer, sessionId, runId, lastSeq, finalStatus };
  }
}

export function configuredServerUrl(): string {
  const cfg = vscode.workspace.getConfiguration('entelechy');
  return (cfg.get<string>('serverUrl', '') ?? '').trim();
}

/** 同步构造（显式配置 > 默认桌面端口）；自动探测请用 resolveClientFromConfig。 */
export function clientFromConfig(): EntelechyClient {
  const configured = configuredServerUrl();
  return new EntelechyClient(configured && configured.toLowerCase() !== 'auto' ? configured : DEFAULT_SERVER_URL);
}

let autoCache: { url: string; at: number } | undefined;
const AUTO_CACHE_MS = 20000;

export function resetServerCache(): void {
  autoCache = undefined;
}

/**
 * 解析当前客户端：显式配置优先；留空/auto 时自动探测 18755（桌面）与 8000（CLI）。
 */
export async function resolveClientFromConfig(force = false): Promise<EntelechyClient> {
  const configured = configuredServerUrl();
  if (configured && configured.toLowerCase() !== 'auto') {
    return new EntelechyClient(configured);
  }
  const now = Date.now();
  if (!force && autoCache && now - autoCache.at < AUTO_CACHE_MS) {
    return new EntelechyClient(autoCache.url);
  }
  let selected: string = DEFAULT_SERVER_URL;
  for (const candidate of AUTO_SERVER_CANDIDATES) {
    try {
      await new EntelechyClient(candidate).health(800);
      selected = candidate;
      break;
    } catch {
      // 尝试下一个候选端口
    }
  }
  autoCache = { url: selected, at: now };
  return new EntelechyClient(selected);
}

/** 当前工作区根目录（folder 参数，供后端本地文件工具使用）。 */
export function workspaceFolder(): string {
  const folders = vscode.workspace.workspaceFolders;
  if (folders && folders.length > 0) {
    return folders[0].uri.fsPath;
  }
  return '';
}
