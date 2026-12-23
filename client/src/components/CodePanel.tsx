import { useCallback, useEffect, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import { t, tf, useLocale } from "../i18n/strings";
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
  useLocale();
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
      notify("err", tf("code.toast.loadFailed", { error: (e as Error).message }));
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
      notify("err", t("code.toast.needRepoTask"));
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
      notify("ok", t("code.toast.created"));
      await refresh();
    } catch (e) {
      notify("err", tf("code.toast.createFailed", { error: (e as Error).message }));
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
      return t("code.toast.implemented");
    });

  const verifyOne = (id: string) =>
    withBusy(id, async () => {
      const r = await verifyCodeSession(id);
      if (!r.ran) return r.message || t("code.toast.noTests");
      if (r.success) return t("code.toast.testsPassed");
      const analysis = r.failure_analysis;
      if (analysis?.new_failures?.length) {
        return tf("code.toast.testsFailedNew", { tests: analysis.new_failures.slice(0, 3).join(", ") });
      }
      if (analysis?.existing_failures?.length) {
        return tf("code.toast.testsFailedExisting", { tests: analysis.existing_failures.slice(0, 3).join(", ") });
      }
      return t("code.toast.testsFailed");
    });

  const baselineOne = (id: string) =>
    withBusy(id, async () => {
      const r = await baselineCodeSession(id);
      if (!r.ran) return r.message || t("code.toast.baselineNotRun");
      return r.success
        ? t("code.toast.baselinePassed")
        : tf("code.toast.baselineFailed", { count: r.failed_tests?.length || 0 });
    });

  const commitOne = (id: string) =>
    withBusy(id, async () => {
      const r = await commitCodeSession(id);
      return r.success ? tf("code.toast.committed", { sha: String(r.commit || "").slice(0, 10) }) : r.message;
    });

  const prOne = (id: string) =>
    withBusy(id, async () => {
      const r = await openPrCodeSession(id);
      if (r.success && r.url) {
        window.open(r.url, "_blank");
        return tf("code.toast.prCreated", { url: r.url });
      }
      if (r.commands) return r.message || t("code.toast.prNotOpened");
      return r.message || t("code.toast.prFailed");
    });

  const cleanupOne = (id: string) =>
    withBusy(id, async () => {
      await cleanupCodeSession(id);
      return t("code.toast.cleaned");
    });

  const resetOne = (id: string) =>
    withBusy(id, async () => {
      if (!window.confirm(t("code.toast.resetConfirm"))) return t("code.toast.cancelled");
      const r = await resetCodeSession(id);
      return r.message;
    });

  const active = sessions.find((s) => s.id === selected) || null;

  return (
    <PanelShell
      className="code-panel"
      leading={(
        <button type="button" className="iconbtn" onClick={onClose} title={t("code.close")} aria-label={t("code.close")}>
          <Icon name="x" />
        </button>
      )}
      icon="code"
      title={t("code.title")}
      subtitle={t("code.subtitle")}
      actions={(
        <button type="button" className="btn primary" onClick={() => setFormOpen((o) => !o)}>
          <Icon name={formOpen ? "chevronDown" : "plus"} size={15} />
          {t("code.newSession")}
        </button>
      )}
    >
      {formOpen && (
        <div className="code-create">
          {defaultFolder && (
            <div style={{ fontSize: 12, color: "var(--text-3)", marginBottom: 8 }}>
              {t("code.currentDir")}<code>{defaultFolder}</code>
              {repo !== defaultFolder && (
                <button type="button"
                  className="btn"
                  style={{ marginLeft: 8, height: 24, padding: "0 8px" }}
                  onClick={() => setRepo(defaultFolder)}
                >
                  {t("code.useCurrentDir")}
                </button>
              )}
            </div>
          )}
          <div className="code-create-grid">
            <input
              placeholder={t("code.repoPlaceholder")}
              value={repo}
              onChange={(e) => setRepo(e.target.value)}
              autoFocus
            />
            <input
              placeholder={t("code.taskPlaceholder")}
              value={task}
              onChange={(e) => setTask(e.target.value)}
            />
          </div>
          <div className="code-create-row">
            <input
              className="code-base"
              placeholder={t("code.basePlaceholder")}
              value={base}
              onChange={(e) => setBase(e.target.value)}
            />
            <input
              placeholder={t("code.testCmdPlaceholder")}
              value={testCmd}
              onChange={(e) => setTestCmd(e.target.value)}
              style={{ minWidth: 260 }}
              title={t("code.testCmdTitle")}
            />
            <button type="button" className="btn" disabled={creating} onClick={onCreate}>
              {creating ? <Icon name="spinner" className="spin" /> : <Icon name="plus" />}
              {creating ? t("code.creating") : t("code.create")}
            </button>
            <label className="code-fix-setting">
              <span>{t("code.autoFix")}</span>
              <select value={maxFixAttempts} onChange={(e) => setMaxFixAttempts(Number(e.target.value))}>
                <option value={0}>{t("code.autoFixOff")}</option>
                {[1, 2, 3, 5].map((n) => <option key={n} value={n}>{tf("code.autoFixRounds", { n })}</option>)}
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
              <strong>{t("code.emptyTitle")}</strong>
              <p>
                {t("code.emptyDesc1")}<em>{t("code.emptyDescEm")}</em>{t("code.emptyDesc2")}
              </p>
              <button type="button" className="btn primary" onClick={() => setFormOpen(true)}>
                <Icon name="plus" size={15} /> {t("code.startFirst")}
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
              <span>{t("code.selectHint")}</span>
            </div>
          )}
        </div>
      </div>

      {toast && <div className={`toast ${toast.k}`}>{toast.m}</div>}
    </PanelShell>
  );
}
