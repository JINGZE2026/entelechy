import { useEffect, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import { useFocusTrap } from "../lib/focus";

interface Props {
  topic: string;
  initialFacets: string;
  loading: boolean;
  error?: string | null;
  onReplan: () => void;
  onCancel: () => void;
  onConfirm: (facets: string[]) => void;
}

export default function ResearchOutlineModal({
  topic,
  initialFacets,
  loading,
  error,
  onReplan,
  onCancel,
  onConfirm,
}: Props) {
  const [text, setText] = useState(initialFacets);
  const panelRef = useRef<HTMLDivElement>(null);
  useFocusTrap(panelRef);

  useEffect(() => {
    setText(initialFacets);
  }, [initialFacets]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !loading) onCancel();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [loading, onCancel]);

  const facets = text.split("\n").map((line) => line.trim()).filter(Boolean);

  return (
    <div className="preview-overlay" onClick={() => { if (!loading) onCancel(); }}>
      <div
        className="preview-panel outline-panel"
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-label="确认研究提纲"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="preview-head">
          <div className="preview-title-wrap">
            <span className="preview-title-icon"><Icon name="search" size={17} /></span>
            <div>
              <div className="preview-title">确认研究提纲</div>
              <div className="preview-subtitle">可编辑研究角度后再开始深度研究</div>
            </div>
          </div>
          <div className="preview-actions">
            <button type="button" className="btn-ghost" onClick={onCancel} disabled={loading} aria-label="关闭研究提纲">
              <Icon name="x" size={18} />
            </button>
          </div>
        </div>
        <div className="preview-body outline-body">
          <div className="outline-topic">
            <span>研究主题</span>
            <strong>{topic}</strong>
          </div>
          {loading ? (
            <div className="preview-state"><span className="spin" /> 正在拆解研究角度…</div>
          ) : (
            <>
              <label className="outline-label" htmlFor="research-outline-facets">
                研究角度（每行一个，建议 3–5 个）
              </label>
              <textarea
                id="research-outline-facets"
                className="outline-textarea"
                value={text}
                onChange={(e) => setText(e.target.value)}
                rows={6}
                placeholder={"现状与核心数据\n关键驱动与成因\n风险挑战与趋势判断"}
                aria-label="研究角度列表"
              />
              <div className="outline-hint">共 {facets.length} 个角度；每个角度会独立检索、交叉核验并标注来源可信度。</div>
            </>
          )}
          {error && <div className="preview-edit-err" role="alert">{error}</div>}
          <div className="preview-edit-actions outline-actions">
            <button type="button" className="btn" onClick={onReplan} disabled={loading}>
              <Icon name="refresh" size={13} /> 重新拆解
            </button>
            <button type="button" className="btn" onClick={onCancel} disabled={loading}>取消</button>
            <button
              type="button"
              className="btn primary"
              disabled={loading || facets.length === 0}
              onClick={() => onConfirm(facets)}
            >
              开始研究
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
