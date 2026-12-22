import { useEffect, useRef, useState } from "react";
import { Icon } from "../lib/icons";
import { useFocusTrap } from "../lib/focus";
import { t, tf, useLocale } from "../i18n/strings";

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
  useLocale();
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
        aria-label={t("outline.title")}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="preview-head">
          <div className="preview-title-wrap">
            <span className="preview-title-icon"><Icon name="search" size={17} /></span>
            <div>
              <div className="preview-title">{t("outline.title")}</div>
              <div className="preview-subtitle">{t("outline.subtitle")}</div>
            </div>
          </div>
          <div className="preview-actions">
            <button type="button" className="btn-ghost" onClick={onCancel} disabled={loading} aria-label={t("outline.close")}>
              <Icon name="x" size={18} />
            </button>
          </div>
        </div>
        <div className="preview-body outline-body">
          <div className="outline-topic">
            <span>{t("outline.topic")}</span>
            <strong>{topic}</strong>
          </div>
          {loading ? (
            <div className="preview-state"><span className="spin" /> {t("app.research.planning")}</div>
          ) : (
            <>
              <label className="outline-label" htmlFor="research-outline-facets">
                {t("outline.facetsLabel")}
              </label>
              <textarea
                id="research-outline-facets"
                className="outline-textarea"
                value={text}
                onChange={(e) => setText(e.target.value)}
                rows={6}
                placeholder={t("app.research.defaultFacets")}
                aria-label={t("outline.facetsAria")}
              />
              <div className="outline-hint">{tf("outline.countHint", { count: facets.length })}</div>
            </>
          )}
          {error && <div className="preview-edit-err" role="alert">{error}</div>}
          <div className="preview-edit-actions outline-actions">
            <button type="button" className="btn" onClick={onReplan} disabled={loading}>
              <Icon name="refresh" size={13} /> {t("outline.replan")}
            </button>
            <button type="button" className="btn" onClick={onCancel} disabled={loading}>{t("outline.cancel")}</button>
            <button
              type="button"
              className="btn primary"
              disabled={loading || facets.length === 0}
              onClick={() => onConfirm(facets)}
            >
              {t("outline.confirm")}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
