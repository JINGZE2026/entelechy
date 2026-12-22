import type { SessionItem } from "../types";
import { localeTag } from "../i18n/strings";

// Parse a backend timestamp into a Date, tolerating legacy naive-UTC strings.
// Older builds stored `datetime.utcnow().isoformat()` WITHOUT a timezone suffix
// (e.g. "2026-08-14T14:49:00.123456"); `new Date()` would parse that as LOCAL
// time and render everything 8h early (Beijing). Treating suffix-less values
// as UTC fixes both display (fmtTime) and day bucketing (groupSessions).
export function parseTs(ts?: string): Date | null {
  if (!ts) return null;
  let t = ts;
  if (t.includes("T") && !/[zZ]$/.test(t) && !/[+-]\d{2}:?\d{2}$/.test(t)) {
    t = t + "Z";
  }
  const d = new Date(t);
  return isNaN(d.getTime()) ? null : d;
}

export function fmtTime(ts?: string): string {
  const d = parseTs(ts);
  if (!d) return ts || "";
  return d.toLocaleTimeString(localeTag(), { hour: "2-digit", minute: "2-digit" });
}

export function groupSessions(sessions: SessionItem[]): { label: string; items: SessionItem[] }[] {
  const now = new Date();
  const startOfDay = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const today = startOfDay(now);
  const yest = today - 86400000;
  const week = today - 7 * 86400000;

  const buckets: Record<string, SessionItem[]> = { 今天: [], 昨天: [], 本周: [], 更早: [] };
  for (const s of sessions) {
    const parsed = parseTs(s.updated_at);
    const t = parsed ? startOfDay(parsed) : -Infinity;
    if (t >= today) buckets["今天"].push(s);
    else if (t >= yest) buckets["昨天"].push(s);
    else if (t >= week) buckets["本周"].push(s);
    else buckets["更早"].push(s);
  }
  return Object.entries(buckets)
    .filter(([, v]) => v.length > 0)
    .map(([label, items]) => ({ label, items }));
}

export function fmtTokens(n: number): string {
  if (n >= 1_000_000) return (n / 1_000_000).toFixed(2) + "M";
  if (n >= 1_000) return (n / 1_000).toFixed(1) + "k";
  return String(n);
}

export function fmtMoney(usd: number): string {
  if (usd === 0) return "$0";
  if (usd < 0.01) return "<$0.01";
  return "$" + usd.toFixed(usd < 1 ? 3 : 2);
}

export async function copy(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    try {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
      return true;
    } catch {
      return false;
    }
  }
}
