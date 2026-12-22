import { useCallback, useEffect, useMemo, useState } from "react";
import * as api from "../../api";
import type { CodeSession } from "../../api";
import { Icon } from "../../lib/icons";

type DiffComment = { id: string; file: string; snippet: string; text: string; at: string };

function sliceDiff(raw: string, file: string): string {
  if (!raw || !file) return raw || "";
  const lines = raw.split("\n");
  let start = -1;
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i];
    if (l.startsWith("diff --git") && (l.includes(`a/${file}`) || l.includes(`b/${file}`))) { start = i; break; }
    if (l.startsWith("+++ b/") && l.slice(6).trim() === file) { start = Math.max(0, i - 1); break; }
  }
  if (start < 0) return raw;
  const out: string[] = [];
  for (let i = start; i < lines.length; i++) {
    if (i > start && lines[i].startsWith("diff --git")) break;
    out.push(lines[i]);
  }
  return out.join("\n");
}

function lineClass(line: string): string {
  if (line.startsWith("+++") || line.startsWith("---") || line.startsWith("diff --git") || line.startsWith("index ")) return "is-meta";
  if (line.startsWith("@@")) return "is-hunk";
  if (line.startsWith("+")) return "is-add";
  if (line.startsWith("-")) return "is-del";
  return "";
}

