import { useEffect, useMemo, useState } from "react";
import { Icon } from "../../lib/icons";
import {
  decideCodeDiffFile,
  getCodeDiff,
  type CodeDiff,
  type CodeSession,
} from "../../api";

type Status = CodeSession["status"];

export const STATUS_LABEL: Record<Status, string> = {
  created: "已创建",
  running: "运行中",
  implemented: "已实现",
  needs_llm: "需人工",
  verified: "已验证",
  test_failed: "测试失败",
  pr_open: "PR 已开",
  failed: "失败",
  cleaned: "已清理",
};

export const STATUS_CLASS: Record<Status, string> = {
  created: "neutral",
  running: "run",
  implemented: "run",
  needs_llm: "warn",
  verified: "ok",
  test_failed: "err",
  pr_open: "ok",
  failed: "err",
  cleaned: "neutral",
};

export const TERMINATION_LABEL: Record<string, string> = {
  verified: "测试通过并验证",
  succeeded: "Runner 完成",
  needs_llm: "未配置可用模型",
  no_changes: "工作树没有任何新修改",
  test_failed: "多轮修复后测试仍未通过",
  timeout: "实现超时",
  runner_failed: "实现 Runner 失败",
  baseline_failures_remaining: "原有失败测试仍未全部通过（无新增失败）",
};

export function fmtAgo(ts?: number): string {
  if (!ts) return "";
  const s = Math.max(0, Math.floor(Date.now() / 1000 - ts));
  if (s < 60) return "刚刚";
  if (s < 3600) return `${Math.floor(s / 60)} 分钟前`;
  if (s < 86400) return `${Math.floor(s / 3600)} 小时前`;
  return `${Math.floor(s / 86400)} 天前`;
}

/** Simple syntax-lite coloring for a unified diff line. */
function DiffLine({ line }: { line: string }) {
  let cls = "diff-line";
  let content = line;
  if (line.startsWith("+") && !line.startsWith("+++")) {
    cls += " add";
    content = line.slice(1);
  } else if (line.startsWith("-") && !line.startsWith("---")) {
    cls += " del";
    content = line.slice(1);
  } else if (line.startsWith("@")) {
    cls = "diff-line hun";
    content = line;
  } else if (line.startsWith("diff --git") || line.startsWith("+++") || line.startsWith("---")) {
    cls = "diff-line file";
    content = line;
  }
  return (
    <div className={cls}>
      <span className="diff-line-num" />
      <span className="diff-line-body">{content || " "}</span>
    </div>
  );
}

type ParsedDiffFile = { name: string; lines: string[] };

function parseDiffFiles(raw?: string): ParsedDiffFile[] {
  if (!raw) return [];
  const files: ParsedDiffFile[] = [];
  let current: ParsedDiffFile | null = null;
  for (const line of raw.split("\n")) {
    if (line.startsWith("diff --git ")) {
      const match = line.match(/^diff --git a\/(.+?) b\/(.+)$/);
      current = { name: match?.[2] || match?.[1] || "未命名文件", lines: [line] };
      files.push(current);
    } else if (current) {
      current.lines.push(line);
    }
  }
  return files;
}

