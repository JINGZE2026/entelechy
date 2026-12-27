// Entelechy icon system — 纸面工坊 (v0.9.39)
// 24×24 master grid · round cap + round join · ink = currentColor.
// 56 canonical icons in 7 groups (8 each) + legacy aliases so existing call sites keep working.
// Status colour is never painted on the glyph; it lives on 6px dots / badges next to the icon.
import React from "react";

type P = { size?: number; className?: string; [k: string]: any };

const Dot = ({ cx, cy, r = 0.95 }: { cx: number; cy: number; r?: number }) => (
  <circle cx={cx} cy={cy} r={r} fill="currentColor" stroke="none" />
);

/** Canonical 56-icon set. Keys follow the Ardot sheet (camelCase). */
export const icons: Record<string, React.ReactNode> = {
  // ── A · 导航与工作区 ─────────────────────────────────────────────
  newTask: (
    <>
      <circle cx="12" cy="12" r="8.6" />
      <path d="M12 8v8M8 12h8" />
    </>
  ),
  automation: (
    <>
      <circle cx="12" cy="13.2" r="7.4" />
      <path d="M12 9.2v4l2.6 1.6M5.4 3.8l2.2 2M18.6 3.8l-2.2 2" />
    </>
  ),
  capability: (
    <>
      <rect x="3.5" y="7.5" width="17" height="12" rx="2.6" />
      <path d="M9 7.5V5.9A1.9 1.9 0 0 1 10.9 4h2.2A1.9 1.9 0 0 1 15 5.9v1.6M3.5 12.5h17" />
    </>
  ),
  connector: (
    <>
      <path d="M9 3.2v5M15 3.2v5M6.2 8.2h11.6v3.3a5.8 5.8 0 0 1-11.6 0zM12 17.3v3.5" />
    </>
  ),
  memory: (
    <>
      <rect x="4.8" y="3.6" width="14.4" height="16.8" rx="2.4" />
      <path d="M9 3.8v16.4M12.6 11.4h3.6M12.6 15h3.6" />
    </>
  ),
  library: (
    <>
      <rect x="4" y="5.4" width="3.8" height="13.2" rx="1" />
      <rect x="9.3" y="3.8" width="3.8" height="14.8" rx="1" />
      <path d="M15.8 5.2l3.2 1-3 12.4M4 19.8h16" />
    </>
  ),
  project: (
    <>
      <path d="M4.5 6.6h15A1.6 1.6 0 0 1 21 8.2v9.6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8.2a1.6 1.6 0 0 1 1.5-1.6z" />
      <path d="M3.2 13.6h4.3l1.5 2.2h6l1.5-2.2h4.3" />
    </>
  ),
  search: (
    <>
      <circle cx="11" cy="11" r="6.6" />
      <path d="m16 16 4.4 4.4" />
    </>
  ),

  // ── B · 任务与执行 ──────────────────────────────────────────────
  tasks: (
    <>
      <path d="m3.6 6.4 1.7 1.7 2.8-3M3.6 12.7l1.7 1.7 2.8-3M11 6.6h9.4M11 12.6h9.4M11 18.6h9.4" />
    </>
  ),
  research: (
    <>
      <circle cx="11" cy="11" r="6.4" />
      <path d="m15.9 15.9 4.6 4.6M8.6 13.2V11M11 13.2V8.8M13.4 13.2v-1.7" />
    </>
  ),
  plan: (
    <>
      <circle cx="6" cy="18" r="2.2" />
      <circle cx="18" cy="6" r="2.2" />
      <path d="M8.2 18h5.6a3 3 0 0 0 0-6h-3.8a3 3 0 0 1 0-6h5.8" />
    </>
  ),
  approval: (
    <>
      <rect x="5" y="4.6" width="14" height="16" rx="2.2" />
      <rect x="9" y="2.8" width="6" height="3.4" rx="1.2" />
      <path d="m8.8 13 2 2 4.4-4.4" />
    </>
  ),
  checkpoint: (
    <>
      <path d="M6 21V3.6M6 4.6h11l-2.4 4.2L17 13H6" />
    </>
  ),
  queue: (
    <>
      <path d="m12 3.4 8.4 4.4-8.4 4.4L3.6 7.8z" />
      <path d="m4.2 12 7.8 4.1 7.8-4.1M4.2 16 12 20.1 19.8 16" />
    </>
  ),
  trace: (
    <>
      <path d="M3.4 12h4l2.6-6.6 4 13.2 2.6-6.6h4" />
    </>
  ),
  cost: (
    <>
      <circle cx="12" cy="12" r="8.4" />
      <path d="M8.8 7.8 12 11.8l3.2-4M12 11.8v5M9.2 12.6h5.6M9.2 15h5.6" />
    </>
  ),

  // ── C · 对话与输入 ──────────────────────────────────────────────
  send: <path d="M12 19V5.4M6.2 11.2 12 5.4l5.8 5.8" />,
  stop: <rect x="6.4" y="6.4" width="11.2" height="11.2" rx="2.4" />,
  pause: (
    <>
      <rect x="7" y="5" width="3.4" height="14" rx="1.5" />
      <rect x="13.6" y="5" width="3.4" height="14" rx="1.5" />
    </>
  ),
  play: <path d="M7.8 5.4v13.2L18.6 12z" />,
  attach: (
    <>
      <path d="M20.4 11.4l-8 8a4.8 4.8 0 0 1-6.8-6.8l8.4-8.4a3.3 3.3 0 0 1 4.7 4.7L10.5 17a1.9 1.9 0 0 1-2.7-2.7l7.3-7.3" />
    </>
  ),
  mic: (
    <>
      <path d="M12 3.2A2.9 2.9 0 0 0 9.1 6.1v4.7a2.9 2.9 0 0 0 5.8 0V6.1A2.9 2.9 0 0 0 12 3.2z" />
      <path d="M5.8 11.1v.4a6.2 6.2 0 0 0 12.4 0v-.4M12 17.7V21M9 21h6" />
    </>
  ),
  mention: (
    <>
      <circle cx="12" cy="12" r="4" />
      <path d="M16 8.2v4.6a2.6 2.6 0 0 0 5.2 0v-.8a9.2 9.2 0 1 0-3.6 7.3" />
    </>
  ),
  command: (
    <>
      <path d="M18 3a3 3 0 0 0-3 3v12a3 3 0 1 0 3-3H6a3 3 0 1 0 3 3V6a3 3 0 1 0-3 3h12a3 3 0 1 0-3-3" />
    </>
  ),

  // ── D · 交付与文件 ──────────────────────────────────────────────
  doc: (
    <>
      <path d="M6.4 3.6h7.2l4.8 4.8V19a1.8 1.8 0 0 1-1.8 1.8H6.4A1.8 1.8 0 0 1 4.6 19V5.4a1.8 1.8 0 0 1 1.8-1.8z" />
      <path d="M13.4 3.7v4.9h4.9M8.4 12.6h7.2M8.4 16.2h4.6" />
    </>
  ),
  slide: (
    <>
      <rect x="3.4" y="4.4" width="17.2" height="11.6" rx="2.2" />
      <path d="M12 16v3.6M8.4 20h7.2M8.2 12.4v-2.3M10.8 12.4V8.6M13.4 12.4v-1.6M16 12.4V9.8" />
    </>
  ),
  sheet: (
    <>
      <rect x="4" y="4" width="16" height="16" rx="2.4" />
      <path d="M4 9.4h16M4 14.7h16M9.6 9.4V20" />
    </>
  ),
  chart: (
    <>
      <path d="M4 4v16h16M8.4 16.8v-4.6M12.4 16.8V8.4M16.4 16.8v-3" />
    </>
  ),
  artifact: (
    <>
      <path d="m12 3.2 8.6 4.6-8.6 4.6L3.4 7.8z" />
      <path d="m4 12 8 4.3 8-4.3M4 16.3l8 4.3 8-4.3" />
    </>
  ),
  image: (
    <>
      <rect x="3.4" y="4.4" width="17.2" height="15.2" rx="2.4" />
      <circle cx="8.8" cy="9.4" r="1.6" />
      <path d="m20.6 15.4-4.3-4.3L6.3 19.6" />
    </>
  ),
  data: (
    <>
      <ellipse cx="12" cy="6" rx="7.2" ry="2.8" />
      <path d="M4.8 6v6c0 1.5 3.2 2.8 7.2 2.8s7.2-1.3 7.2-2.8V6M4.8 12v6c0 1.5 3.2 2.8 7.2 2.8s7.2-1.3 7.2-2.8v-6" />
    </>
  ),
  archive: (
    <>
      <rect x="3.4" y="4" width="17.2" height="4.2" rx="1.4" />
      <path d="M5.6 8.2v9.8a2 2 0 0 0 2 2h8.8a2 2 0 0 0 2-2V8.2M10 12.6h4" />
    </>
  ),

  // ── E · 工具与代码 ──────────────────────────────────────────────
  code: (
    <>
      <path d="m9 7.4-4.6 4.6L9 16.6M15 7.4l4.6 4.6L15 16.6M13.2 5.4l-2.4 13.2" />
    </>
  ),
  terminal: (
    <>
      <rect x="3.4" y="4.4" width="17.2" height="15.2" rx="2.6" />
      <path d="m7.4 9.4 3.2 3-3.2 3M12.8 15.6h3.8" />
    </>
  ),
  browser: (
    <>
      <rect x="3.4" y="4.4" width="17.2" height="15.2" rx="2.6" />
      <path d="M3.6 9h16.8" />
      <Dot cx={7.2} cy={6.7} r={0.9} />
      <Dot cx={9.9} cy={6.7} r={0.9} />
    </>
  ),
  folder: (
    <>
      <path d="M3.4 7.4A2.4 2.4 0 0 1 5.8 5h3.4l2 2.2h7a2.2 2.2 0 0 1 2.2 2.2v7.2a2.2 2.2 0 0 1-2.2 2.2H5.8a2.4 2.4 0 0 1-2.4-2.4z" />
    </>
  ),
  git: (
    <>
      <circle cx="6.6" cy="6" r="2.2" />
      <circle cx="6.6" cy="18" r="2.2" />
      <circle cx="17.4" cy="8" r="2.2" />
      <path d="M6.6 8.2v7.6M17.4 10.2a5.8 5.8 0 0 1-5.8 5.8H8.8" />
    </>
  ),
  changes: <path d="M4.4 8.6h15l-3.4-3.4M19.6 15.4h-15l3.4 3.4" />,
  plugin: (
    <>
      <path d="M12 3.2 4 7.2v9.6l8 4 8-4V7.2z" />
      <path d="m4 7.2 8 4 8-4M12 11.2v9.6" />
    </>
  ),
  workflow: (
    <>
      <circle cx="5.6" cy="12" r="2.4" />
      <circle cx="17.9" cy="6.4" r="2.4" />
      <circle cx="17.9" cy="17.6" r="2.4" />
      <path d="m7.8 11 7.9-3.4M7.8 13l7.9 3.4" />
    </>
  ),

  // ── F · 连接与场景 ──────────────────────────────────────────────
  agent: (
    <>
      <rect x="4.4" y="7.8" width="15.2" height="11.4" rx="3.2" />
      <path d="M12 7.8V5.2" />
      <Dot cx={12} cy={4.1} r={1.1} />
      <Dot cx={9.2} cy={13} r={1.1} />
      <Dot cx={14.8} cy={13} r={1.1} />
      <path d="M9.6 16.3h4.8" />
    </>
  ),
  model: (
    <>
      <rect x="7" y="7" width="10" height="10" rx="2.2" />
      <rect x="10.2" y="10.2" width="3.6" height="3.6" rx="1" />
      <path d="M10 3.6v3M14 3.6v3M10 17.4v3M14 17.4v3M3.6 10h3M3.6 14h3M17.4 10h3M17.4 14h3" />
    </>
  ),
  gateway: (
    <>
      <circle cx="12" cy="12" r="2" />
      <path d="M8.2 8.2a5.4 5.4 0 0 0 0 7.6M15.8 8.2a5.4 5.4 0 0 1 0 7.6M5.3 5.3a9.5 9.5 0 0 0 0 13.4M18.7 5.3a9.5 9.5 0 0 1 0 13.4" />
    </>
  ),
  channel: (
    <>
      <path d="M20.4 11.6a8.2 8.2 0 0 1-8.6 8.2 8.6 8.6 0 0 1-3.4-.7L3.6 20.4l1.3-4.4a8.1 8.1 0 0 1-1-4.3 8.2 8.2 0 0 1 8.2-8.2h.3a8.2 8.2 0 0 1 8 8.1z" />
      <Dot cx={8.6} cy={11.6} />
      <Dot cx={12} cy={11.6} />
      <Dot cx={15.4} cy={11.6} />
    </>
  ),
  calendar: (
    <>
      <rect x="3.8" y="5.4" width="16.4" height="14.8" rx="2.4" />
      <path d="M3.8 10h16.4M8 3.2v4.2M16 3.2v4.2" />
    </>
  ),
  clock: (
    <>
      <circle cx="12" cy="12" r="8.4" />
      <path d="M12 7.4V12l3.2 2" />
    </>
  ),
  history: (
    <>
      <path d="M3.4 12a8.6 8.6 0 1 0 2.9-6.5L3.4 8M3.4 3.6V8h4.4" />
      <path d="M12 7.6v4.6l3 1.8" />
    </>
  ),
  shield: (
    <>
      <path d="M12 3.2 19.4 6v5.4c0 4.6-3 7.6-7.4 9.4-4.4-1.8-7.4-4.8-7.4-9.4V6z" />
      <path d="m8.8 12 2.2 2.2 4.2-4.5" />
    </>
  ),

  // ── G · 状态与系统 ──────────────────────────────────────────────
  checkCircle: (
    <>
      <circle cx="12" cy="12" r="8.4" />
      <path d="m8.3 12.2 2.5 2.5 4.9-5.3" />
    </>
  ),
  alert: (
    <>
      <path d="M12 4.2 3.4 19a1.4 1.4 0 0 0 1.2 2.1h14.8a1.4 1.4 0 0 0 1.2-2.1L12 4.2z" />
      <path d="M12 9.6V14" />
      <Dot cx={12} cy={17.2} />
    </>
  ),
  error: (
    <>
      <circle cx="12" cy="12" r="8.4" />
      <path d="m9.2 9.2 5.6 5.6M14.8 9.2l-5.6 5.6" />
    </>
  ),
  info: (
    <>
      <circle cx="12" cy="12" r="8.4" />
      <path d="M12 11v5" />
      <Dot cx={12} cy={8} />
    </>
  ),
  lock: (
    <>
      <rect x="5" y="10.4" width="14" height="9.6" rx="2.2" />
      <path d="M8.2 10.4V7.8a3.8 3.8 0 0 1 7.6 0v2.6" />
      <Dot cx={12} cy={15.2} r={1.2} />
    </>
  ),
  settings: (
    <>
      <path d="M4 7.5h9M17.2 7.5H20M4 16.5h3.2M11.2 16.5H20" />
      <circle cx="15.1" cy="7.5" r="2.1" />
      <circle cx="9.2" cy="16.5" r="2.1" />
    </>
  ),
  sun: (
    <>
      <circle cx="12" cy="12" r="4" />
      <path d="M12 2.8V5M12 19v2.2M4.9 4.9l1.6 1.6M17.5 17.5l1.6 1.6M2.8 12H5M19 12h2.2M4.9 19.1l1.6-1.6M17.5 6.5l1.6-1.6" />
    </>
  ),
  user: (
    <>
      <circle cx="12" cy="8.2" r="3.8" />
      <path d="M4.8 20.2a7.2 7.2 0 0 1 14.4 0" />
    </>
  ),
};

