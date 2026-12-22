import { useState } from "react";
import { Icon } from "../lib/icons";
import * as api from "../api";
import ArtifactPreview from "./ArtifactPreview";

interface Props {
  name: string;
  args?: Record<string, unknown> | null;
  result?: string | null;
  status: "run" | "ok" | "err";
}

function parseResult(result?: string | null): Record<string, any> | null {
  if (!result) return null;
  try {
    const j = JSON.parse(result);
    return j && typeof j === "object" ? (j as Record<string, any>) : null;
  } catch {
    return null;
  }
}

const FILE_TYPES: Record<string, { icon: string; label: string; color: string }> = {
  pptx: { icon: "chart", label: "PowerPoint", color: "#D24726" },
  docx: { icon: "file", label: "Word 文档", color: "#2B579A" },
  xlsx: { icon: "grid", label: "Excel 表格", color: "#217346" },
  html: { icon: "globe", label: "HTML 网页", color: "#E34F26" },
  csv: { icon: "grid", label: "CSV 数据", color: "#217346" },
  png: { icon: "image", label: "图表", color: "#8B5CF6" },
};

function getFileType(filename: string) {
  const ext = filename.split(".").pop()?.toLowerCase() || "";
  return FILE_TYPES[ext] || { icon: "file", label: ext.toUpperCase(), color: "#6B7280" };
}

