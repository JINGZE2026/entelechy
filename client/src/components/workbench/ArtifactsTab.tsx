import { useCallback, useEffect, useState } from "react";
import * as api from "../../api";
import { getApiBase } from "../../api";
import { Icon } from "../../lib/icons";
import { copy } from "../../lib/util";
import ArtifactPreview from "../ArtifactPreview";

function assetUrl(uri?: string): string {
  if (!uri) return "";
  return uri.startsWith("http") ? uri : `${getApiBase()}${uri.startsWith("/") ? uri : `/${uri}`}`;
}

function fmtSize(n?: number): string {
  if (!n) return "—";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

function fmtWhen(ts?: number): string {
  if (!ts) return "—";
  const ms = ts > 1e12 ? ts : ts * 1000;
  const d = new Date(ms);
  return Number.isNaN(d.getTime()) ? "—" : d.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function kindIcon(kind?: string): string {
  const k = (kind || "").toLowerCase();
  if (k.includes("ppt") || k.includes("slide")) return "layers";
  if (k.includes("sheet") || k.includes("xls") || k.includes("table")) return "chart";
  if (k.includes("image")) return "image";
  if (k.includes("code")) return "code";
  return "book";
}

export default function ArtifactsTab({
  toast,
  onQuoteToChat,
}: {
  toast: (msg: string, kind?: "ok" | "err" | "info") => void;
  onQuoteToChat?: (text: string) => void;
}) {
  const [items, setItems] = useState<api.ArtifactInfo[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [previewName, setPreviewName] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.listArtifacts(30);
      setItems(res.artifacts || []);
    } catch (err: any) {
      setError(String(err?.message || err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const quoteArtifact = (a: api.ArtifactInfo) => {
    const name = a.version?.name || a.name || a.title;
    onQuoteToChat?.(`请基于产物「${a.title}」（${name}）继续处理：`);
    toast("已引用到对话输入框", "ok");
  };

  const copyName = async (a: api.ArtifactInfo) => {
    const value = a.version?.uri || a.version?.name || a.name || a.title;
    const ok = await copy(value);
    toast(ok ? "已复制产物路径" : "复制失败", ok ? "ok" : "err");
  };

  return (
    <div className="wbp">
      <div className="wbp-head">
        <div className="wbp-head__title">
          <Icon name="layers" size={14} />
          <span>产物</span>
          <span className="wbp-count">{items.length}</span>
        </div>
        <button type="button" className="wbp-iconbtn" onClick={() => void load()} disabled={loading} title="刷新产物" aria-label="刷新产物">
          <Icon name="refresh" size={13} className={loading ? "spin" : ""} />
        </button>
      </div>

      {loading && <div className="wbp-state"><span className="spin" /> 正在读取产物…</div>}
      {!loading && error && (
        <div className="wbp-state wbp-state--error">
          <Icon name="alert" size={20} />
          <strong>产物加载失败</strong>
          <p>{error}</p>
          <button type="button" className="btn" onClick={() => void load()}>重试</button>
        </div>
      )}
      {!loading && !error && items.length === 0 && (
        <div className="wbp-state">
          <span className="wb-empty__ic"><Icon name="layers" size={20} /></span>
          <strong>还没有产物</strong>
          <p>任务生成的文档、表格、网页与代码会收集在这里，可直接预览、引用回对话或下载。</p>
        </div>
      )}
      {!loading && !error && items.length > 0 && (
        <div className="artifact-list">
          {items.map((a) => {
            const v = a.version;
            const name = v?.name || a.name || a.title;
            const href = assetUrl(v?.uri || a.uri);
            return (
              <div className="artifact-card" key={a.artifact_id}>
                <div className="artifact-card__main">
                  <span className="artifact-card__ic"><Icon name={kindIcon(a.kind)} size={16} /></span>
                  <div className="artifact-card__info">
                    <strong title={a.title}>{a.title}</strong>
                    <span>{a.kind} · v{a.latest_version || v?.version || 1} · {fmtSize(v?.size || a.size)} · {fmtWhen(a.updated_at)}</span>
                    <code title={name}>{name}</code>
                  </div>
                </div>
                <div className="artifact-card__actions">
                  <button type="button" className="chip" onClick={() => setPreviewName(name)}>
                    <Icon name="eye" size={12} /> 预览
                  </button>
                  <button type="button" className="chip" onClick={() => quoteArtifact(a)}>
                    <Icon name="message" size={12} /> 引用
                  </button>
                  <button type="button" className="chip" onClick={() => void copyName(a)} title="复制路径">
                    <Icon name="copy" size={12} />
                  </button>
                  {href && (
                    <a className="chip" href={href} download={name} target="_blank" rel="noreferrer" title="下载">
                      <Icon name="download" size={12} />
                    </a>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {previewName && <ArtifactPreview name={previewName} onClose={() => setPreviewName(null)} />}
    </div>
  );
}