export function DetailPane({
  s,
  busy,
  onRun,
  onVerify,
  onBaseline,
  onCommit,
  onPr,
  onReset,
  onCleanup,
}: {
  s: CodeSession;
  busy: boolean;
  onRun: () => void;
  onVerify: () => void;
  onBaseline: () => void;
  onCommit: () => void;
  onPr: () => void;
  onReset: () => void;
  onCleanup: () => void;
}) {
  const [diff, setDiff] = useState<CodeDiff | null>(null);
  const [loading, setLoading] = useState(false);
  const [expandedFiles, setExpandedFiles] = useState<Set<string>>(new Set());
  const [showFullDiff, setShowFullDiff] = useState(false);
  const [decidingFile, setDecidingFile] = useState<string | null>(null);
  const [deliveryConfirmed, setDeliveryConfirmed] = useState<Record<string, boolean>>({});

  useEffect(() => {
    setDiff(null);
    if (s.status === "cleaned") return;
    let alive = true;
    setLoading(true);
    getCodeDiff(s.id)
      .then((d) => {
        if (!alive) return;
        setDiff(d);
        const parsed = parseDiffFiles(d.raw);
        setExpandedFiles(parsed.length ? new Set([parsed[0].name]) : new Set());
        setShowFullDiff(false);
      })
      .catch(() => alive && setDiff({ ok: false, error: "读取 diff 失败" }))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [s.id, s.status]);

  const stCls = STATUS_CLASS[s.status];
  const totalAdd = useMemo(
    () => (diff?.files || []).reduce((a, f) => a + (f.added || 0), 0),
    [diff]
  );
  const totalDel = useMemo(
    () => (diff?.files || []).reduce((a, f) => a + (f.removed || 0), 0),
    [diff]
  );
  const parsedFiles = useMemo(() => parseDiffFiles(diff?.raw), [diff?.raw]);
  const fileChunks = useMemo(() => {
    const byName = new Map(parsedFiles.map((file) => [file.name, file]));
    return (diff?.files || []).map((file) => ({ ...file, chunk: byName.get(file.name) }));
  }, [diff?.files, parsedFiles]);

  const toggleFile = (name: string) => {
    setExpandedFiles((current) => {
      const next = new Set(current);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  };

  const decideFile = async (name: string, decision: "accept" | "reject" | "undo") => {
    setDecidingFile(name);
    try {
      await decideCodeDiffFile(s.id, name, decision);
      const next = await getCodeDiff(s.id);
      setDiff(next);
    } catch (e) {
      // Keep the panel usable; the parent toast handles lifecycle actions.
      console.warn("diff decision failed", e);
    } finally { setDecidingFile(null); }
  };

  return (
    <div className="wb-detail">
      <div className="wb-detail-head">
        <span className="code-branch">{s.branch}</span>
        <span className={`code-status-pill st-${stCls}`}>
          {busy && <Icon name="spinner" size={11} className="spin" />}
          {STATUS_LABEL[s.status]}
        </span>
      </div>
      <div className="wb-task">{s.task}</div>
      <div className="wb-meta">{s.worktree_path}</div>
      <div className="wb-delivery">
        <div><strong>交付确认</strong><span>{deliveryConfirmed[s.id] ? "已确认交付" : "请在审阅并验证后确认"}</span></div>
        <div className="wb-delivery__actions">
          <button type="button" className="chip" onClick={() => { navigator.clipboard?.writeText(s.worktree_path); }}>复制路径</button>
          <button type="button" className={`chip ${deliveryConfirmed[s.id] ? "chip--primary" : ""}`} onClick={() => setDeliveryConfirmed((v) => ({ ...v, [s.id]: !v[s.id] }))}>{deliveryConfirmed[s.id] ? "取消确认" : "确认最终交付"}</button>
        </div>
      </div>

      <div className="wb-actions">
        <button type="button" className="chip" disabled={busy} onClick={onRun}>
          <Icon name="play" size={13} /> 运行
        </button>
        <button type="button" className="chip" disabled={busy} onClick={onBaseline} title="在干净基线工作树运行预声明/检测到的测试命令">
          <Icon name="check" size={13} /> 基线测试
        </button>
        <button type="button" className="chip" disabled={busy} onClick={onVerify}>
          <Icon name="check" size={13} /> 验证
        </button>
        <button type="button" className="chip" disabled={busy} onClick={onCommit} title="仅本地提交当前分支，不 push、不创建 PR">
          <Icon name="layers" size={13} /> 本地提交
        </button>
        <button type="button" className="chip" disabled={busy} onClick={onPr}>
          <Icon name="layers" size={13} /> 开 PR
        </button>
        <button type="button" className="chip danger" disabled={busy || s.status === "created"} onClick={onReset} title="撤销工作树中的全部修改">
          <Icon name="refresh" size={13} /> 撤销修改
        </button>
        <button type="button" className="chip danger" disabled={busy} onClick={onCleanup}>
          <Icon name="trash" size={13} /> 清理
        </button>
      </div>

      {s.repair_attempts ? (
        <div className="code-repair-status">
          <Icon name="refresh" size={12} className={busy ? "spin" : ""} />
          自动修复已尝试 {s.repair_attempts} 轮
          {s.repair_context && <span title={s.repair_context}> · 已保留最近失败上下文</span>}
        </div>
      ) : null}

      {s.pr_url && (
        <a className="wb-pr" href={s.pr_url} target="_blank" rel="noreferrer">
          <Icon name="layers" size={14} /> PR #{s.pr_number} 已创建 — 点击查看
        </a>
      )}

      <div className="wb-section">
        <div className="wb-section-title">
          变更文件
          {diff?.files?.length ? (
            <span className="wb-section-sub">
              <span style={{ color: "var(--green)" }}>+{totalAdd}</span>
              <span style={{ color: "var(--red)" }}>-{totalDel}</span>
            </span>
          ) : null}
          {loading && <Icon name="spinner" className="spin" style={{ marginLeft: "auto" }} />}
        </div>
        {diff?.ok === false && <div className="wb-diff-empty">⚠ {diff.error}</div>}
        {diff?.ok && !diff.files?.length && (
          <div className="wb-diff-empty">尚无代码变更（运行实现后显示）</div>
        )}
        {diff?.files?.length ? (
          <div className="wb-files">
            {fileChunks.map((f) => {
              const expanded = expandedFiles.has(f.name);
              return (
                <div className="wb-file-group" key={f.name}>
                  <button className="wb-file wb-file-toggle" type="button" aria-expanded={expanded} onClick={() => toggleFile(f.name)}>
                    <Icon name={expanded ? "chevronDown" : "chevronRight"} size={13} />
                    <Icon name="code" size={13} />
                    <span className="wb-file-name">{f.name}</span>
                    <span className="wb-file-add">+{f.added}</span>
                    <span className="wb-file-del">-{f.removed}</span>
                    <span className="wb-file-actions">
                      <button type="button" className="wb-file-action" disabled={decidingFile === f.name} onClick={(e) => { e.stopPropagation(); void decideFile(f.name, "accept"); }}>接受</button>
                      <button type="button" className="wb-file-action" disabled={decidingFile === f.name} onClick={(e) => { e.stopPropagation(); void decideFile(f.name, "reject"); }}>拒绝</button>
                      <button type="button" className="wb-file-action" disabled={decidingFile === f.name} onClick={(e) => { e.stopPropagation(); void decideFile(f.name, "undo"); }}>撤销</button>
                    </span>
                  </button>
                  {expanded && f.chunk && (
                    <div className="diff-view wb-file-diff">
                      {f.chunk.lines.map((line, i) => <DiffLine key={i} line={line} />)}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        ) : null}
      </div>

      <div className="wb-section">
        <div className="wb-section-title">
          完整 Diff
          {diff?.truncated && <span className="wb-section-sub">已截断</span>}
          {diff?.raw && (
            <button className="wb-diff-toggle" type="button" onClick={() => setShowFullDiff((value) => !value)}>
              <Icon name={showFullDiff ? "chevronUp" : "chevronDown"} size={12} />
              {showFullDiff ? "收起" : "展开"}
            </button>
          )}
        </div>
        {diff?.raw && showFullDiff ? (
          <div className="diff-view">
            {diff.raw.split("\n").map((ln, i) => (
              <DiffLine key={i} line={ln} />
            ))}
          </div>
        ) : (
          !loading && <div className="wb-diff-empty">无 diff 内容</div>
        )}
      </div>

      {s.baseline_test_result && (
        <div className="wb-section">
          <div className="wb-section-title">基线测试（修改前）</div>
          <div className={`code-test ${s.baseline_test_result.ran ? (s.baseline_test_result.success ? "pass" : "fail") : ""}`}>
            {s.baseline_test_result.ran
              ? s.baseline_test_result.success
                ? "基线通过 ✅"
                : `基线存在失败（${s.baseline_test_result.failed_tests?.length || 0} 项）`
              : s.baseline_test_result.message || "未运行基线测试"}
            {s.baseline_test_result.command && <code> · {s.baseline_test_result.command}</code>}
          </div>
          {s.baseline_test_result.failed_tests?.length ? (
            <div className="code-output" style={{ fontSize: 12 }}>
              原有失败：{s.baseline_test_result.failed_tests.join(", ")}
            </div>
          ) : null}
        </div>
      )}

      {s.test_result && (
        <div className="wb-section">
          <div className="wb-section-title">测试（修改后）</div>
          <div className={`code-test ${s.test_result.ran ? (s.test_result.success ? "pass" : "fail") : ""}`}>
            {s.test_result.ran
              ? s.test_result.success
                ? "测试通过 ✅"
                : "测试未通过 ❌"
              : s.test_result.message || "未运行测试"}
            {s.test_result.command && <code> · {s.test_result.command}</code>}
          </div>
          {s.test_result.failure_analysis && !s.test_result.success && (
            <div style={{ fontSize: 12, marginTop: 6 }}>
              新增失败：{s.test_result.failure_analysis.new_failures?.length ? s.test_result.failure_analysis.new_failures.join(", ") : "无"}
              {" · "}原有失败：{s.test_result.failure_analysis.existing_failures?.length ? s.test_result.failure_analysis.existing_failures.join(", ") : "无"}
            </div>
          )}
          {s.test_result.output && <pre className="code-output">{s.test_result.output.slice(-1400)}</pre>}
        </div>
      )}

      {s.local_commit?.sha && (
        <div className="wb-section">
          <div className="wb-section-title">本地提交</div>
          <div style={{ fontSize: 12 }}><code>{s.local_commit.sha.slice(0, 10)}</code> · {s.local_commit.message}（未 push / 未开 PR）</div>
        </div>
      )}

      {s.error && <div className="code-error">⚠ {s.error}</div>}
      {(s.termination_reason || s.run_id) && (
        <div className="code-termination" style={{ fontSize: 12, color: "var(--text-3)", marginTop: 6 }}>
          {s.termination_reason && (
            <span>
              终止原因：{TERMINATION_LABEL[s.termination_reason] || s.termination_reason}
            </span>
          )}
          {s.run_id && <span style={{ marginLeft: 10 }}>Run：<code>{s.run_id}</code></span>}
        </div>
      )}
    </div>
  );
}
