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
exports.ChatPanel = void 0;
exports.showInlineDiff = showInlineDiff;
// Entelechy VS Code 扩展 —— Webview 聊天面板（W13c）。
// 对齐桌面 API：SSE 流式任务、持久审批（允许一次/拒绝）、重启待审批恢复、
// 显式取消 Run、断开输出不取消，以及审批前内联 Diff 预览。
const fs = __importStar(require("fs"));
const path = __importStar(require("path"));
const vscode = __importStar(require("vscode"));
const client_1 = require("./client");
const DECISION_LABEL = {
    allowed_once: { state: 'approved', label: '已批准（允许一次）' },
    denied: { state: 'denied', label: '已拒绝' },
    expired: { state: 'expired', label: '已过期' },
    unavailable: { state: 'needs_review', label: '需核查（不可用）' },
};
function languageForPath(filePath) {
    const ext = path.extname(filePath).toLowerCase();
    const map = {
        '.ts': 'typescript',
        '.tsx': 'typescriptreact',
        '.js': 'javascript',
        '.jsx': 'javascriptreact',
        '.py': 'python',
        '.json': 'json',
        '.md': 'markdown',
        '.css': 'css',
        '.html': 'html',
        '.yml': 'yaml',
        '.yaml': 'yaml',
        '.sh': 'shellscript',
    };
    return map[ext] || 'plaintext';
}
/** 用 VS Code 原生 diff 视图展示修改前后内容（内联 Diff 预览）。 */
async function showInlineDiff(original, proposed, languageId, title) {
    const left = await vscode.workspace.openTextDocument({ content: original, language: languageId });
    const right = await vscode.workspace.openTextDocument({ content: proposed, language: languageId });
    await vscode.commands.executeCommand('vscode.diff', left.uri, right.uri, title, { preview: true });
}
function approvalFromPending(approval) {
    return {
        request_id: approval.request_id,
        run_id: approval.run_id,
        invocation_id: approval.invocation_id,
        tool: approval.tool_name || approval.tool || 'tool',
        arguments: approval.arguments || {},
        session_id: approval.session_id,
        task: approval.task,
        folder: approval.folder,
        seq: 0,
        detail: '等待用户授权',
        restored: true,
    };
}
class ChatPanel {
    static current;
    panel;
    disposables = [];
    client;
    sessionId;
    activeRunId;
    lastSeq = 0;
    waitingApproval = false;
    cancelledByUser = false;
    abortController;
    constructor(panel, extensionUri) {
        this.panel = panel;
        this.client = (0, client_1.clientFromConfig)();
        this.panel.webview.html = this.renderHtml(extensionUri);
        this.panel.webview.onDidReceiveMessage((msg) => void this.onMessage(msg), undefined, this.disposables);
        this.panel.onDidDispose(() => this.dispose(), undefined, this.disposables);
    }
    static show(extensionUri) {
        const column = vscode.ViewColumn.Beside;
        if (ChatPanel.current) {
            ChatPanel.current.panel.reveal(column);
            return;
        }
        const panel = vscode.window.createWebviewPanel('entelechy.chat', 'Entelechy Agent', column, {
            enableScripts: true,
            retainContextWhenHidden: true,
            localResourceRoots: [vscode.Uri.joinPath(extensionUri, 'media')],
        });
        ChatPanel.current = new ChatPanel(panel, extensionUri);
    }
    /** 外部命令（如"选中代码派任务"）直接把任务投递给面板执行。 */
    sendTask(text) {
        void this.runTask(text);
    }
    async refreshClient(force = false) {
        try {
            this.client = await (0, client_1.resolveClientFromConfig)(force);
        }
        catch {
            // 保留上一次可用 client（通常是显式配置或默认 18755）
        }
        return this.client;
    }
    async onMessage(msg) {
        switch (msg.type) {
            case 'send': {
                const text = String(msg.text ?? '').trim();
                if (!text) {
                    return;
                }
                await this.runTask(text);
                return;
            }
            case 'abort': {
                // 仅断开输出；任务仍在后端继续运行（与桌面 stop() 对齐）。
                this.cancelledByUser = false;
                if (this.abortController) {
                    this.abortController.abort();
                }
                return;
            }
            case 'cancel': {
                // 显式取消后端 Run。
                this.cancelledByUser = true;
                const runId = String(msg.runId ?? this.activeRunId ?? '');
                if (!runId) {
                    this.post({ type: 'error', text: '当前没有可取消的 Run。' });
                    return;
                }
                try {
                    await this.refreshClient();
                    const run = await this.client.cancelRun(runId);
                    this.post({ type: 'runStatus', status: run.status || 'cancelled', detail: '任务已取消' });
                    this.waitingApproval = false;
                    if (this.abortController) {
                        this.abortController.abort();
                    }
                }
                catch (err) {
                    this.post({ type: 'error', text: `取消失败：${err instanceof Error ? err.message : String(err)}` });
                }
                return;
            }
            case 'approvalDecision': {
                await this.handleApprovalDecision(msg);
                return;
            }
            case 'previewDiff': {
                const approval = (msg.approval ?? {});
                await this.previewApprovalDiff(approval);
                return;
            }
            case 'retryConnection': {
                await this.checkHealth(true);
                return;
            }
        }
    }
    async handleApprovalDecision(msg) {
        const approval = (msg.approval ?? {});
        const requestId = String(msg.requestId ?? approval.request_id ?? '');
        const decision = String(msg.decision ?? 'denied');
        if (!requestId) {
            return;
        }
        try {
            await this.refreshClient();
            const res = await this.client.decideApproval(requestId, decision);
            const mapped = DECISION_LABEL[res.decision] || { state: 'needs_review', label: res.decision || '已处理' };
            this.post({
                type: 'approvalResult',
                requestId,
                decision: res.decision,
                state: mapped.state,
                label: mapped.label,
            });
            if (res.decision === 'allowed_once' || res.decision === 'denied') {
                const runId = String(approval.run_id ?? res.run_id ?? this.activeRunId ?? '');
                const afterSeq = Math.max(0, Number(approval.seq ?? 0) || 0);
                if (runId) {
                    await this.followRun(runId, afterSeq);
                }
            }
        }
        catch (err) {
            this.post({
                type: 'approvalResult',
                requestId,
                decision: 'error',
                state: 'needs_review',
                label: `提交失败：${err instanceof Error ? err.message : String(err)}`,
            });
        }
    }
    async followRun(runId, afterSeq) {
        this.activeRunId = runId;
        this.lastSeq = Math.max(this.lastSeq, afterSeq);
        this.waitingApproval = false;
        this.cancelledByUser = false;
        this.post({ type: 'run', runId });
        this.post({ type: 'running' });
        this.abortController = new AbortController();
        const signal = this.abortController.signal;
        signal.addEventListener('abort', () => {
            this.post({ type: 'aborted', reason: this.cancelledByUser ? 'cancelled' : 'disconnected' });
        });
        try {
            await this.refreshClient();
            const result = await this.client.streamRunEvents(runId, afterSeq, (ev) => this.onStreamEvent(ev), signal);
            if (result.sessionId) {
                this.sessionId = result.sessionId;
            }
            this.lastSeq = Math.max(this.lastSeq, result.lastSeq);
            if (this.waitingApproval) {
                this.post({ type: 'runStatus', status: 'waiting_approval' });
            }
            this.post({ type: 'idle' });
        }
        catch (err) {
            if (signal.aborted) {
                this.post({ type: 'idle' });
                return;
            }
            const message = err instanceof Error ? err.message : String(err);
            this.post({ type: 'error', text: `继续订阅任务失败：${message}` });
            this.post({ type: 'idle' });
        }
        finally {
            this.abortController = undefined;
        }
    }
    async checkHealth(showToast = false) {
        await this.refreshClient(showToast);
        try {
            const h = await this.client.health();
            const v = await this.client.version().catch(() => undefined);
            this.post({
                type: 'status',
                connected: true,
                status: h.status,
                needsSetup: h.needs_setup,
                serverUrl: this.client.url,
                version: v ? `${v.app} v${v.version}` : undefined,
            });
            // 重启后待审批恢复：列出 /approvals/pending。
            try {
                const pending = await this.client.pendingApprovals(this.sessionId);
                this.post({
                    type: 'approvals',
                    approvals: (pending.approvals || []).map((item) => approvalFromPending(item)),
                });
            }
            catch {
                // 待审批查询失败不影响在线状态
            }
            if (showToast) {
                void vscode.window.showInformationMessage(`Entelechy 服务器在线（${this.client.url} · ${h.status}）${v ? `，后端 v${v.version}` : ''}`);
            }
        }
        catch (err) {
            this.post({
                type: 'status',
                connected: false,
                serverUrl: this.client.url,
                error: err instanceof Error ? err.message : String(err),
            });
            if (showToast) {
                void vscode.window.showWarningMessage(`无法连接 Entelechy 服务器（已探测 18755/8000，当前 ${this.client.url}）。请先运行 \`entelechy serve\` 或检查配置。`);
            }
        }
    }
    async runTask(text) {
        await this.refreshClient();
        const cfg = vscode.workspace.getConfiguration('entelechy');
        const project = cfg.get('project', 'vscode');
        const attachFolder = cfg.get('attachWorkspaceFolder', true);
        const folder = attachFolder ? (0, client_1.workspaceFolder)() : '';
        this.waitingApproval = false;
        this.cancelledByUser = false;
        this.lastSeq = 0;
        this.post({ type: 'user', text });
        this.post({ type: 'running' });
        this.abortController = new AbortController();
        const signal = this.abortController.signal;
        signal.addEventListener('abort', () => {
            this.post({ type: 'aborted', reason: this.cancelledByUser ? 'cancelled' : 'disconnected' });
        });
        try {
            const result = await this.client.runTaskStream({ task: text, sessionId: this.sessionId, project, folder }, (ev) => this.onStreamEvent(ev), signal);
            if (result.sessionId) {
                this.sessionId = result.sessionId;
            }
            if (result.runId) {
                this.activeRunId = result.runId;
                this.post({ type: 'run', runId: result.runId });
            }
            this.lastSeq = Math.max(this.lastSeq, result.lastSeq);
            this.post({ type: 'idle' });
        }
        catch (err) {
            if (signal.aborted) {
                this.post({ type: 'idle' });
                return;
            }
            const msg = err instanceof Error ? err.message : String(err);
            this.post({ type: 'error', text: `任务失败：${msg}` });
            this.post({ type: 'idle' });
        }
        finally {
            this.abortController = undefined;
        }
    }
    onStreamEvent(ev) {
        const evAny = ev;
        if (typeof evAny.run_id === 'string' && evAny.run_id) {
            this.activeRunId = evAny.run_id;
            this.post({ type: 'run', runId: evAny.run_id });
        }
        if (typeof evAny.seq === 'number' && evAny.seq > this.lastSeq) {
            this.lastSeq = evAny.seq;
        }
        switch (ev.type) {
            case 'answer':
                this.post({ type: 'assistant', text: evAny.content ?? '' });
                break;
            case 'error':
                this.post({ type: 'error', text: evAny.content ?? '' });
                break;
            case 'raw':
                this.post({ type: 'assistant', text: evAny.content ?? '' });
                break;
            case 'tool_call':
                this.post({ type: 'tool', text: JSON.stringify(ev) });
                break;
            case 'phase': {
                if (evAny.requires_confirmation && evAny.request_id) {
                    this.waitingApproval = true;
                    this.post({
                        type: 'approval',
                        approval: {
                            request_id: evAny.request_id,
                            run_id: evAny.run_id ?? this.activeRunId,
                            seq: evAny.seq ?? this.lastSeq,
                            tool: evAny.tool,
                            arguments: evAny.arguments || {},
                            detail: evAny.detail,
                            session_id: this.sessionId,
                        },
                    });
                    return;
                }
                if (typeof evAny.phase === 'string' && evAny.phase) {
                    this.post({ type: 'runStatus', status: evAny.phase, detail: evAny.detail });
                }
                break;
            }
            case 'done': {
                const status = typeof evAny.status === 'string' ? evAny.status : 'succeeded';
                this.post({ type: 'runStatus', status });
                if (status === 'succeeded' || status === 'cancelled' || status === 'failed' || status === 'budget_exceeded') {
                    this.waitingApproval = false;
                }
                break;
            }
            default:
                if (typeof ev === 'object' && ev !== null && 'type' in ev) {
                    this.post({ type: 'meta', text: JSON.stringify(ev) });
                }
                break;
        }
    }
    async previewApprovalDiff(approval) {
        const tool = String(approval.tool ?? approval.tool_name ?? '');
        const args = (approval.arguments ?? {});
        const targetPath = String(args.path ?? args.file_path ?? args.filename ?? '');
        const proposedRaw = args.content ?? args.text ?? args.new_text;
        if (!targetPath || proposedRaw === undefined || tool === 'shell_execute') {
            void vscode.window.showInformationMessage('该审批不包含文件内容，无法显示内联 Diff。');
            return;
        }
        const proposed = String(proposedRaw);
        const workspace = (0, client_1.workspaceFolder)();
        const fullPath = path.isAbsolute(targetPath)
            ? targetPath
            : path.join(workspace || process.cwd(), targetPath);
        let original = '';
        try {
            original = await fs.promises.readFile(fullPath, 'utf8');
        }
        catch {
            original = '';
        }
        const languageId = languageForPath(fullPath);
        await showInlineDiff(original, proposed, languageId, `Entelechy Diff: ${path.basename(fullPath)}`);
    }
    post(msg) {
        void this.panel.webview.postMessage(msg);
    }
    renderHtml(extensionUri) {
        const scriptUri = this.panel.webview.asWebviewUri(vscode.Uri.joinPath(extensionUri, 'media', 'main.js'));
        const styleUri = this.panel.webview.asWebviewUri(vscode.Uri.joinPath(extensionUri, 'media', 'style.css'));
        const iconUri = this.panel.webview.asWebviewUri(vscode.Uri.joinPath(extensionUri, 'media', 'icon.svg'));
        const nonce = getNonce();
        return `<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta http-equiv="Content-Security-Policy"
  content="default-src 'none'; style-src ${this.panel.webview.cspSource}; img-src ${this.panel.webview.cspSource} data:; script-src 'nonce-${nonce}';">
<link rel="stylesheet" href="${styleUri}">
</head>
<body>
  <header id="topbar">
    <img id="logo" src="${iconUri}" alt="Entelechy">
    <span id="title">Entelechy Agent</span>
    <span id="conn" class="dot unknown" title="服务器状态"></span>
    <button id="retry" title="重新检测连接">重连</button>
  </header>
  <main id="messages" aria-live="polite"></main>
  <footer id="composer">
    <textarea id="input" rows="3" placeholder="给 Entelechy 派任务：修复这个 bug、重构模块、写测试……（Enter 发送，Shift+Enter 换行）"></textarea>
    <div id="actions">
      <button id="send">发送</button>
      <button id="cancel" class="hidden" title="取消后端 Run（显式取消）">取消任务</button>
      <button id="abort" class="hidden" title="仅断开输出，任务仍在后台运行">断开输出</button>
    </div>
  </footer>
<script nonce="${nonce}" src="${scriptUri}"></script>
</body>
</html>`;
    }
    dispose() {
        if (this.abortController) {
            // 面板关闭只断流，不取消后端 Run。
            this.cancelledByUser = false;
            this.abortController.abort();
        }
        ChatPanel.current = undefined;
        for (const d of this.disposables) {
            d.dispose();
        }
    }
}
exports.ChatPanel = ChatPanel;
function getNonce() {
    let text = '';
    const chars = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789';
    for (let i = 0; i < 32; i++) {
        text += chars.charAt(Math.floor(Math.random() * chars.length));
    }
    return text;
}
//# sourceMappingURL=panel.js.map