/** Legacy names → canonical icon keys. Keeps older call sites working unchanged. */
export const aliases: Record<string, string> = {
  sparkles: "plugin",
  brain: "memory",
  robot: "agent",
  message: "channel",
  radio: "gateway",
  radioTower: "gateway",
  calendarCheck: "calendar",
  calendarClock: "calendar",
  list: "tasks",
  listChecks: "tasks",
  file: "doc",
  coin: "cost",
  briefcase: "capability",
  db: "data",
  layers: "artifact",
  sliders: "settings",
  tune: "settings",
  paperclip: "attach",
  shieldCheck: "shield",
  penLine: "newTask",
  "new-task": "newTask",
  "check-circle": "checkCircle",
};

/** Extra glyphs still referenced by the app (navigation chrome, brand marks, file types…). */
const legacy: Record<string, React.ReactNode> = {
  plus: <path d="M12 5v14M5 12h14" />,
  pen: (
    <>
      <path d="M4 20h4l10.5-10.5a2.1 2.1 0 0 0-3-3L5 17Z" />
      <path d="m13.5 6.5 3 3" />
    </>
  ),
  book: (
    <>
      <path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5Z" />
      <path d="M4 20.5A2.5 2.5 0 0 1 6.5 18H20v3H6.5A2.5 2.5 0 0 1 4 20.5Z" />
    </>
  ),
  expand: <path d="M9 4H4v5M15 4h5v5M9 20H4v-5M15 20h5v-5" />,
  listLines: (
    <>
      <path d="M8 6h12M8 12h12M8 18h12" />
      <circle cx="4.2" cy="6" r="1" />
      <circle cx="4.2" cy="12" r="1" />
      <circle cx="4.2" cy="18" r="1" />
    </>
  ),
  moon: <path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" />,
  contrast: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 3v18" />
    </>
  ),
  panelLeft: (
    <>
      <rect x="3" y="3" width="18" height="18" rx="2" />
      <path d="M9 3v18" />
    </>
  ),
  panelRight: (
    <>
      <rect x="3" y="3" width="18" height="18" rx="2" />
      <path d="M15 3v18" />
    </>
  ),
  chevronDown: <path d="m6 9 6 6 6-6" />,
  chevronUp: <path d="m18 15-6-6-6 6" />,
  chevronRight: <path d="m9 6 6 6-6 6" />,
  check: <path d="M20 6 9 17l-5-5" />,
  trash: (
    <>
      <path d="M3 6h18M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2m3 0v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6" />
      <path d="M10 11v6M14 11v6" />
    </>
  ),
  tool: <path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18v3h3l6.3-6.3a4 4 0 0 0 5.4-5.4l-2.5 2.5-2.1-2.1z" />,
  eye: (
    <>
      <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z" />
      <circle cx="12" cy="12" r="3" />
    </>
  ),
  copy: (
    <>
      <rect x="9" y="9" width="11" height="11" rx="2" />
      <path d="M5 15V5a2 2 0 0 1 2-2h10" />
    </>
  ),
  x: <path d="M18 6 6 18M6 6l12 12" />,
  refresh: (
    <>
      <path d="M21 12a9 9 0 1 1-2.6-6.4" />
      <path d="M21 3v6h-6" />
    </>
  ),
  folderOpen: (
    <>
      <path d="M3 7.5A2.5 2.5 0 0 1 5.5 5H10l2 2h6.5A2.5 2.5 0 0 1 21 9.5" />
      <path d="M3 7.5v9.2A2.3 2.3 0 0 0 5.3 19h12.4a2.3 2.3 0 0 0 2.2-1.7L22 10H5.4A2.4 2.4 0 0 0 3 12.4" />
    </>
  ),
  arrowDown: <path d="M12 5v14M19 12l-7 7-7-7" />,
  arrowLeft: <path d="M19 12H5m0 0 6-6m-6 6 6 6" />,
  arrowRight: <path d="M5 12h14m0 0-6-6m6 6-6 6" />,
  zap: <path d="M13 2 3 14h7l-1 8 10-12h-7l1-8z" />,
  globe: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M3 12h18" />
      <path d="M12 3c2.5 2.5 2.5 15 0 18M12 3c-2.5 2.5-2.5 15 0 18" />
    </>
  ),
  micOff: (
    <>
      <path d="M9 9v3a3 3 0 0 0 5.1 2.1M15 9.3V4a3 3 0 0 0-5.9-.7" />
      <path d="M19 10v2a7 7 0 0 1-.6 2.8M5 10v2a7 7 0 0 0 11.5 5.4M12 19v4M8 23h8" />
      <line x1="3" y1="3" x2="21" y2="21" />
    </>
  ),
  video: (
    <>
      <rect x="2" y="6" width="14" height="12" rx="2" />
      <path d="m16 10 6-4v12l-6-4" />
    </>
  ),
  cube: (
    <>
      <path d="M12 2 3 7v10l9 5 9-5V7z" />
      <path d="M3 7l9 5 9-5M12 12v10" />
    </>
  ),
  smartphone: (
    <>
      <rect x="7" y="2" width="10" height="20" rx="2" />
      <path d="M11 18h2" />
    </>
  ),
  qrcode: (
    <>
      <rect x="3" y="3" width="7" height="7" rx="1" />
      <rect x="14" y="3" width="7" height="7" rx="1" />
      <rect x="3" y="14" width="7" height="7" rx="1" />
      <path d="M14 14h3v3M21 14v7h-7M21 21v-3" />
    </>
  ),
  spinner: <path d="M21 12a9 9 0 1 1-6.2-8.6" />,
  link: (
    <>
      <path d="M9 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1" />
      <path d="M15 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1" />
    </>
  ),
  externalLink: (
    <>
      <path d="M14 5h5v5" />
      <path d="M19 5 10 14" />
      <path d="M19 13v6a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h6" />
    </>
  ),
  bell: (
    <>
      <path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9" />
      <path d="M10.3 21a1.9 1.9 0 0 0 3.4 0" />
    </>
  ),
  wechat: (
    <>
      <path d="M9.5 4A6.5 6.5 0 0 0 3 10.5c0 1.6.6 3.1 1.6 4.3L4 17l2.4-1.1c.9.3 1.9.5 2.9.5" />
      <path d="M21 14.5a6 6 0 0 0-6.5-6 6 6 0 0 0-6 5.6 6 6 0 0 0 6.2 6.4c.9 0 1.8-.2 2.6-.5L22 21l-.6-2.2a5.6 5.6 0 0 0-.4-4.3z" />
      <circle cx="7" cy="10.5" r="0.5" />
      <circle cx="12" cy="10.5" r="0.5" />
    </>
  ),
  download: (
    <>
      <path d="M12 3v12m0 0 4-4m-4 4-4-4" />
      <path d="M5 21h14" />
    </>
  ),
  puzzle: (
    <>
      <path d="M4 7h3V4a2 2 0 0 1 4 0v3h3a2 2 0 0 1 2 2v3h3a2 2 0 0 1 0 4h-3v3a2 2 0 0 1-4 0v-3H7a2 2 0 0 1-2-2V9H4a2 2 0 0 1 0-4z" />
    </>
  ),
  desktop: (
    <>
      <rect x="2" y="4" width="20" height="13" rx="2" />
      <path d="M8 21h8M12 17v4" />
    </>
  ),
  shieldAlert: (
    <>
      <path d="M12 3 20 6v5c0 5-3.4 8.4-8 10-4.6-1.6-8-5-8-10V6z" />
      <path d="M12 9v4M12 16h.01" />
    </>
  ),
  shieldFull: (
    <>
      <path d="M12 3 20 6v5c0 5-3.4 8.4-8 10-4.6-1.6-8-5-8-10V6z" />
      <path d="M9 12h6" />
    </>
  ),
  more: (
    <>
      <circle cx="5" cy="12" r="1" />
      <circle cx="12" cy="12" r="1" />
      <circle cx="19" cy="12" r="1" />
    </>
  ),
  grid: (
    <>
      <rect x="3" y="3" width="7" height="7" rx="1" />
      <rect x="14" y="3" width="7" height="7" rx="1" />
      <rect x="3" y="14" width="7" height="7" rx="1" />
      <rect x="14" y="14" width="7" height="7" rx="1" />
    </>
  ),
  pin: (
    <>
      <path d="M9.4 3.5h5.2l-.8 5.1 3.1 3v1.6H7.1v-1.6l3.1-3z" />
      <path d="M12 13.2v7.3" />
    </>
  ),
  newTab: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 8.4v7.2M8.4 12h7.2" />
    </>
  ),
};

/** Every name accepted by <Icon name=…>, canonical first. */
export const ICON_NAMES: string[] = Array.from(
  new Set([...Object.keys(icons), ...Object.keys(aliases), ...Object.keys(legacy)]),
);

function resolve(name: string): React.ReactNode {
  const key = aliases[name] || name;
  return icons[key] ?? legacy[key] ?? legacy.tool;
}

export function Icon({ name, size = 18, className, ...rest }: P & { name: string }) {
  // Optical stroke ladder from the design spec: 16→1.25, 20→1.45, 24→1.65.
  const strokeWidth = size <= 16 ? 1.25 : size <= 20 ? 1.45 : 1.65;
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
      focusable="false"
      {...rest}
    >
      {resolve(name)}
    </svg>
  );
}
