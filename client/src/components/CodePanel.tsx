import { useCallback, useEffect, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import {
  baselineCodeSession,
  cleanupCodeSession,
  commitCodeSession,
  createCodeSession,
  listCodeSessions,
  openPrCodeSession,
  runCodeSession,
  resetCodeSession,
  verifyCodeSession,
  type CodeSession,
} from "../api";
import { DetailPane, fmtAgo, STATUS_CLASS } from "./code/CodeDetailPane";
import PanelShell from "./PanelShell";


export default function CodePanel({
  onClose,
  defaultFolder = "",
}: {
  onClose: () => void;
  defaultFolder?: string;
}) {
  const [sessions, setSessions] = useState<CodeSession[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [repo, setRepo] = useState(defaultFolder);
  const [task, setTask] = useState("");
  const [base, setBase] = useState("main");
  const [testCmd, setTestCmd] = useState("");
  const [maxFixAttempts, setMaxFixAttempts] = useState(2);
  const [creating, setCreating] = useState(false);
  const [formOpen, setFormOpen] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [toast, setToast] = useState<{ k: "ok" | "err"; m: string } | null>(null);
  const toastT = useRef<number | null>(null);

  const notify = useCallback((k: "ok" | "err", m: string) => {
    setToast({ k, m });
    if (toastT.current) window.clearTimeout(toastT.current);
    toastT.current = window.setTimeout(() => setToast(null), 3200);
  }, []);

  const refresh = useCallback(async () => {
    try {
      const r = await listCodeSessions();
      setSessions(r.sessions);
      setSelected((cur) => (cur && r.sessions.some((s) => s.id === cur) ? cur : r.sessions[0]?.id || null));
    } catch (e) {
      notify("err", "加载会话失败：" + (e as Error).message);
    }
  }, [notify]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  // Keep the CodeAgent repo path aligned with the active project folder.
  useEffect(() => {
    if (defaultFolder) {
      setRepo((cur) => (cur && cur.trim() ? cur : defaultFolder));
    }
  }, [defaultFolder]);

  const onCreate = async () => {
    if (!repo.trim() || !task.trim()) {
      notify("err", "请填写仓库路径与任务描述");
      return;
    }
    setCreating(true);
    try {
      const s = await createCodeSession(repo.trim(), task.trim(), base.trim() || "main", testCmd);
      setTask("");
      setTestCmd("");
      setRepo("");
      setFormOpen(false);
      setSelected(s.id);
      notify("ok", "已创建隔离工作树，可点「运行」让 Agent 实现");
      await refresh();
    } catch (e) {
      notify("err", "创建失败：" + (e as Error).message);
    } finally {
      setCreating(false);
    }
  };

  const withBusy = async (id: string, fn: () => Promise<string>) => {
    setBusy(id);
    try {
      notify("ok", await fn());
    } catch (e) {
      notify("err", (e as Error).message);
    } finally {
      setBusy(null);
      await refresh();
    }
  };

  const runOne = (id: string) =>
    withBusy(id, async () => {
      await runCodeSession(id, maxFixAttempts);
      return "实现完成，已自动运行测试";
    });

  const verifyOne = (id: string) =>
    withBusy(id, async () => {
      const r = await verifyCodeSession(id);
      if (!r.ran) return r.message || "无测试可跑";
      if (r.success) return "测试通过 ✅";
      const analysis = r.failure_analysis;
      if (analysis?.new_failures?.length) {
        return "测试未通过 ❌（新增失败：" + analysis.new_failures.slice(0, 3).join(", ") + "）";
      }
      if (analysis?.existing_failures?.length) {
        return "测试未通过 ❌（仅原有失败：" + analysis.existing_failures.slice(0, 3).join(", ") + "）";
      }
      return "测试未通过 ❌";
    });

  const baselineOne = (id: string) =>
    withBusy(id, async () => {
      const r = await baselineCodeSession(id);
      if (!r.ran) return r.message || "基线测试未运行";
      return r.success
        ? "基线测试通过 ✅"
        : `基线存在失败（${r.failed_tests?.length || 0} 项），已与修改后结果分开记录`;
    });

  const commitOne = (id: string) =>
    withBusy(id, async () => {
      const r = await commitCodeSession(id);
      return r.success ? `已本地提交 ${String(r.commit || "").slice(0, 10)}（未 push / 未开 PR）` : r.message;
    });

  const prOne = (id: string) =>
    withBusy(id, async () => {
      const r = await openPrCodeSession(id);
      if (r.success && r.url) {
        window.open(r.url, "_blank");
        return "PR 已创建：" + r.url;
      }
      if (r.commands) return r.message || "未自动开 PR";
      return r.message || "开 PR 失败";
    });

  const cleanupOne = (id: string) =>
    withBusy(id, async () => {
      await cleanupCodeSession(id);
      return "已清理工作树与分支";
    });

  const resetOne = (id: string) =>
    withBusy(id, async () => {
      if (!window.confirm("撤销该代码会话中的全部修改？此操作不可恢复。")) return "已取消";
      const r = await resetCodeSession(id);
      return r.message;
    });

  const active = sessions.find((s) => s.id === selected) || null;

  return (
    <PanelShell
      className="code-panel"
      leading={(
        <button type="button" className="iconbtn" onClick={onClose} title="关闭">
          <Icon name="x" />
        </button>
      )}
      icon="code"
      title="代码工作台"
      subtitle="隔离工作树 · 测试门禁 · 自动 PR"
      actions={(
        <button type="button" className="btn primary" onClick={() => setFormOpen((o) => !o)}>
          <Icon name={formOpen ? "chevronDown" : "plus"} size={15} />
          新建会话
        </button>
      )}
    >
      {formOpen && (
        <div className="code-create">
          {defaultFolder && (
            <div style={{ fontSize: 12, color: "var(--text-3)", marginBottom: 8 }}>
              当前项目目录：<code>{defaultFolder}</code>
              {repo !== defaultFolder && (
                <button type="button"
                  className="btn"
                  style={{ marginLeft: 8, height: 24, padding: "0 8px" }}
                  onClick={() => setRepo(defaultFolder)}
                >
                  使用当前项目目录
                </button>
              )}
            </div>
          )}
          <div className="code-create-grid">
            <input
              placeholder="仓库路径，如 /Users/me/project"
              value={repo}
              onChange={(e) => setRepo(e.target.value)}
              autoFocus
            />
            <input
              placeholder="任务描述，如：给 User 增加 email 字段校验"
              value={task}
              onChange={(e) => setTask(e.target.value)}
            />
          </div>
          <div className="code-create-row">
            <input
              className="code-base"
              placeholder="base 分支"
              value={base}
              onChange={(e) => setBase(e.target.value)}
            />
            <input
              placeholder="预声明测试命令（可选，如 python -m pytest -q）"
              value={testCmd}
              onChange={(e) => setTestCmd(e.target.value)}
              style={{ minWidth: 260 }}
              title="受限执行：仅允许测试运行器，拒绝 shell 元字符；留空则自动检测"
            />
            <button type="button" className="btn" disabled={creating} onClick={onCreate}>
              {creating ? <Icon name="spinner" className="spin" /> : <Icon name="plus" />}
              {creating ? "创建中…" : "创建会话"}
            </button>
            <label className="code-fix-setting">
              <span>自动修复</span>
              <select value={maxFixAttempts} onChange={(e) => setMaxFixAttempts(Number(e.target.value))}>
                <option value={0}>关闭</option>
                <option value={1}>1 轮</option>
                <option value={2}>2 轮</option>
                <option value={3}>3 轮</option>
                <option value={5}>5 轮</option>
              </select>
            </label>
          </div>
        </div>
      )}

      <div className="wb-body">
        <div className="wb-list">
          {sessions.length === 0 ? (
            <div className="code-empty">
              <span className="code-empty-ic"><Icon name="code" size={26} /></span>
              <strong>还没有代码会话</strong>
              <p>
                填写仓库与任务，Entelechy 会在<em>隔离工作树</em>上自动实现代码、运行测试门禁，并可一键提 PR。
              </p>
              <button type="button" className="btn primary" onClick={() => setFormOpen(true)}>
                <Icon name="plus" size={15} /> 开始第一个任务
              </button>
            </div>
          ) : (
            sessions.map((s) => {
              const isSel = s.id === selected;
              const isBusy = busy === s.id;
              return (
                <div
                  className={`wb-item${isSel ? " sel" : ""}`}
                  key={s.id}
                  onClick={() => setSelected(s.id)}
                >
                  <span className={`code-dot ${STATUS_CLASS[s.status]}${isBusy ? " pulse" : ""}`} />
                  <div className="wb-item-body">
                    <div className="wb-item-top">
                      <span className="wb-item-branch">{s.branch}</span>
                      <span className="wb-item-ago">{fmtAgo(s.updated_at)}</span>
                    </div>
                    <div className="wb-item-task">{s.task}</div>
                    {s.pr_url && <span className="wb-item-pr"><Icon name="layers" size={10} /> PR #{s.pr_number}</span>}
                  </div>
                </div>
              );
            })
          )}
        </div>

        <div className="wb-main">
          {active ? (
            <DetailPane
              s={active}
              busy={busy === active.id}
              onRun={() => runOne(active.id)}
              onVerify={() => verifyOne(active.id)}
              onBaseline={() => baselineOne(active.id)}
              onCommit={() => commitOne(active.id)}
              onPr={() => prOne(active.id)}
              onReset={() => resetOne(active.id)}
              onCleanup={() => cleanupOne(active.id)}
            />
          ) : (
            <div className="wb-main-empty">
              <Icon name="code" size={30} />
              <span>选择左侧会话查看详情</span>
            </div>
          )}
        </div>
      </div>

      {toast && <div className={`toast ${toast.k}`}>{toast.m}</div>}
    </PanelShell>
  );
}
