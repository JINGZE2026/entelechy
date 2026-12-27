import { useEffect, useRef, useState } from "react";
import * as api from "../api";
import { getApiBase } from "../api";
import { Icon } from "../lib/icons";
import { useFocusTrap } from "../lib/focus";

interface Props {
  name: string;
  /** 本地项目文件路径：产物预览失败时按纯文本读取（新建文件等场景）。 */
  fsPath?: string;
  onClose: () => void;
}

const TEXT_FILE_RE = /\.(md|markdown|txt|json|csv|log|ya?ml|toml|ini|ts|tsx|js|jsx|py|html|css|sh)$/i;

function assetUrl(path?: string): string {
  if (!path) return "";
  return path.startsWith("http") ? path : `${getApiBase()}${path}`;
}

function humanSize(bytes: number): string {
  if (!bytes) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

const RENDERER_LABEL: Record<string, string> = {
  libreoffice: "LibreOffice 渲染",
  quicklook: "系统缩略图",
  structured: "结构化预览",
  native: "原生文件",
};

export default function ArtifactPreview({ name, fsPath, onClose }: Props) {
  const [data, setData] = useState<api.ArtifactPreviewData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [localText, setLocalText] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [attempt, setAttempt] = useState(0);
  const [page, setPage] = useState(1);
  const [activeName, setActiveName] = useState(name);
  const [editOpen, setEditOpen] = useState(false);
  const [slideIdx, setSlideIdx] = useState("1");
  const [findText, setFindText] = useState("");
  const [replaceText, setReplaceText] = useState("");
  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState<string | null>(null);
  const [saveErr, setSaveErr] = useState<string | null>(null);
  const [aiOpen, setAiOpen] = useState(false);
  const [aiInstruction, setAiInstruction] = useState("精简表达、突出结论与关键数据，保持中文专业汇报风格");
  const [aiSaving, setAiSaving] = useState(false);
  const [aiErr, setAiErr] = useState<string | null>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  useFocusTrap(panelRef);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => {
    setActiveName(name);
  }, [name]);

  useEffect(() => {
    let alive = true;
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 30_000);

    setLoading(true);
    setError(null);
    setData(null);
    setLocalText(null);
    setPage(1);

    api
      .getArtifactPreview(activeName, controller.signal)
      .then((res) => {
        if (alive) setData(res);
      })
      .catch(async (e: any) => {
        if (!alive) return;
        // 新建文件等本地项目文件不是受版本管理的产物：退回 /fs/read 纯文本预览。
        if (fsPath && TEXT_FILE_RE.test(fsPath)) {
          try {
            const file = await api.readFile(fsPath);
            if (alive) setLocalText(file.content);
            return;
          } catch {
            /* 读取失败按原错误展示 */
          }
        }
        if (!alive) return;
        const message =
          e?.name === "AbortError"
            ? "预览超时，请直接下载查看"
            : e?.message || "预览生成失败，请下载查看";
        setError(message);
      })
      .finally(() => {
        if (alive) setLoading(false);
        window.clearTimeout(timer);
      });

    return () => {
      alive = false;
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [activeName, attempt, fsPath]);

  async function resolveActiveArtifact(): Promise<api.ArtifactInfo> {
    const list = await api.listArtifacts(200);
    const art =
      list.artifacts.find((a) => a.version?.name === activeName || a.name === activeName) ||
      list.artifacts.find((a) => a.version?.name?.endsWith(activeName));
    if (!art) throw new Error("该文件不是受版本管理的产物，无法局部编辑");
    return art;
  }

  async function handleAiRewrite(e: React.FormEvent) {
    e.preventDefault();
    setAiErr(null);
    setSaveMsg(null);
    const idx = Number(slideIdx);
    if (!Number.isInteger(idx) || idx < 1) {
      setAiErr("请输入有效的幻灯片页码");
      return;
    }
    setAiSaving(true);
    try {
      const art = await resolveActiveArtifact();
      const updated = await api.rewriteArtifactSlide(art.artifact_id, {
        slide_index: idx,
        instruction: aiInstruction.trim() || undefined,
      });
      const newName = updated.version?.name || updated.name || activeName;
      setActiveName(newName);
      setAiOpen(false);
      setSaveMsg(`AI 已改写为第 ${updated.latest_version} 版`);
      setAttempt((n) => n + 1);
    } catch (err) {
      setAiErr(err instanceof Error ? err.message : "AI 改写失败");
    } finally {
      setAiSaving(false);
    }
  }

  async function handleSaveSlideEdit(e: React.FormEvent) {
    e.preventDefault();
    setSaveErr(null);
    setSaveMsg(null);
    const idx = Number(slideIdx);
    if (!Number.isInteger(idx) || idx < 1) {
      setSaveErr("请输入有效的幻灯片页码");
      return;
    }
    if (!findText) {
      setSaveErr("请输入要查找的文本");
      return;
    }
    setSaving(true);
    try {
      const art = await resolveActiveArtifact();
      const updated = await api.editArtifact(art.artifact_id, {
        operation: "replace_slide_text",
        slide_index: idx,
        find: findText,
        replace: replaceText,
      });
      const newName = updated.version?.name || updated.name || activeName;
      setActiveName(newName);
      setEditOpen(false);
      setFindText("");
      setReplaceText("");
      setSaveMsg(`已保存为第 ${updated.latest_version} 版`);
      setAttempt((n) => n + 1);
    } catch (err) {
      setSaveErr(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }

  const downloadUrl = assetUrl(data?.download_url);
  const pdfUrl = assetUrl(data?.pdf_url || data?.url);
  const htmlUrl = assetUrl(data?.url);
  const thumbUrl = assetUrl(data?.thumb_url);
  const pages = data?.pages || 0;

  return (
    <div className="preview-overlay" onClick={onClose}>
      <div
        className="preview-panel"
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label={`产物预览：${activeName}`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="preview-head">
          <div className="preview-title-wrap">
            <span className="preview-title-icon">
              <Icon name="eye" size={17} />
            </span>
            <div>
              <div className="preview-title" title={activeName}>
                {name}
              </div>
              <div className="preview-subtitle">
                {data ? `${data.ext.toUpperCase()} · ${humanSize(data.size)}` : "正在读取产物…"}
                {data?.renderer ? ` · ${RENDERER_LABEL[data.renderer] || data.renderer}` : ""}
              </div>
            </div>
          </div>
          <div className="preview-actions">
            {downloadUrl && (
              <a className="btn" href={downloadUrl} download={activeName} target="_blank" rel="noreferrer">
                <Icon name="download" size={14} /> 下载
              </a>
            )}
            <button type="button" className="btn-ghost" onClick={onClose} aria-label="关闭预览">
              <Icon name="x" size={18} />
            </button>
          </div>
        </div>

        <div className="preview-body">
          {loading && (
            <div className="preview-state">
              <span className="spin" />
              正在生成预览…
            </div>
          )}

          {!loading && localText !== null && !error && (
            <pre className="preview-localtext">{localText || "（空文件，内容将在此显示）"}</pre>
          )}

          {!loading && error && (
            <div className="preview-state preview-state--error">
              <Icon name="alert" size={22} />
              <strong>预览失败</strong>
              <span>{error}</span>
              <div className="preview-state-actions">
                <button type="button" className="btn" onClick={() => setAttempt((n) => n + 1)}>
                  重试
                </button>
                {downloadUrl && (
                  <a className="btn primary" href={downloadUrl} download={activeName}>
                    下载文件
                  </a>
                )}
              </div>
            </div>
          )}

          {!loading && !error && data && (
            <>
              {data.warning && <div className="preview-warning">{data.warning}</div>}

              {thumbUrl && data.kind !== "image" && (
                <div className="preview-thumb-wrap">
                  <img className="preview-thumb" src={thumbUrl} alt={`${activeName} 首页预览`} />
                </div>
              )}

              {data.kind === "pdf" && (
                <div className="preview-pdf">
                  <iframe
                    key={`${pdfUrl}-${page}`}
                    src={`${pdfUrl}#page=${page}&toolbar=1&navpanes=0&view=FitH`}
                    title={`${activeName} PDF 预览`}
                  />
                  {pages > 1 && (
                    <div className="preview-pager">
                      <button type="button" className="btn" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>
                        <Icon name="chevronRight" size={14} style={{ transform: "rotate(180deg)" }} /> 上一页
                      </button>
                      <span>
                        {page} / {pages}
                      </span>
                      <button type="button"
                        className="btn"
                        disabled={page >= pages}
                        onClick={() => setPage((p) => Math.min(pages, p + 1))}
                      >
                        下一页 <Icon name="chevronRight" size={14} />
                      </button>
                    </div>
                  )}
                </div>
              )}

              {data.kind === "html" && (
                <div className="preview-html">
                  <iframe
                    src={htmlUrl}
                    title={`${name} 网页预览`}
                    sandbox="allow-scripts"
                    referrerPolicy="no-referrer"
                  />
                </div>
              )}

              {data.kind === "image" && (
                <div className="preview-image">
                  <img src={assetUrl(data.url)} alt={activeName} />
                </div>
              )}

              {data.kind === "table" && (
                <div className="preview-table-wrap">
                  {data.rows && data.rows.length > 0 ? (
                    <table className="preview-table">
                      <thead>
                        <tr>
                          {data.rows[0].map((cell, i) => (
                            <th key={i}>{cell || " "}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {data.rows.slice(1).map((row, r) => (
                          <tr key={r}>
                            {row.map((cell, c) => (
                              <td key={c}>{cell}</td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  ) : (
                    <div className="preview-state">表格为空</div>
                  )}
                  {data.truncated && <div className="preview-more">仅显示前 {data.rows?.length || 0} 行，完整内容请下载。</div>}
                </div>
              )}

              {data.kind === "text" && (
                <div className="preview-text">
                  {(data.paragraphs || []).map((p, i) => (
                    <p key={i}>{p}</p>
                  ))}
                  {(data.paragraphs || []).length === 0 && <div className="preview-state">文档没有可提取的文字</div>}
                  {data.truncated && <div className="preview-more">内容较长，仅显示前 {data.paragraphs?.length || 0} 段，完整内容请下载。</div>}
                </div>
              )}

              {data.kind === "slides" && (
                <div className="preview-slides">
                  {(data.slides || []).map((slide, i) => (
                    <div className="preview-slide" key={i}>
                      <div className="preview-slide-index">第 {i + 1} 页</div>
                      <strong>{slide.title}</strong>
                      {slide.lines.map((line, j) => (
                        <p key={j}>{line}</p>
                      ))}
                    </div>
                  ))}
                  {data.truncated && <div className="preview-more">仅显示前 {data.slides?.length || 0} 页，完整内容请下载。</div>}
                  <div className="preview-edit-wrap">
                    {saveMsg && <div className="preview-edit-msg" role="status">{saveMsg}</div>}
                    {!editOpen && !aiOpen && (
                      <div className="preview-edit-actions">
                        <button type="button" className="btn" onClick={() => { setEditOpen(true); setSaveErr(null); }}>
                          <Icon name="penLine" size={13} /> 编辑本页文本
                        </button>
                        <button type="button" className="btn" onClick={() => { setAiOpen(true); setAiErr(null); }}>
                          <Icon name="penLine" size={13} /> AI 改写本页
                        </button>
                      </div>
                    )}
                    {aiOpen && (
                      <form className="preview-edit" onSubmit={handleAiRewrite}>
                        <div className="preview-edit-row">
                          <label>
                            页码
                            <input
                              type="number" min={1} max={data.slide_count || undefined}
                              value={slideIdx} onChange={(e) => setSlideIdx(e.target.value)}
                              aria-label="幻灯片页码" required
                            />
                          </label>
                          <label className="wide">
                            改写要求
                            <input
                              type="text" value={aiInstruction}
                              onChange={(e) => setAiInstruction(e.target.value)}
                              placeholder="精简表达、突出结论与关键数据" aria-label="改写要求"
                            />
                          </label>
                        </div>
                        {aiErr && <div className="preview-edit-err" role="alert">{aiErr}</div>}
                        <div className="preview-edit-actions">
                          <button type="submit" className="btn primary" disabled={aiSaving}>
                            {aiSaving ? "AI 改写中…" : "AI 改写并保存新版本"}
                          </button>
                          <button type="button" className="btn" disabled={aiSaving} onClick={() => setAiOpen(false)}>取消</button>
                        </div>
                      </form>
                    )}
                    {editOpen && (
                      <form className="preview-edit" onSubmit={handleSaveSlideEdit}>
                        <div className="preview-edit-row">
                          <label>
                            页码
                            <input
                              type="number" min={1} max={data.slide_count || undefined}
                              value={slideIdx} onChange={(e) => setSlideIdx(e.target.value)}
                              aria-label="幻灯片页码" required
                            />
                          </label>
                          <label>
                            查找
                            <input
                              type="text" value={findText} onChange={(e) => setFindText(e.target.value)}
                              placeholder="例如：旧标题" aria-label="查找文本"
                            />
                          </label>
                          <label>
                            替换为
                            <input
                              type="text" value={replaceText} onChange={(e) => setReplaceText(e.target.value)}
                              placeholder="留空表示删除" aria-label="替换文本"
                            />
                          </label>
                        </div>
                        {saveErr && <div className="preview-edit-err" role="alert">{saveErr}</div>}
                        <div className="preview-edit-actions">
                          <button type="submit" className="btn primary" disabled={saving}>
                            {saving ? "保存中…" : "保存为新版本"}
                          </button>
                          <button type="button" className="btn" disabled={saving} onClick={() => setEditOpen(false)}>取消</button>
                        </div>
                      </form>
                    )}
                  </div>
                </div>
              )}

              {data.kind === "unsupported" && (
                <div className="preview-state">
                  <Icon name="book" size={26} />
                  <strong>该格式暂不支持在线预览</strong>
                  <span>下载后用本地应用打开即可。</span>
                  {downloadUrl && (
                    <a className="btn primary" href={downloadUrl} download={activeName}>
                      下载文件
                    </a>
                  )}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </div>
  );
}
