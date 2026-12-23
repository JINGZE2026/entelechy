import { useEffect, useMemo, useState } from "react";
import { Icon } from "../../lib/icons";
import { t, tf, useLocale, type StringKey } from "../../i18n/strings";
import {
  decideCodeDiffFile,
  getCodeDiff,
  type CodeDiff,
  type CodeSession,
} from "../../api";

type Status = CodeSession["status"];

export const STATUS_KEYS: Record<Status, StringKey> = {
  created: "code.status.created",
  running: "code.status.running",
  implemented: "code.status.implemented",
  needs_llm: "code.status.needs_llm",
  verified: "code.status.verified",
  test_failed: "code.status.test_failed",
  pr_open: "code.status.pr_open",
  failed: "code.status.failed",
  cleaned: "code.status.cleaned",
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

export const TERMINATION_KEYS: Record<string, StringKey> = {
  verified: "code.term.verified",
  succeeded: "code.term.succeeded",
  needs_llm: "code.term.needs_llm",
  no_changes: "code.term.no_changes",
  test_failed: "code.term.test_failed",
  timeout: "code.term.timeout",
  runner_failed: "code.term.runner_failed",
  baseline_failures_remaining: "code.term.baseline_failures_remaining",
};

export function fmtAgo(ts?: number): string {
  if (!ts) return "";
  const s = Math.max(0, Math.floor(Date.now() / 1000 - ts));
  if (s < 60) return t("auto.ago.justNow");
  if (s < 3600) return tf("auto.ago.minutes", { n: Math.floor(s / 60) });
  if (s < 86400) return tf("auto.ago.hours", { n: Math.floor(s / 3600) });
  return tf("auto.ago.days", { n: Math.floor(s / 86400) });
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

export function parseDiffFiles(raw?: string): ParsedDiffFile[] {
  if (!raw) return [];
  const files: ParsedDiffFile[] = [];
  let current: ParsedDiffFile | null = null;
  for (const line of raw.split("\n")) {
    if (line.startsWith("diff --git ")) {
      const match = line.match(/^diff --git a\/(.+?) b\/(.+)$/);
      current = { name: match?.[2] || match?.[1] || t("code.unnamedFile"), lines: [line] };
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
  useLocale();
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
      .catch(() => alive && setDiff({ ok: false, error: t("code.diffLoadFailed") }))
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
          {t(STATUS_KEYS[s.status])}
        </span>
      </div>
      <div className="wb-task">{s.task}</div>
      <div className="wb-meta">{s.worktree_path}</div>
      <div className="wb-delivery">
        <div><strong>{t("code.delivery.title")}</strong><span>{deliveryConfirmed[s.id] ? t("code.delivery.confirmed") : t("code.delivery.hint")}</span></div>
        <div className="wb-delivery__actions">
          <button type="button" className="chip" onClick={() => { navigator.clipboard?.writeText(s.worktree_path); }}>{t("code.delivery.copyPath")}</button>
          <button type="button" className={`chip ${deliveryConfirmed[s.id] ? "chip--primary" : ""}`} onClick={() => setDeliveryConfirmed((v) => ({ ...v, [s.id]: !v[s.id] }))}>
            {deliveryConfirmed[s.id] ? t("code.delivery.unconfirm") : t("code.delivery.confirm")}
          </button>
        </div>
      </div>

      <div className="wb-actions">
        <button type="button" className="chip" disabled={busy} onClick={onRun}>
          <Icon name="play" size={13} /> {t("code.action.run")}
        </button>
        <button type="button" className="chip" disabled={busy} onClick={onBaseline} title={t("code.action.baselineTitle")}>
          <Icon name="check" size={13} /> {t("code.action.baseline")}
        </button>
        <button type="button" className="chip" disabled={busy} onClick={onVerify}>
          <Icon name="check" size={13} /> {t("code.action.verify")}
        </button>
        <button type="button" className="chip" disabled={busy} onClick={onCommit} title={t("code.action.commitTitle")}>
          <Icon name="layers" size={13} /> {t("code.action.commit")}
        </button>
        <button type="button" className="chip" disabled={busy} onClick={onPr}>
          <Icon name="layers" size={13} /> {t("code.action.pr")}
        </button>
        <button type="button" className="chip danger" disabled={busy || s.status === "created"} onClick={onReset} title={t("code.action.resetTitle")}>
          <Icon name="refresh" size={13} /> {t("code.action.reset")}
        </button>
        <button type="button" className="chip danger" disabled={busy} onClick={onCleanup}>
          <Icon name="trash" size={13} /> {t("code.action.cleanup")}
        </button>
      </div>

      {s.repair_attempts ? (
        <div className="code-repair-status">
          <Icon name="refresh" size={12} className={busy ? "spin" : ""} />
          {tf("code.repair.tried", { n: s.repair_attempts })}
          {s.repair_context && <span title={s.repair_context}> · {t("code.repair.context")}</span>}
        </div>
      ) : null}

      {s.pr_url && (
        <a className="wb-pr" href={s.pr_url} target="_blank" rel="noreferrer">
          <Icon name="layers" size={14} /> {tf("code.pr.created", { n: s.pr_number ?? "" })}
        </a>
      )}

      <div className="wb-section">
        <div className="wb-section-title">
          {t("code.files.title")}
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
          <div className="wb-diff-empty">{t("code.files.empty")}</div>
        )}
        {diff?.files?.length ? (
          <div className="wb-files">
            {fileChunks.map((f) => {
              const expanded = expandedFiles.has(f.name);
              return (
                <div className="wb-file-group" key={f.name}>
                  <div className="wb-file wb-file-row">
                    <button className="wb-file-toggle" type="button" aria-expanded={expanded} onClick={() => toggleFile(f.name)}>
                      <Icon name={expanded ? "chevronDown" : "chevronRight"} size={13} />
                      <Icon name="code" size={13} />
                      <span className="wb-file-name">{f.name}</span>
                      <span className="wb-file-add">+{f.added}</span>
                      <span className="wb-file-del">-{f.removed}</span>
                    </button>
                    <span className="wb-file-actions">
                      <button type="button" className="wb-file-action" disabled={decidingFile === f.name} onClick={() => void decideFile(f.name, "accept")}>{t("code.files.accept")}</button>
                      <button type="button" className="wb-file-action" disabled={decidingFile === f.name} onClick={() => void decideFile(f.name, "reject")}>{t("code.files.reject")}</button>
                      <button type="button" className="wb-file-action" disabled={decidingFile === f.name} onClick={() => void decideFile(f.name, "undo")}>{t("code.files.undo")}</button>
                    </span>
                  </div>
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
          {t("code.diff.title")}
          {diff?.truncated && <span className="wb-section-sub">{t("code.diff.truncated")}</span>}
          {diff?.raw && (
            <button className="wb-diff-toggle" type="button" onClick={() => setShowFullDiff((value) => !value)}>
              <Icon name={showFullDiff ? "chevronUp" : "chevronDown"} size={12} />
              {showFullDiff ? t("code.diff.collapse") : t("code.diff.expand")}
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
          !loading && <div className="wb-diff-empty">{t("code.diff.empty")}</div>
        )}
      </div>

      {s.baseline_test_result && (
        <div className="wb-section">
          <div className="wb-section-title">{t("code.baseline.title")}</div>
          <div className={`code-test ${s.baseline_test_result.ran ? (s.baseline_test_result.success ? "pass" : "fail") : ""}`}>
            {s.baseline_test_result.ran
              ? s.baseline_test_result.success
                ? t("code.baseline.pass")
                : tf("code.baseline.fail", { count: s.baseline_test_result.failed_tests?.length || 0 })
              : s.baseline_test_result.message || t("code.baseline.notRun")}
            {s.baseline_test_result.command && <code> · {s.baseline_test_result.command}</code>}
          </div>
          {s.baseline_test_result.failed_tests?.length ? (
            <div className="code-output" style={{ fontSize: 12 }}>
              {tf("code.baseline.existing", { tests: s.baseline_test_result.failed_tests.join(", ") })}
            </div>
          ) : null}
        </div>
      )}

      {s.test_result && (
        <div className="wb-section">
          <div className="wb-section-title">{t("code.tests.title")}</div>
          <div className={`code-test ${s.test_result.ran ? (s.test_result.success ? "pass" : "fail") : ""}`}>
            {s.test_result.ran
              ? s.test_result.success
                ? t("code.tests.pass")
                : t("code.tests.fail")
              : s.test_result.message || t("code.tests.notRun")}
            {s.test_result.command && <code> · {s.test_result.command}</code>}
          </div>
          {s.test_result.failure_analysis && !s.test_result.success && (
            <div style={{ fontSize: 12, marginTop: 6 }}>
              {tf("code.tests.newFailures", { tests: s.test_result.failure_analysis.new_failures?.length ? s.test_result.failure_analysis.new_failures.join(", ") : t("code.tests.none") })}
              {" · "}
              {tf("code.tests.existingFailures", { tests: s.test_result.failure_analysis.existing_failures?.length ? s.test_result.failure_analysis.existing_failures.join(", ") : t("code.tests.none") })}
            </div>
          )}
          {s.test_result.output && <pre className="code-output">{s.test_result.output.slice(-1400)}</pre>}
        </div>
      )}

      {s.local_commit?.sha && (
        <div className="wb-section">
          <div className="wb-section-title">{t("code.commit.title")}</div>
          <div style={{ fontSize: 12 }}><code>{s.local_commit.sha.slice(0, 10)}</code> · {s.local_commit.message}{t("code.commit.note")}</div>
        </div>
      )}

      {s.error && <div className="code-error">⚠ {s.error}</div>}
      {(s.termination_reason || s.run_id) && (
        <div className="code-termination" style={{ fontSize: 12, color: "var(--text-3)", marginTop: 6 }}>
          {s.termination_reason && (
            <span>
              {tf("code.termination", { reason: TERMINATION_KEYS[s.termination_reason] ? t(TERMINATION_KEYS[s.termination_reason]) : s.termination_reason })}
            </span>
          )}
          {s.run_id && <span style={{ marginLeft: 10 }}>{t("code.runId")} <code>{s.run_id}</code></span>}
        </div>
      )}
    </div>
  );
}
