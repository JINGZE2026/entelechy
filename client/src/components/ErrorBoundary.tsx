import React from "react";
import * as api from "../api";
import { t } from "../i18n/strings";

interface Props {
  children: React.ReactNode;
}

interface State {
  error: Error | null;
}

/**
 * Top-level render guard: keeps a component crash from turning the whole
 * desktop window blank. Local data and running tasks live in the backend, so
 * reloading or retrying the render is safe.
 */
export default class ErrorBoundary extends React.Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    console.error("[ErrorBoundary]", error, info.componentStack);
    // Privacy-gated: only send the sanitised crash record after explicit opt-in.
    api.getTelemetrySettings()
      .then((settings) => {
        if (!settings.enabled) return;
        return api.reportTelemetryCrash({
          error_type: error.name || "Error",
          message: error.message || String(error),
          stack: error.stack || info.componentStack || "",
          source: "frontend",
          component: "ErrorBoundary",
        });
      })
      .catch(() => {});
  }

  private retry = () => {
    this.setState({ error: null });
  };

  private reload = () => {
    window.location.reload();
  };

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    return (
      <div className="error-boundary" role="alert">
        <div className="error-boundary__card">
          <div className="error-boundary__brand">
            <span className="error-boundary__mark">
              <img src="/logo-mark-transparent.png" alt="" aria-hidden />
            </span>
            <div>
              <div className="error-boundary__eyebrow">ENTELECHY</div>
              <div className="error-boundary__title">{t("error.title")}</div>
            </div>
          </div>
          <div className="error-boundary__desc">{t("error.desc")}</div>
          <pre className="error-boundary__detail">{error.message || String(error)}</pre>
          <div className="error-boundary__actions">
            <button type="button" className="chip chip--primary" onClick={this.retry}>
              {t("error.retry")}
            </button>
            <button type="button" className="chip" onClick={this.reload}>
              {t("error.reload")}
            </button>
          </div>
        </div>
      </div>
    );
  }
}