export default function DocumentToolCard({ name, args, result, status }: Props) {
  const [open, setOpen] = useState(true);
  const [previewName, setPreviewName] = useState<string | null>(null);
  const [artifact, setArtifact] = useState<api.ArtifactInfo | null>(null);
  const [editOpen, setEditOpen] = useState(false);
  const [editIndex, setEditIndex] = useState("1");
  const [editFind, setEditFind] = useState("");
  const [editText, setEditText] = useState("");
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const data = parseResult(result);
  const running = status === "run";
  const ok = data?.success !== false && status === "ok";

  // Determine file type and URL
  const filename = data?.filename || data?.path?.split("/").pop() || "";
  const ext = filename.split(".").pop()?.toLowerCase() || "";
  const previewable = [
    "pptx", "docx", "xlsx", "html", "htm", "csv", "tsv",
    "pdf", "png", "jpg", "jpeg", "webp", "gif", "svg",
  ].includes(ext);
  const editable = ["pptx", "docx"].includes(ext);
  const activeName = artifact?.version?.name || filename;
  const activeUrl = artifact?.version?.uri
    ? `${api.getApiBase()}${artifact.version.uri}`
    : data?.url
      ? `${api.getApiBase()}${data.url}`
      : "";
  const fileType = getFileType(filename);

  // Title for the card
  const toolTitles: Record<string, string> = {
    make_pptx: "生成 PPT",
    make_docx: "生成 Word 文档",
    make_xlsx: "生成 Excel 表格",
    make_html: "生成 HTML 网页",
    run_python_analysis: "Python 数据分析",
    run_stata_analysis: "Stata 数据分析",
  };
  const title = toolTitles[name] || name;

  const titleArg = String(data?.title || args?.title || "");

  const ensureArtifact = async (): Promise<api.ArtifactInfo | null> => {
    if (artifact) return artifact;
    try {
      const info = await api.adoptArtifact(activeName);
      setArtifact(info);
      return info;
    } catch (err: any) {
      setActionError(`无法创建产物记录：${String(err?.message || err)}`);
      return null;
    }
  };

  const openEdit = async () => {
    setActionError(null);
    setStatusMsg(null);
    const info = await ensureArtifact();
    if (!info) return;
    setEditOpen(true);
  };

  const submitEdit = async () => {
    const info = await ensureArtifact();
    if (!info) return;
    const index = Number(editIndex);
    if (!Number.isFinite(index) || index < 1) {
      setActionError("请输入有效的序号（从 1 开始）");
      return;
    }
    setBusy(true);
    setActionError(null);
    setStatusMsg(null);
    try {
      const payload =
        ext === "docx"
          ? { operation: "replace_paragraph", paragraph_index: index, text: editText }
          : { operation: "replace_slide_text", slide_index: index, find: editFind, replace: editText };
      const updated = await api.editArtifact(info.artifact_id, payload);
      setArtifact(updated);
      setEditOpen(false);
      setPreviewName(updated.version.name);
      setStatusMsg(`已生成新版本 v${updated.latest_version}（${updated.version.name}）`);
    } catch (err: any) {
      setActionError(`修改失败：${String(err?.message || err)}`);
    } finally {
      setBusy(false);
    }
  };

  const doExport = async () => {
    setActionError(null);
    setStatusMsg(null);
    const info = await ensureArtifact();
    if (!info) return;
    setBusy(true);
    try {
      const res = await api.exportArtifact(info.artifact_id, {});
      setStatusMsg(`已导出到：${res.path}`);
    } catch (err: any) {
      setActionError(`导出失败：${String(err?.message || err)}`);
    } finally {
      setBusy(false);
    }
  };

  const doHandoff = async () => {
    setActionError(null);
    setStatusMsg(null);
    const info = await ensureArtifact();
    if (!info) return;
    setBusy(true);
    try {
      const res = await api.handoffArtifact(info.artifact_id, false);
      if (res.ok) setStatusMsg(`已交给外部编辑器打开：${res.path || ""}`);
      else setActionError(`外部打开失败：${res.error || "未知错误"}`);
    } catch (err: any) {
      setActionError(`外部打开失败：${String(err?.message || err)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className={`tool doc-card${open ? " open" : ""}`}>
      <button type="button" className="tool__head" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <span className="tool__ic" style={{ color: fileType.color }}>
          <Icon name={fileType.icon as any} size={14} />
        </span>
        <span className="tool__name">{title}</span>
        {titleArg && <span className="tool__arg" title={titleArg}>{titleArg}</span>}
        <span className={`tool__status ${running ? "run" : ok ? "ok" : "err"}`}>
          {running ? (
            <>
              <span className="spin" /> 生成中…
            </>
          ) : ok ? (
            <>完成</>
          ) : (
            <>失败</>
          )}
        </span>
        <span className="tool__caret"><Icon name="chevronRight" size={13} /></span>
      </button>

      {(open || running) && (
        <div className="tool__body">
          {!ok && data?.error && <div className="doc-card-err">⚠ {data.error}</div>}

          {ok && activeUrl && filename && (
            <div className="doc-card-file">
              <div
                className="doc-card-file-icon"
                style={{ backgroundColor: `${fileType.color}15`, color: fileType.color }}
              >
                <Icon name={fileType.icon as any} size={24} />
              </div>
              <div className="doc-card-file-info">
                <div className="doc-card-file-name">{activeName}</div>
                <div className="doc-card-file-meta">
                  {fileType.label}
                  {artifact?.latest_version && artifact.latest_version > 1 ? ` · v${artifact.latest_version}` : ""}
                  {data?.slide_count ? ` · ${data.slide_count} 页` : ""}
                  {data?.paragraph_count ? ` · ${data.paragraph_count} 段落` : ""}
                  {data?.row_count ? ` · ${data.row_count} 行` : ""}
                </div>
              </div>
              {previewable && (
                <button type="button"
                  className="doc-card-preview"
                  onClick={() => setPreviewName(activeName)}
                  title="不下载，直接看内容"
                >
                  <Icon name="eye" size={14} />
                  预览
                </button>
              )}
              {editable && (
                <button type="button"
                  className="doc-card-preview"
                  onClick={() => void openEdit()}
                  disabled={busy}
                  title="只修改一个段落/幻灯片并生成新版本"
                >
                  <Icon name="sliders" size={14} />
                  修改
                </button>
              )}
              {editable && (
                <button type="button"
                  className="doc-card-preview"
                  onClick={() => void doExport()}
                  disabled={busy}
                  title="导出当前版本到本地"
                >
                  <Icon name="download" size={14} />
                  导出
                </button>
              )}
              {editable && (
                <button type="button"
                  className="doc-card-preview"
                  onClick={() => void doHandoff()}
                  disabled={busy}
                  title="复杂编辑交给外部应用"
                >
                  <Icon name="externalLink" size={14} />
                  外部打开
                </button>
              )}
              <a
                className="doc-card-dl"
                href={activeUrl}
                target="_blank"
                rel="noreferrer"
                download={activeName}
              >
                <Icon name="download" size={14} />
                下载
              </a>
            </div>
          )}

          {editOpen && (
            <div
              style={{
                marginTop: 10,
                padding: 12,
                border: "1px solid var(--border)",
                borderRadius: 10,
                background: "var(--surface-2)",
                display: "grid",
                gap: 8,
              }}
            >
              <div style={{ fontSize: 12, fontWeight: 650, color: "var(--text-2)" }}>
                局部修改（生成新版本，不覆盖旧版本）
              </div>
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                <input
                  type="number"
                  min={1}
                  value={editIndex}
                  onChange={(e) => setEditIndex(e.target.value)}
                  style={{ width: 80 }}
                  title={ext === "docx" ? "段落序号（1 基）" : "幻灯片页码（1 基）"}
                />
                <span style={{ fontSize: 12, color: "var(--text-3)" }}>
                  {ext === "docx" ? "段落序号（从 1 开始）" : "幻灯片页码（从 1 开始）"}
                </span>
              </div>
              {ext === "pptx" && (
                <input
                  type="text"
                  value={editFind}
                  onChange={(e) => setEditFind(e.target.value)}
                  placeholder="要查找的文本（例如：15%）"
                />
              )}
              <textarea
                rows={ext === "docx" ? 3 : 2}
                value={editText}
                onChange={(e) => setEditText(e.target.value)}
                placeholder={ext === "docx" ? "该段落的新文本" : "替换为（留空表示删除）"}
              />
              <div style={{ display: "flex", gap: 8 }}>
                <button type="button" className="chip chip--primary" onClick={() => void submitEdit()} disabled={busy}>
                  {busy ? "保存中…" : "保存为新版本"}
                </button>
                <button type="button" className="chip" onClick={() => setEditOpen(false)} disabled={busy}>
                  取消
                </button>
              </div>
            </div>
          )}

          {actionError && <div className="doc-card-err" style={{ marginTop: 8 }}>⚠ {actionError}</div>}
          {statusMsg && (
            <div style={{ marginTop: 8, fontSize: 12, color: "var(--text-2)", wordBreak: "break-all" }}>
              {statusMsg}
            </div>
          )}

          {ok && data?.message && !activeUrl && (
            <div className="kv-block kv-block--compact">
              <div className="kv-block__t">结果</div>
              <pre>{data.message}</pre>
            </div>
          )}
        </div>
      )}

      {previewName && <ArtifactPreview name={previewName} onClose={() => setPreviewName(null)} />}
    </div>
  );
}
