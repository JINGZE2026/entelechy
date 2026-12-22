import { useState } from "react";
import { Icon } from "../lib/icons";

interface Props {
  name: string;
  args?: Record<string, unknown> | null;
  result?: string | null;
  status: "run" | "ok" | "err";
}

// Tool → friendly label + which field to surface as the headline
const STEP_META: Record<string, { label: string; icon: string }> = {
  code_session_create: { label: "创建隔离工作树", icon: "plus" },
  code_session_run: { label: "实现并运行测试", icon: "play" },
  code_session_verify: { label: "验证测试门禁", icon: "check" },
  code_session_pr: { label: "创建 Pull Request", icon: "layers" },
  code_session_cleanup: { label: "清理工作树", icon: "trash" },
  code_session_list: { label: "列出代码会话", icon: "list" },
};

function parseResult(result?: string | null): Record<string, any> | null {
  if (!result) return null;
  try {
    const j = JSON.parse(result);
    return j && typeof j === "object" ? (j as Record<string, any>) : null;
  } catch {
    return null;
  }
}

const STATUS_LABEL: Record<string, string> = {
  created: "已创建", running: "运行中", implemented: "已实现",
  needs_llm: "需人工", verified: "已验证", test_failed: "测试失败",
  pr_open: "PR 已开", failed: "失败", cleaned: "已清理",
};
const STATUS_CLASS: Record<string, string> = {
  created: "st-neutral", running: "st-run", implemented: "st-run",
  needs_llm: "st-warn", verified: "st-ok", test_failed: "st-err",
  pr_open: "st-ok", failed: "st-err", cleaned: "st-neutral",
};

export default function CodeToolCard({ name, args, result, status }: Props) {
  const [open, setOpen] = useState(false);
  const meta = STEP_META[name] || { label: name, icon: "code" };
  const data = parseResult(result);
  const branch = String(data?.branch || data?.session?.branch || "");
  const st = String(data?.status || data?.session?.status || "");
  // run → test_result; verify → ran/success at top level
  const test = (data?.test_result as
    | { ran?: boolean; success?: boolean; command?: string; output?: string }
    | null
    | undefined) || (data?.ran != null ? { ran: !!data.ran, success: !!data.success } : undefined);
  const prUrl = String(data?.url || data?.pr_url || data?.session?.pr_url || "");
  const worktree = String(data?.worktree || data?.worktree_path || data?.session?.worktree_path || "");
  const running = status === "run";

  return (
    <div className={`tool tool--code ${open ? "open" : ""}`}>
      <button type="button" className="tool__head" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <span className="tool__ic"><Icon name="code" size={14} /></span>
        <span className="tool__name">{meta.label}</span>
        {branch && <span className="code-tag">{branch}</span>}
        <span className={`tool__status ${status}`}>
          {running ? (
            <>
              <span className="spin" /> 执行中
            </>
          ) : (
            <>
              {st && <span className={`code-status-pill ${STATUS_CLASS[st]}`}>{STATUS_LABEL[st] || st}</span>}
              {test && test.ran && (
                <span className={`code-status-pill ${test.success ? "st-ok" : "st-err"}`}>
                  {test.success ? "测试通过" : "测试失败"}
                </span>
              )}
              {prUrl && <span className="code-status-pill st-ok">PR ✓</span>}
            </>
          )}
        </span>
        <span className="tool__caret"><Icon name="chevronRight" size={13} /></span>
      </button>

      {(open || running) && (
        <div className="tool__body">
          {worktree && (
            <div className="code-detail">
              <Icon name="folder" size={12} /> <code>{worktree}</code>
            </div>
          )}
          {prUrl && (
            <a className="code-detail code-detail--link" href={prUrl} target="_blank" rel="noreferrer">
              <Icon name="layers" size={12} /> 打开 PR <code>{prUrl}</code>
            </a>
          )}
          {test?.output && (
            <div className="kv-block kv-block--compact">
              <div className="kv-block__t">
                测试输出 {test.command ? <code style={{ color: "var(--text-3)" }}>· {test.command}</code> : null}
              </div>
              <pre>{String(test.output).slice(-900)}</pre>
            </div>
          )}
          {result && !prUrl && !worktree && !test?.output && (
            <div className="kv-block kv-block--compact">
              <div className="kv-block__t">结果</div>
              <pre>{result}</pre>
            </div>
          )}
          {args && !running && Object.keys(args).length > 0 && (
            <div className="kv-block kv-block--compact">
              <div className="kv-block__t">参数</div>
              <pre>{JSON.stringify(args, null, 2)}</pre>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
