import { useCallback, useRef } from "react";
import { Icon } from "../lib/icons";
import { useEscape, useFocusTrap } from "../lib/focus";
import { t } from "../i18n/strings";

interface Props {
  open: boolean;
  title: string;
  description: string;
  confirmLabel: string;
  cancelLabel?: string;
  tone?: "danger" | "default";
  onConfirm: () => void;
  onCancel: () => void;
}

/** Shared modal confirmation: Esc, backdrop click and focus trap included. */
export default function ConfirmDialog({
  open,
  title,
  description,
  confirmLabel,
  cancelLabel,
  tone = "default",
  onConfirm,
  onCancel,
}: Props) {
  const ref = useRef<HTMLDivElement>(null);
  const close = useCallback(() => onCancel(), [onCancel]);
  useEscape(open, close);
  useFocusTrap(ref, open);
  if (!open) return null;
  return (
    <div className="confirm-backdrop" onClick={close}>
      <div
        className="confirm-dialog"
        ref={ref}
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="confirm-dialog-title"
        aria-describedby="confirm-dialog-desc"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="confirm-dialog__head">
          <span className={`confirm-dialog__icon${tone === "danger" ? " is-danger" : ""}`} aria-hidden="true">
            <Icon name={tone === "danger" ? "shieldAlert" : "alert"} size={17} />
          </span>
          <strong id="confirm-dialog-title">{title}</strong>
        </div>
        <p className="confirm-dialog__desc" id="confirm-dialog-desc">{description}</p>
        <div className="confirm-dialog__foot">
          <button type="button" className="btn" onClick={close}>{cancelLabel || t("dialog.cancel")}</button>
          <button type="button" className={`btn${tone === "danger" ? " danger" : " primary"}`} onClick={onConfirm}>
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
