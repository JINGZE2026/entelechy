import type { ReactNode } from "react";
import { Icon } from "../lib/icons";
import { t } from "../i18n/strings";

type PanelShellProps = {
  className?: string;
  icon?: string;
  title: string;
  subtitle?: string;
  badge?: number;
  extra?: ReactNode;
  leading?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
};

/** Shared full-height panel shell: header title/subtitle/badge plus actions. */
export default function PanelShell({
  className,
  icon,
  title,
  subtitle,
  badge,
  extra,
  leading,
  actions,
  children,
}: PanelShellProps) {
  return (
    <div className={`panel${className ? ` ${className}` : ""}`}>
      <div className="panel-head">
        {leading}
        <div className="panel-title">
          {icon && <Icon name={icon} />} {title}
          {subtitle && <span className="panel-sub">{subtitle}</span>}
          {badge != null && <span className="auto-count">{badge}</span>}
          {extra}
        </div>
        <div className="panel-head-spacer" />
        {actions}
      </div>
      {children}
    </div>
  );
}

type PanelStateProps = {
  kind: "loading" | "error" | "empty";
  title: string;
  hint?: string;
  onRetry?: () => void;
};

/** Shared loading / error / empty state row with optional retry action. */
export function PanelState({ kind, title, hint, onRetry }: PanelStateProps) {
  const icon = kind === "error" ? "alert" : kind === "loading" ? "refresh" : "layers";
  return (
    <div className={`panel-state panel-state--${kind}`} role={kind === "error" ? "alert" : "status"}>
      <span className="panel-state__icon">
        <Icon name={icon} size={18} className={kind === "loading" ? "spin" : ""} />
      </span>
      <div className="panel-state__copy">
        <strong>{title}</strong>
        {hint && <p>{hint}</p>}
      </div>
      {kind === "error" && onRetry && (
        <button type="button" className="btn" onClick={onRetry}>
          {t("panel.retry")}
        </button>
      )}
    </div>
  );
}