export default function ChangesTab({
  toast,
  onQuoteToChat,
  onOpenView,
}: {
  toast: (msg: string, kind?: "ok" | "err" | "info") => void;
  onQuoteToChat?: (text: string) => void;
  onOpenView?: (view: "files" | "code") => void;
}) {
  const [sessions, setSessions] = useState<CodeSession[]>([]);
  const [sessionId, setSessionId] = useState("");
  const [diff, setDiff] = useState<api.CodeDiff | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedFile, setSelectedFile] = useState("");
  const [comments, setComments] = useState<Record<string, DiffComment[]>>({});
  const [commentText, setCommentText] = useState("");
  const [snippet, setSnippet] = useState("");

  const loadSessions = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.listCodeSessions();
      const list = res.sessions || [];
      setSessions(list);
      const preferred = list.find((s) => s.status !== "cleaned") || list[0];
      setSessionId(preferred?.id || "");
      if (!preferred) setDiff(null);
    } catch (err: any) {
      setError(String(err?.message || err));
      setSessions([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void loadSessions(); }, [loadSessions]);

  const loadDiff = useCallback(async (id: string) => {
    if (!id) return;
    setLoading(true);
    setError(null);
    try {
      const res = await api.getCodeDiff(id);
      setDiff(res);
      const first = res.files?.[0]?.name || "";
      setSelectedFile(first);
    } catch (err: any) {
      setError(String(err?.message || err));
      setDiff(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { if (sessionId) void loadDiff(sessionId); }, [sessionId, loadDiff]);

  const rawSlice = useMemo(() => sliceDiff(diff?.raw || "", selectedFile), [diff?.raw, selectedFile]);
  const fileComments = comments[selectedFile] || [];

  const captureSnippet = () => {
    const sel = window.getSelection()?.toString().trim() || "";
    setSnippet(sel.slice(0, 400));
  };

  const addComment = () => {
    const text = commentText.trim();
    if (!text && !snippet) {
      toast("请输入审阅意见或选中一段 diff 内容", "info");
      return;
    }
    const file = selectedFile || "(全部文件)";
    const entry: DiffComment = {
      id: `c_${Date.now()}`,
      file,
      snippet,
      text: text || "请检查这段变更",
      at: new Date().toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" }),
    };
    setComments((prev) => ({ ...prev, [file]: [...(prev[file] || []), entry] }));
    setCommentText("");
    setSnippet("");
    toast("已添加行内评论", "ok");
  };

  const quoteComment = (c: DiffComment) => {
    onQuoteToChat?.(`请根据 diff 审阅意见修改：\n文件：${c.file}\n${c.snippet ? `选中内容：\n> ${c.snippet}\n` : ""}意见：${c.text}`);
    toast("已引用审阅意见到对话输入框", "ok");
  };

  const statusLabel: Record<string, string> = {
    created: "已创建", running: "运行中", implemented: "已实现", verified: "已验证",
    test_failed: "测试失败", pr_open: "PR 已开", failed: "失败", cleaned: "已清理", needs_llm: "待模型",
  };

  return (
    <div className="wbc">
      <div className="wbp-head">
        <div className="wbp-head__title">
          <Icon name="code" size={14} />
          <span>变更</span>
          {diff?.files?.length ? <span className="wbp-count">{diff.files.length} 文件</span> : null}
        </div>
        <div className="wbc-topacts">
          {sessions.length > 0 && (
            <select
              className="wbc-select"
              value={sessionId}
              onChange={(e) => setSessionId(e.target.value)}
              aria-label="选择代码会话"
            >
              {sessions.map((s) => (
                <option key={s.id} value={s.id}>{s.task || s.id} · {statusLabel[s.status] || s.status}</option>
              ))}
            </select>
          )}
          <button
            type="button"
            className="wbp-iconbtn"
            onClick={() => { if (sessionId) void loadDiff(sessionId); else void loadSessions(); }}
            disabled={loading}
            title="刷新变更"
            aria-label="刷新变更"
          >
            <Icon name="refresh" size={13} className={loading ? "spin" : ""} />
          </button>
        </div>
      </div>

      {loading && <div className="wbp-state"><span className="spin" /> 正在读取变更…</div>}
      {!loading && error && (
        <div className="wbp-state wbp-state--error">
          <Icon name="alert" size={20} />
          <strong>变更加载失败</strong>
          <p>{error}</p>
          <button type="button" className="btn" onClick={() => void loadSessions()}>重试</button>
        </div>
      )}
      {!loading && !error && sessions.length === 0 && (
        <div className="wbp-state">
          <span className="wb-empty__ic"><Icon name="code" size={20} /></span>
          <strong>暂无代码会话变更</strong>
          <p>在代码工作台创建会话后，文件 diff 与审阅意见会显示在这里，并可直接引用回对话。</p>
          {onOpenView && <button type="button" className="btn" onClick={() => onOpenView("code")}>打开代码工作台</button>}
        </div>
      )}
      {!loading && !error && sessions.length > 0 && diff && (
        <>
          {diff.files?.length ? (
            <div className="wbc-files" aria-label="变更文件">
              {diff.files.map((f) => (
                <button
                  type="button"
                  key={f.name}
                  className={`wbc-file${selectedFile === f.name ? " is-selected" : ""}`}
                  onClick={() => { setSelectedFile(f.name); setSnippet(""); }}
                >
                  <span className="wbc-file__name" title={f.name}>{f.name}</span>
                  <span className="wbc-file__stat"><em className="add">+{f.added}</em><em className="del">−{f.removed}</em></span>
                </button>
              ))}
            </div>
          ) : <div className="wbp-state"><strong>当前会话没有文件变更</strong></div>}

          <div className="wbc-diffwrap">
            {rawSlice ? (
              <pre className="wbc-diff" onMouseUp={captureSnippet} aria-label="文件差异">
                {rawSlice.split("\n").map((line, i) => (
                  <span key={i} className={`wbc-diff__line ${lineClass(line)}`}>{line || " "}</span>
                ))}
              </pre>
            ) : (
              <div className="wbf-hint">此会话暂无 diff 内容；可稍后刷新重试。</div>
            )}
          </div>

          <div className="wbc-comments">
            <div className="wbc-comments__head">
              <span><Icon name="message" size={12} /> 行内评论 · {fileComments.length}</span>
              {snippet && <span className="wbc-snippet" title={snippet}>已选：{snippet.slice(0, 36)}{snippet.length > 36 ? "…" : ""}</span>}
            </div>
            {fileComments.length > 0 && (
              <div className="wbc-comment-list">
                {fileComments.map((c) => (
                  <div className="wbc-comment" key={c.id}>
                    <div className="wbc-comment__body">
                      <strong>{c.file} <span>{c.at}</span></strong>
                      {c.snippet && <code>{c.snippet}</code>}
                      <p>{c.text}</p>
                    </div>
                    <div className="wbc-comment__actions">
                      <button type="button" className="chip" onClick={() => quoteComment(c)}>引用到对话</button>
                      <button
                        type="button"
                        className="chip"
                        onClick={() => setComments((prev) => ({ ...prev, [c.file]: (prev[c.file] || []).filter((x) => x.id !== c.id) }))}
                      >
                        删除
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
            <div className="wbc-comment-form">
              <input
                value={commentText}
                onChange={(e) => setCommentText(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter") addComment(); }}
                placeholder={`针对 ${selectedFile || "当前变更"} 添加审阅意见…`}
                aria-label="审阅意见"
              />
              <button type="button" className="chip chip--primary" onClick={addComment}>添加评论</button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
