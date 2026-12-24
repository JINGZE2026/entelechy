"""W88 / P2 细节一致性：运行中排队、快捷键/命令面板、离线错误态、窄屏与暗色打磨。"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_running_task_accepts_queued_followups_and_auto_sends():
    app = _read(SRC / "App.tsx")
    assert "const [queuedTasks, setQueuedTasks] = useState<string[]>([]);" in app
    # 运行中继续输入进入队列，而不是被丢弃
    assert 'setQueuedTasks((prev) => [...prev, trimmed]);' in app
    assert 'toast(tf("chat.queuedToast", { count: queuedTasks.length + 1 }), "info");' in app
    assert "const cancelQueuedTask = useCallback((index: number) => {" in app
    # 任务结束后自动发送下一条
    assert "if (busy || !backendReady || queuedTasks.length === 0) return;" in app
    assert "const [next, ...rest] = queuedTasks;" in app
    assert "void send(next);" in app
    # 传给输入区
    assert "queuedTasks={queuedTasks}" in app
    assert "onCancelQueued={cancelQueuedTask}" in app

    chat = _read(SRC / "components" / "ChatPanel.tsx")
    assert "queuedTasks?: string[];" in chat
    assert "onCancelQueued?: (index: number) => void;" in chat
    # 输入框在运行中不再禁用；提交时走排队逻辑
    ta_start = chat.index("<textarea")
    ta_end = chat.index("/>", ta_start)
    ta_block = chat[ta_start:ta_end]
    assert "disabled={busy" not in ta_block
    assert "if (busy) {" in chat
    assert "onSend(text.trim());" in chat
    assert 'className="composer__send composer__queue"' in chat
    assert 'className="composer__queued"' in chat
    assert 'tf("chat.queued", { count: queuedTasks.length })' in chat
    assert 'onClick={() => onCancelQueued?.(i)}' in chat
    assert 'placeholder={busy ? t("chat.queuePlaceholder") :' in chat


def test_shortcuts_and_palette_commands_cover_core_surfaces():
    app = _read(SRC / "App.tsx")
    # ⌘, 打开设置
    assert 'else if ((e.metaKey || e.ctrlKey) && e.key === ",") {' in app
    assert "setShowSettings(true);" in app
    # 命令面板补齐侧栏/工作台切换，并标注已有快捷键
    assert 'id: "sidebar", name: tr("app.cmd.sidebar.name")' in app
    assert 'key: "⌘B"' in app
    assert 'id: "inspector", name: tr("app.cmd.inspector.name")' in app
    assert 'key: "⌘⇧B"' in app
    assert 'key: "⌘,"' in app
    assert "[theme, mode, newSession, checkConn, refreshStatus, toast, toggleTheme, toggleSidebar, toggleInspector, railItems]" in app


def test_offline_error_banner_has_retry_and_focus_safe_markup():
    app = _read(SRC / "App.tsx")
    assert '{conn === "offline" && (' in app
    assert 'className="offline-banner" role="alert"' in app
    assert 'tr("app.offline.title")' in app
    assert 'tr("app.offline.retry")' in app
    assert 'onClick={() => { checkConn(); refreshStatus(); }}' in app


def test_detail_layer_loaded_last_and_covers_narrow_dark_edges():
    entry = _read(SRC / "styles.css")
    assert entry.index('@import "./styles/17-detail.css";') > entry.index('@import "./styles/16-realtime.css";')
    css = _read(SRC / "styles" / "17-detail.css")
    assert "P2 细节一致性" in css
    assert "!important" not in css
    assert "html[data-theme][data-theme] .composer__queued {" in css
    assert "html[data-theme][data-theme] .composer__send.composer__queue {" in css
    assert "html[data-theme][data-theme] .offline-banner {" in css
    assert "@media (max-width: 900px)" in css
    assert "@media (max-width: 720px)" in css
    assert 'html[data-theme="dark"] .approval-banner' in css
    assert 'html[data-theme="dark"] .session__pending' in css


def test_i18n_keys_exist_for_queue_offline_and_commands():
    strings = _read(SRC / "i18n" / "strings.ts")
    for line in (
        '"chat.queued": "已排队 {count} 条 · 当前任务结束后自动发送"',
        '"chat.queuedToast": "已加入队列（{count} 条），当前任务结束后自动发送"',
        '"chat.queuePlaceholder": "继续输入将加入队列，当前任务结束后自动发送…"',
        '"chat.queueTitle": "排队发送 (Enter)"',
        '"chat.queueCancel": "取消这条排队消息"',
        '"app.offline.title": "无法连接本地服务，部分功能暂不可用"',
        '"app.offline.retry": "重试连接"',
        '"app.cmd.sidebar.name": "切换侧栏"',
        '"app.cmd.inspector.name": "切换成果工作台"',
        '"chat.queued": "{count} queued · sent automatically after the current task"',
        '"chat.queueCancel": "Remove this queued message"',
        '"app.offline.title": "Cannot reach the local service; some features are unavailable"',
        '"app.offline.retry": "Retry"',
        '"app.cmd.sidebar.name": "Toggle sidebar"',
        '"app.cmd.inspector.name": "Toggle workbench"',
    ):
        assert line in strings, line
