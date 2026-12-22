import { useCallback, useEffect, useRef, useState } from "react";
import * as api from "../../api";
import type { TerminalResult } from "../../api";
import { Icon } from "../../lib/icons";
import { t, tf } from "../../i18n/strings";

const HISTORY_KEY = "entelechy_terminal_history_v1";
const MAX_HISTORY = 30;
const QUICK_COMMANDS = ["pwd", "ls -la", "git status --short"];

type Entry = {
  id: number;
  command: string;
  cwd: string;
  status: "running" | "ok" | "err";
  result?: TerminalResult;
  error?: string;
};

function loadHistory(): string[] {
  try {
    const raw = localStorage.getItem(HISTORY_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.filter((x) => typeof x === "string").slice(0, MAX_HISTORY) : [];
  } catch {
    return [];
  }
}

function saveHistory(list: string[]) {
  try {
    localStorage.setItem(HISTORY_KEY, JSON.stringify(list));
  } catch {
    /* storage may be unavailable in private mode */
  }
}

export default function TerminalTab({ folder }: { folder?: string }) {
  const [cwd, setCwd] = useState(folder || "");
  const [input, setInput] = useState("");
  const [entries, setEntries] = useState<Entry[]>([]);
  const [history, setHistory] = useState<string[]>(() => loadHistory());
  const [historyIndex, setHistoryIndex] = useState(-1);
  const [running, setRunning] = useState(false);
  const [activeExecId, setActiveExecId] = useState<string | null>(null);
  const [pty, setPty] = useState<{ sessionId: string; shell: string } | null>(null);
  const [ptyOutput, setPtyOutput] = useState("");
  const [ptyInput, setPtyInput] = useState("");
  const [ptyExited, setPtyExited] = useState(false);
  const [ptyError, setPtyError] = useState<string | null>(null);
  const ptyOffsetRef = useRef(0);
  const ptyOutRef = useRef<HTMLPreElement>(null);
  const logRef = useRef<HTMLDivElement>(null);
  const idRef = useRef(1);

  useEffect(() => {
    let cancelled = false;
    const resolveRoot = async () => {
      if (folder) {
        setCwd(folder);
        return;
      }
      try {
        const res = await api.getFsTree("", 1);
        if (!cancelled && res.root) setCwd(res.root);
      } catch {
        /* fall back to backend default workspace root */
      }
    };
    void resolveRoot();
    return () => {
      cancelled = true;
    };
  }, [folder]);

  useEffect(() => {
    const el = logRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [entries]);

  useEffect(() => {
    if (!pty) return;
    let cancelled = false;
    const timer = window.setInterval(() => {
      void (async () => {
        try {
          const res = await api.pollTerminalSession(pty.sessionId, ptyOffsetRef.current);
          if (cancelled) return;
          if (res.offset > ptyOffsetRef.current) {
            ptyOffsetRef.current = res.offset;
            setPtyOutput((prev) => (prev + res.chunk).slice(-120000));
          }
          if (res.exited) setPtyExited(true);
        } catch {
          if (!cancelled) setPtyExited(true);
        }
      })();
    }, 250);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [pty]);

  useEffect(() => {
    const el = ptyOutRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [ptyOutput]);

  const run = useCallback(
    async (raw?: string) => {
      const command = (raw ?? input).trim();
      if (!command || running) return;
      setInput("");
      setHistoryIndex(-1);
      setHistory((prev) => {
        const next = [command, ...prev.filter((c) => c !== command)].slice(0, MAX_HISTORY);
        saveHistory(next);
        return next;
      });
      const id = idRef.current++;
      const execId =
        typeof crypto !== "undefined" && "randomUUID" in crypto
          ? crypto.randomUUID()
          : `t-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      setEntries((prev) => [...prev, { id, command, cwd, status: "running" }]);
      setRunning(true);
      setActiveExecId(execId);
      try {
        const res = await api.terminalExec(command, cwd, 15, execId);
        if (res.cwd) setCwd(res.cwd);
        setEntries((prev) =>
          prev.map((e) =>
            e.id === id ? { ...e, status: res.ok ? "ok" : "err", result: res, cwd: res.cwd || e.cwd } : e
          )
        );
      } catch (err: any) {
        setEntries((prev) =>
          prev.map((e) =>
            e.id === id ? { ...e, status: "err", error: String(err?.message || err) } : e
          )
        );
      } finally {
        setRunning(false);
        setActiveExecId(null);
      }
    },
    [cwd, input, running]
  );

  const cancel = useCallback(async () => {
    if (!activeExecId) return;
    try {
      await api.terminalCancel(activeExecId);
    } catch {
      /* the pending entry will surface the failure if the command never ends */
    }
  }, [activeExecId]);

  const openPty = useCallback(async () => {
    setPtyError(null);
    try {
      const info = await api.createTerminalSession(cwd);
      ptyOffsetRef.current = 0;
      setPtyOutput("");
      setPtyInput("");
      setPtyExited(false);
      setPty({ sessionId: info.session_id, shell: info.shell || "sh" });
    } catch (err: any) {
      setPtyError(String(err?.message || err));
    }
  }, [cwd]);

  const closePty = useCallback(async () => {
    if (!pty) return;
    const current = pty;
    setPty(null);
    setPtyExited(false);
    ptyOffsetRef.current = 0;
    try {
      await api.closeTerminalSession(current.sessionId);
    } catch {
      /* session may already have exited */
    }
  }, [pty]);

  const sendPty = useCallback(async () => {
    if (!pty || ptyExited) return;
    const data = ptyInput + "\r";
    setPtyInput("");
    try {
      await api.sendTerminalInput(pty.sessionId, data);
    } catch (err: any) {
      setPtyError(String(err?.message || err));
    }
  }, [pty, ptyExited, ptyInput]);

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void run();
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      if (!history.length) return;
      const next = Math.min(historyIndex + 1, history.length - 1);
      setHistoryIndex(next);
      setInput(history[next]);
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      if (historyIndex <= 0) {
        setHistoryIndex(-1);
        setInput("");
        return;
      }
      const next = historyIndex - 1;
      setHistoryIndex(next);
      setInput(history[next]);
    }
  };

  return (
    <div className="wbt">
      <div className="wbt-toolbar">
        <span className="wbf-root" title={cwd || t("terminal.defaultCwd")}>
          <Icon name="folder" size={12} /> {cwd || t("terminal.defaultCwd")}
        </span>
        <div className="wbf-toolbar__actions">
          <button
            type="button"
            className="chip"
            onClick={() => void (pty ? closePty() : openPty())}
            title={pty ? t("terminal.ptyCloseTitle") : t("terminal.ptyOpenTitle")}
          >
            <Icon name="terminal" size={11} /> {pty ? t("terminal.ptyClose") : t("terminal.ptyOpen")}
          </button>
          <button
            type="button"
            className="chip"
            onClick={() => setEntries([])}
            disabled={running || !entries.length}
            title={t("terminal.clearTitle")}
          >
            <Icon name="trash" size={11} /> {t("terminal.clear")}
          </button>
        </div>
      </div>

      {ptyError && <div className="wbt-note wbt-note--err">{t("terminal.ptyOpenFailed")}: {ptyError}</div>}
      {pty && (
        <div className="wbt-pty">
          <div className="wbt-pty__head">
            <span>{t("terminal.ptyTitle")} · {pty.shell}</span>
            <span className={`wbt-exit${ptyExited ? " is-err" : " is-ok"}`}>
              {ptyExited ? t("terminal.ptyExited") : t("terminal.ptyRunning")}
            </span>
          </div>
          <pre className="wbt-pty__out" ref={ptyOutRef}>{ptyOutput || t("terminal.ptyWaiting")}</pre>
          <div className="wbt-form">
            <span className="wbt-form__prompt">$</span>
            <input
              className="wbt-input"
              value={ptyInput}
              onChange={(e) => setPtyInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  void sendPty();
                }
              }}
              placeholder={t("terminal.ptyPlaceholder")}
              aria-label={t("terminal.ptyInputAria")}
              disabled={ptyExited}
              spellCheck={false}
              autoComplete="off"
            />
            <button
              type="button"
              className="btn wbt-run"
              onClick={() => void sendPty()}
              disabled={ptyExited || !ptyInput.trim()}
            >
              {t("terminal.ptySend")}
            </button>
          </div>
        </div>
      )}

      <div className="wbt-log" ref={logRef} role="log" aria-live="polite">
        {!entries.length && (
          <div className="wbt-empty">
            <Icon name="terminal" size={18} />
            <strong>{t("terminal.title")}</strong>
            <p>{t("terminal.emptyDesc")}</p>
          </div>
        )}
        {entries.map((entry) => (
          <div className={`wbt-entry wbt-entry--${entry.status}`} key={entry.id}>
            <div className="wbt-entry__cmd">
              <span className="wbt-entry__prompt">$</span>
              <code>{entry.command}</code>
              <span className="wbt-entry__meta">
                {entry.status === "running" ? (
                  <><Icon name="refresh" size={11} className="spin" /> {t("terminal.running")}</>
                ) : entry.result ? (
                  <>
                    <span className={`wbt-exit${entry.result.ok ? " is-ok" : " is-err"}`}>
                      {entry.result.cancelled
                        ? t("terminal.cancelled")
                        : entry.result.timed_out
                          ? t("terminal.timeout")
                          : tf("terminal.exitCode", { code: entry.result.exit_code })}
                    </span>
                    <span>{entry.result.duration_ms}ms</span>
                  </>
                ) : null}
              </span>
            </div>
            {entry.result?.stdout && <pre className="wbt-stdout">{entry.result.stdout}</pre>}
            {entry.result?.stderr && <pre className="wbt-stderr">{entry.result.stderr}</pre>}
            {entry.result?.truncated && <div className="wbt-note">{t("terminal.truncated")}</div>}
            {entry.result?.timed_out && <div className="wbt-note wbt-note--err">{t("terminal.timedOutNote")}</div>}
            {entry.result?.cancelled && <div className="wbt-note">{t("terminal.cancelledNote")}</div>}
            {entry.error && <pre className="wbt-stderr">{entry.error}</pre>}
          </div>
        ))}
      </div>

      <div className="wbt-quick">
        {QUICK_COMMANDS.map((cmd) => (
          <button type="button" className="chip" key={cmd} onClick={() => void run(cmd)} disabled={running}>
            {cmd}
          </button>
        ))}
      </div>

      <div className="wbt-form">
        <span className="wbt-form__prompt">$</span>
        <input
          className="wbt-input"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={onKeyDown}
          placeholder={t("terminal.placeholder")}
          aria-label={t("terminal.inputAria")}
          spellCheck={false}
          autoComplete="off"
        />
        {running && activeExecId && (
          <button type="button" className="btn wbt-cancel" onClick={() => void cancel()} title={t("terminal.stopTitle")}>
            <Icon name="x" size={13} /> {t("terminal.stop")}
          </button>
        )}
        <button
          type="button"
          className="btn primary wbt-run"
          onClick={() => void run()}
          disabled={running || !input.trim()}
        >
          <Icon name={running ? "refresh" : "play"} size={13} className={running ? "spin" : ""} />
          {running ? t("terminal.running") : t("terminal.run")}
        </button>
      </div>
      <p className="wbt-hint">{t("terminal.hint")}</p>
    </div>
  );
}
