import type { ReactNode } from "react";
import { t, useLocale } from "../../i18n/strings";

type Props = {
  badge: ReactNode;
  badgeClass?: string;
  dataUri?: string;
  alt: string;
  status: string;
  statusText: string;
  ttlText: string;
  onCancel: () => void;
};

/** QR scan-bind card shared by WeChat iLink and WeCom bot flows. */
export default function GatewayQrCard({
  badge,
  badgeClass,
  dataUri,
  alt,
  status,
  statusText,
  ttlText,
  onCancel,
}: Props) {
  useLocale();
  return (
    <div className="gw-qr-box">
      <span className={`gw-qr-badge${badgeClass ? ` ${badgeClass}` : ""}`}>{badge}</span>
      {dataUri ? (
        <img className="gw-qr-img" src={dataUri} alt={alt} />
      ) : (
        <div className="muted">{t("gw.qr.rendering")}</div>
      )}
      <div className="gw-qr-status">
        <span className={`gw-qr-dot ${status === "scaned" ? "scaned" : ""}`} />
        {statusText}
      </div>
      <div className="gw-qr-foot">
        <span className="gw-qr-ttl">{ttlText}</span>
        <button type="button" className="btn" onClick={onCancel}>
          {t("gw.qr.cancel")}
        </button>
      </div>
    </div>
  );
}
