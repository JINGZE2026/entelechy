import { localeTag, t, tf } from "../../i18n/strings";

export type BrandChannel = "ilink" | "wecom" | "feishu" | "dingtalk" | "qq";

/** Brand marks are intentionally separate from the app's utility icon set. */
export function BrandLogo({ channel, size = 22 }: { channel: BrandChannel; size?: number }) {
  const common = { width: size, height: size, viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", strokeWidth: 1.8, strokeLinecap: "round" as const, strokeLinejoin: "round" as const, "aria-hidden": true };
  if (channel === "ilink") return <svg {...common}><path d="M8.5 16.8c-2.8 0-5-2-5-4.5s2.2-4.5 5-4.5c.8-2 2.8-3.3 5.1-3.3 3 0 5.4 2.1 5.4 4.8 1.1.5 1.8 1.5 1.8 2.7 0 1.7-1.5 3.1-3.4 3.1H12" /><circle cx="9" cy="11.8" r=".8" fill="currentColor" stroke="none" /><circle cx="14.8" cy="11.8" r=".8" fill="currentColor" stroke="none" /></svg>;
  if (channel === "wecom") return <svg {...common}><path d="M4.2 7.2A3.2 3.2 0 0 1 7.4 4h9.2a3.2 3.2 0 0 1 3.2 3.2v5.4a3.2 3.2 0 0 1-3.2 3.2h-4.8l-3.8 3v-3H7.4a3.2 3.2 0 0 1-3.2-3.2z" /><path d="M8 9.8h.01M12 9.8h.01M16 9.8h.01" strokeWidth="2.5" /></svg>;
  if (channel === "feishu") return <svg {...common}><path d="m4 5 7.1 1.2 8.9-2.1-4.4 7.1 4.2 6.1-7.8-3.2L7.2 20l1.3-7.2z" fill="currentColor" stroke="none" /><path d="m4 5 4.5 7.8 3.3 1.3" stroke="rgba(255,255,255,.75)" /></svg>;
  if (channel === "dingtalk") return <svg {...common}><path d="M4.1 5.7c3.8 1.8 7.4 2.8 10.6 3.1-1.6.8-2.8 1.6-3.7 2.5 2.4.2 4.7-.2 6.9-1.2-1.2 2.7-3.5 4.9-6.9 6.6l-2.1-2.3.4 4.2-3.1-2.8 1.3-2.8C5.8 12.2 4.6 9.8 4.1 5.7Z" fill="currentColor" stroke="none" /></svg>;
  return <svg {...common}><circle cx="11" cy="11" r="6.8" /><path d="m15.8 15.8 4.1 4.1M8.5 8.5c1.4-1.2 3.5-1.2 4.9 0" /></svg>;
}

export const QR_TTL_MS = 5 * 60 * 1000;

export function fmtAgo(ts: number): string {
  if (!ts) return "";
  const s = Math.max(0, Math.floor(Date.now() / 1000 - ts));
  if (s < 60) return t("auto.ago.justNow");
  if (s < 3600) return tf("auto.ago.minutes", { n: Math.floor(s / 60) });
  if (s < 86400) return tf("auto.ago.hours", { n: Math.floor(s / 3600) });
  return tf("auto.ago.days", { n: Math.floor(s / 86400) });
}

export function fmtClock(ts: number): string {
  if (!ts) return "";
  try {
    return new Date(ts * 1000).toLocaleTimeString(localeTag(), { hour: "2-digit", minute: "2-digit" });
  } catch {
    return "";
  }
}

export interface QrState {
  qrcode: string;
  dataUri: string;
  status: string; // pending | wait | scaned | confirmed | expired
  startedAt: number;
}
