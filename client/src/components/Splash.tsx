import { t } from "../i18n/strings";

export default function Splash({ status }: { status: string }) {
  return (
    <div className="splash">
      <img src="/logo-splash.png" alt="" className="splash-logo logo-img" aria-hidden />
      <div className="splash-title">Entelechy</div>
      <div className="splash-subtitle">{t("splash.subtitle")}</div>
      <div className="splash-spinner" aria-hidden />
      <div className="splash-status">{status}</div>
      <div className="splash-hint">{t("splash.starting")}</div>
    </div>
  );
}
