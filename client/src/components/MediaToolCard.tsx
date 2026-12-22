import { useState } from "react";
import { Icon } from "../lib/icons";
import { getApiBase } from "../api";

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

export default function MediaToolCard({ name, args, result, status }: Props) {
  const [open, setOpen] = useState(true);
  const isVideo = name.includes("video");
  const data = parseResult(result);
  const running = status === "run";
  const ok = data?.ok !== false;
  const url = data?.url ? `${getApiBase()}${data.url}` : "";
  const prompt = String(data?.prompt || args?.prompt || "");

  return (
    <div className={`tool media-card${open ? " open" : ""}`}>
      <button type="button" className="tool__head" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <span className="tool__ic"><Icon name={isVideo ? "video" : "cube"} size={14} /></span>
        <span className="tool__name">{isVideo ? "生成视频" : "生成 3D 模型"}</span>
        {prompt && <span className="tool__arg" title={prompt}>{prompt}</span>}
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
          {!ok && data?.message && <div className="media-card-err">⚠ {data.message}</div>}

          {ok && isVideo && url && (
            <div className="media-card-video">
              <video src={url} controls preload="metadata" style={{ width: "100%", borderRadius: 10 }} />
              <a className="media-card-dl" href={url} target="_blank" rel="noreferrer">
                <Icon name="download" size={12} /> 下载 MP4
              </a>
            </div>
          )}

          {ok && !isVideo && url && (
            <div className="media-card-3d">
              <div className="media-card-3d-ic"><Icon name="cube" size={22} /></div>
              <div>
                <div className="media-card-3d-title">GLB 模型已生成</div>
                <div className="media-card-3d-sub">{data?.backend || "offline"} · 可下载后用三维查看器打开</div>
              </div>
              <a className="media-card-dl" href={url} target="_blank" rel="noreferrer">
                <Icon name="download" size={12} /> 下载 GLB
              </a>
            </div>
          )}

          {ok && data?.message && !url && (
            <div className="kv-block kv-block--compact">
              <div className="kv-block__t">结果</div>
              <pre>{data.message}</pre>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
