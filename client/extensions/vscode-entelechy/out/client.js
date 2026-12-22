"use strict";
var __createBinding = (this && this.__createBinding) || (Object.create ? (function(o, m, k, k2) {
    if (k2 === undefined) k2 = k;
    var desc = Object.getOwnPropertyDescriptor(m, k);
    if (!desc || ("get" in desc ? !m.__esModule : desc.writable || desc.configurable)) {
      desc = { enumerable: true, get: function() { return m[k]; } };
    }
    Object.defineProperty(o, k2, desc);
}) : (function(o, m, k, k2) {
    if (k2 === undefined) k2 = k;
    o[k2] = m[k];
}));
var __setModuleDefault = (this && this.__setModuleDefault) || (Object.create ? (function(o, v) {
    Object.defineProperty(o, "default", { enumerable: true, value: v });
}) : function(o, v) {
    o["default"] = v;
});
var __importStar = (this && this.__importStar) || (function () {
    var ownKeys = function(o) {
        ownKeys = Object.getOwnPropertyNames || function (o) {
            var ar = [];
            for (var k in o) if (Object.prototype.hasOwnProperty.call(o, k)) ar[ar.length] = k;
            return ar;
        };
        return ownKeys(o);
    };
    return function (mod) {
        if (mod && mod.__esModule) return mod;
        var result = {};
        if (mod != null) for (var k = ownKeys(mod), i = 0; i < k.length; i++) if (k[i] !== "default") __createBinding(result, mod, k[i]);
        __setModuleDefault(result, mod);
        return result;
    };
})();
Object.defineProperty(exports, "__esModule", { value: true });
exports.EntelechyClient = exports.DEFAULT_SERVER_URL = exports.AUTO_SERVER_CANDIDATES = exports.CLI_SERVER_URL = exports.DESKTOP_SERVER_URL = void 0;
exports.configuredServerUrl = configuredServerUrl;
exports.clientFromConfig = clientFromConfig;
exports.resetServerCache = resetServerCache;
exports.resolveClientFromConfig = resolveClientFromConfig;
exports.workspaceFolder = workspaceFolder;
// Entelechy VS Code 扩展 —— 本地 API 客户端（W13c 与桌面 API 对齐）。
// 与 entelechy/api_server.py 的 REST / SSE 端点对接：
// /health /version /task /task/stream /permissions/approve /approvals/pending
// /runs/{id} /runs/{id}/cancel /runs/{id}/events?format=legacy&after=N
const vscode = __importStar(require("vscode"));
/** 桌面 sidecar 默认端口。 */
exports.DESKTOP_SERVER_URL = 'http://127.0.0.1:18755';
/** `entelechy serve` 默认端口。 */
exports.CLI_SERVER_URL = 'http://127.0.0.1:8000';
exports.AUTO_SERVER_CANDIDATES = [exports.DESKTOP_SERVER_URL, exports.CLI_SERVER_URL];
exports.DEFAULT_SERVER_URL = exports.DESKTOP_SERVER_URL;
class EntelechyClient {
    baseUrl;
    constructor(baseUrl) {
        this.baseUrl = baseUrl;
    }
    /** 规范化后的服务器地址（去掉尾部斜杠）。 */
    get url() {
        return this.baseUrl.replace(/\/+$/, '');
    }
    taskBody(opts) {
        const body = {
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
    async health(timeoutMs = 3000) {
        const res = await fetch(`${this.url}/health`, { signal: AbortSignal.timeout(timeoutMs) });
        if (!res.ok) {
            throw new Error(`health ${res.status}`);
        }
        return (await res.json());
    }
    /** GET /version —— 后端运行时版本。 */
    async version() {
        const res = await fetch(`${this.url}/version`, { signal: AbortSignal.timeout(3000) });
        if (!res.ok) {
            throw new Error(`version ${res.status}`);
        }
        return (await res.json());
    }
    /** POST /task —— 非流式任务（ReAct + 工具）。 */
    async runTask(opts) {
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
        return (await res.json());
    }
    /**
     * POST /task/stream —— SSE 流式任务（Run + legacy 事件）。
     */
    async runTaskStream(opts, onEvent, signal) {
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
    async streamRunEvents(runId, afterSeq, onEvent, signal) {
        const res = await fetch(`${this.url}/runs/${encodeURIComponent(runId)}/events?format=legacy&after=${Math.max(0, Math.floor(afterSeq || 0))}`, { headers: { Accept: 'text/event-stream' }, signal });
        if (!res.ok || !res.body) {
            const body = await res.text().catch(() => '');
            throw new Error(`runs/events ${res.status}: ${body.slice(0, 300)}`);
        }
        return this.consumeSse(res, onEvent, runId);
    }
    /** POST /permissions/approve —— 按 request_id 提交持久审批决定。 */
    async decideApproval(requestId, decision, authorizer = 'vscode') {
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
        return (await res.json());
    }
    /** GET /approvals/pending —— 服务重启后仍可展示并继续的待审批任务。 */
    async pendingApprovals(sessionId) {
        const query = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : '';
        const res = await fetch(`${this.url}/approvals/pending${query}`, {
            signal: AbortSignal.timeout(5000),
        });
        if (!res.ok) {
            throw new Error(`approvals/pending ${res.status}`);
        }
        return (await res.json());
    }
    /** GET /runs/{run_id} —— 查询 Run 状态、工具调用与审批。 */
    async getRun(runId) {
        const res = await fetch(`${this.url}/runs/${encodeURIComponent(runId)}`, {
            signal: AbortSignal.timeout(5000),
        });
        if (!res.ok) {
            throw new Error(`runs/${runId} ${res.status}`);
        }
        return (await res.json());
    }
    /** POST /runs/{run_id}/cancel —— 显式取消 Run（区别于仅断开 SSE）。 */
    async cancelRun(runId, reason = 'vscode_cancel') {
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
        return (await res.json());
    }
    async consumeSse(res, onEvent, fixedRunId) {
        if (!res.body) {
            return { finalAnswer: '', lastSeq: 0 };
        }
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buffer = '';
        let finalAnswer = '';
        let sessionId;
        let runId = fixedRunId;
        let lastSeq = 0;
        let finalStatus;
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
                let ev;
                try {
                    ev = JSON.parse(payload);
                }
                catch {
                    onEvent({ type: 'raw', content: payload });
                    continue;
                }
                const evAny = ev;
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
exports.EntelechyClient = EntelechyClient;
function configuredServerUrl() {
    const cfg = vscode.workspace.getConfiguration('entelechy');
    return (cfg.get('serverUrl', '') ?? '').trim();
}
/** 同步构造（显式配置 > 默认桌面端口）；自动探测请用 resolveClientFromConfig。 */
function clientFromConfig() {
    const configured = configuredServerUrl();
    return new EntelechyClient(configured && configured.toLowerCase() !== 'auto' ? configured : exports.DEFAULT_SERVER_URL);
}
let autoCache;
const AUTO_CACHE_MS = 20000;
function resetServerCache() {
    autoCache = undefined;
}
/**
 * 解析当前客户端：显式配置优先；留空/auto 时自动探测 18755（桌面）与 8000（CLI）。
 */
async function resolveClientFromConfig(force = false) {
    const configured = configuredServerUrl();
    if (configured && configured.toLowerCase() !== 'auto') {
        return new EntelechyClient(configured);
    }
    const now = Date.now();
    if (!force && autoCache && now - autoCache.at < AUTO_CACHE_MS) {
        return new EntelechyClient(autoCache.url);
    }
    let selected = exports.DEFAULT_SERVER_URL;
    for (const candidate of exports.AUTO_SERVER_CANDIDATES) {
        try {
            await new EntelechyClient(candidate).health(800);
            selected = candidate;
            break;
        }
        catch {
            // 尝试下一个候选端口
        }
    }
    autoCache = { url: selected, at: now };
    return new EntelechyClient(selected);
}
/** 当前工作区根目录（folder 参数，供后端本地文件工具使用）。 */
function workspaceFolder() {
    const folders = vscode.workspace.workspaceFolders;
    if (folders && folders.length > 0) {
        return folders[0].uri.fsPath;
    }
    return '';
}
//# sourceMappingURL=client.js.map