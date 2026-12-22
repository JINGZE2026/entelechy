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
exports.buildSelectionTaskText = buildSelectionTaskText;
exports.activate = activate;
exports.deactivate = deactivate;
// Entelechy VS Code 扩展 —— 入口（W13c 最小对齐）。
const path = __importStar(require("path"));
const vscode = __importStar(require("vscode"));
const client_1 = require("./client");
const panel_1 = require("./panel");
/** 组装选区上下文：语言、相对路径、行号、选中代码与周边上下文（±12 行）。 */
function buildSelectionTaskText(document, selection, task, folder) {
    const selected = document.getText(selection).trim();
    const snippet = selected.length > 4000 ? selected.slice(0, 4000) + '\n…（已截断）' : selected;
    const startLine = selection.start.line;
    const endLine = selection.end.line;
    const pad = 12;
    const contextStart = Math.max(0, startLine - pad);
    const contextEnd = Math.min(document.lineCount - 1, endLine + pad);
    const contextRange = new vscode.Range(new vscode.Position(contextStart, 0), new vscode.Position(contextEnd, document.lineAt(contextEnd).text.length));
    const surroundingRaw = document.getText(contextRange);
    const surrounding = surroundingRaw.length > 3000
        ? surroundingRaw.slice(0, 3000) + '\n…（上下文已截断）'
        : surroundingRaw;
    const filePath = document.uri.fsPath;
    const relativePath = folder && filePath.startsWith(folder)
        ? path.relative(folder, filePath)
        : filePath;
    return [
        `${task}。`,
        `文件：${filePath}`,
        `相对路径：${relativePath}`,
        `语言：${document.languageId}`,
        `选区：L${startLine + 1}-L${endLine + 1}`,
        folder ? `项目根：${folder}` : '',
        '选中代码：\n```',
        snippet,
        '```',
        `上下文（±${pad} 行，仅供理解；不要修改选区外代码，除非任务明确要求）：\n\`\`\``,
        surrounding,
        '```',
        '执行约定：如需修改文件或执行有副作用的操作，工具审批会等待用户显式确认（不自动确认）；'
            + '任务涉及多文件改动时先给出简短计划并等待确认。',
    ]
        .filter((l) => l !== '')
        .join('\n');
}
function activate(context) {
    // 打开聊天面板
    context.subscriptions.push(vscode.commands.registerCommand('entelechy.chat', () => {
        panel_1.ChatPanel.show(context.extensionUri);
    }));
    // 用选中代码派任务（对标 Codex 的选中代码 → 修复/解释）
    context.subscriptions.push(vscode.commands.registerCommand('entelechy.runTask', async () => {
        const editor = vscode.window.activeTextEditor;
        if (!editor) {
            void vscode.window.showWarningMessage('没有活动的编辑器。');
            return;
        }
        const selection = editor.selection;
        const selected = editor.document.getText(selection).trim();
        if (!selected) {
            void vscode.window.showWarningMessage('请先选中一段代码。');
            return;
        }
        const folder = (0, client_1.workspaceFolder)();
        const intent = await vscode.window.showQuickPick([
            { label: '修复这段代码', detail: '让 agent 诊断并修复选中代码中的问题' },
            { label: '解释这段代码', detail: '让 agent 解释选中代码做了什么' },
            { label: '写测试', detail: '为选中代码生成单元测试' },
            { label: '自定义任务', detail: '输入你自己的任务描述' },
        ], { placeHolder: '用选中代码做什么？' });
        if (!intent) {
            return;
        }
        let task;
        if (intent.label === '自定义任务') {
            task =
                (await vscode.window.showInputBox({
                    prompt: '任务描述（会附加选中代码与文件路径）',
                    placeHolder: '例如：检查这段代码的边界条件并修复',
                })) ?? '';
            if (!task) {
                return;
            }
        }
        else {
            task = intent.label;
        }
        const taskText = buildSelectionTaskText(editor.document, selection, task, folder);
        panel_1.ChatPanel.show(context.extensionUri);
        await panel_1.ChatPanel.current?.sendTask(taskText);
    }));
    // 检查服务器状态（显式配置优先；留空自动探测 18755/8000）
    context.subscriptions.push(vscode.commands.registerCommand('entelechy.status', async () => {
        const client = await (0, client_1.resolveClientFromConfig)(true);
        try {
            const h = await client.health();
            const v = await client.version();
            void vscode.window.showInformationMessage(`Entelechy 在线：${h.status}${h.needs_setup ? '（需要配置 LLM Key）' : ''} · 后端 v${v.version} · ${client.url}`);
        }
        catch (err) {
            void vscode.window.showErrorMessage(`无法连接 Entelechy（已探测 18755/8000，当前 ${client.url}）：${err instanceof Error ? err.message : String(err)}`);
        }
    }));
    // 连接状态栏项
    const statusItem = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 10);
    statusItem.command = 'entelechy.status';
    statusItem.text = '$(hubot) Entelechy';
    statusItem.tooltip = 'Entelechy 服务器状态（点击检测）';
    statusItem.show();
    context.subscriptions.push(statusItem);
    void updateStatusBar(statusItem);
    // 定期刷新状态栏（服务器可能随时启停）
    const timer = setInterval(() => void updateStatusBar(statusItem), 30000);
    context.subscriptions.push({ dispose: () => clearInterval(timer) });
}
async function updateStatusBar(item) {
    const client = await (0, client_1.resolveClientFromConfig)();
    try {
        const h = await client.health();
        item.text = h.connected ? '$(hubot) Entelechy: 在线' : '$(hubot) Entelechy: 连接中';
        item.tooltip = `Entelechy 服务器状态 · ${client.url}（点击检测）`;
        item.color = new vscode.ThemeColor(h.needs_setup ? 'statusBarItem.warningForeground' : '');
    }
    catch {
        item.text = '$(hubot) Entelechy: 离线';
        item.tooltip = `无法连接 Entelechy · 已探测 18755/8000（当前 ${client.url}）`;
        item.color = new vscode.ThemeColor('statusBarItem.errorForeground');
    }
}
function deactivate() {
    // noop
}
//# sourceMappingURL=extension.js.map