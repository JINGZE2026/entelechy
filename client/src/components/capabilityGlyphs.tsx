/** Hand-drawn two-tone vector glyphs for the installed capability tiles. */

interface GlyphProps {
  name: string;
  size?: number;
}

const round = { strokeLinecap: "round" as const, strokeLinejoin: "round" as const };

function Body({ name }: { name: string }) {
  switch (name) {
    case "sliders":
      return (
        <>
          <path d="M4 6.5h6.2M14.4 6.5h5.6M4 12h3.4M11.2 12h8.8M4 17.5h6.2M14.4 17.5h5.6" stroke="#c3d2ff" strokeWidth="2" {...round} />
          <circle cx="12.3" cy="6.5" r="2.4" fill="#4f7cff" />
          <circle cx="9.2" cy="12" r="2.4" fill="#7c8cff" />
          <circle cx="12.3" cy="17.5" r="2.4" fill="#22d3ee" />
        </>
      );
    case "browser":
      return (
        <>
          <rect x="3" y="4.5" width="18" height="15" rx="3.5" fill="#eff5ff" stroke="#4f7cff" strokeWidth="1.8" />
          <path d="M3.6 9h16.8" stroke="#4f7cff" strokeWidth="1.6" />
          <circle cx="6.4" cy="6.8" r="1" fill="#fb7185" />
          <circle cx="9.2" cy="6.8" r="1" fill="#fbbf24" />
          <circle cx="12" cy="6.8" r="1" fill="#34d399" />
          <rect x="6.4" y="11.4" width="5.2" height="4.8" rx="1.3" fill="#bfd3ff" />
          <path d="M14.4 12.4h3.2M14.4 15.2h2" stroke="#8fb0ff" strokeWidth="1.6" {...round} />
        </>
      );
    case "desktop":
      return (
        <>
          <rect x="3" y="4" width="18" height="12.5" rx="3" fill="#f2efff" stroke="#7c5cff" strokeWidth="1.8" />
          <path d="M9 20h6M12 16.5V20" stroke="#7c5cff" strokeWidth="1.8" {...round} />
          <path d="M11.6 7.2 12.8 10l2.8 1.2-2.8 1.2-1.2 2.8-1.2-2.8L7.6 11.2 10.4 10z" fill="#a78bfa" />
          <circle cx="16.4" cy="9.4" r="1.3" fill="#f472b6" />
        </>
      );
    case "connector":
      return (
        <>
          <rect x="6.5" y="7.4" width="11" height="6.6" rx="2.5" fill="#fff1d6" stroke="#f08c00" strokeWidth="1.8" />
          <path d="M9.5 3.5v4M14.5 3.5v4M12 14v3" stroke="#f08c00" strokeWidth="2" {...round} />
          <circle cx="12" cy="19.3" r="1.9" fill="#4f7cff" />
        </>
      );
    case "gateway":
      return (
        <>
          <circle cx="12" cy="12" r="2.4" fill="#10b981" />
          <path d="M7.8 7.8a6 6 0 0 0 0 8.4M16.2 7.8a6 6 0 0 1 0 8.4" stroke="#34d399" strokeWidth="2" {...round} />
          <path d="M4.9 4.9a10 10 0 0 0 0 14.2M19.1 4.9a10 10 0 0 1 0 14.2" stroke="#a7f3d0" strokeWidth="1.8" {...round} />
        </>
      );
    case "chat":
      return (
        <>
          <path d="M4 6.8A3.3 3.3 0 0 1 7.3 3.5h9.4A3.3 3.3 0 0 1 20 6.8v5.4a3.3 3.3 0 0 1-3.3 3.3H11l-4.4 3.4v-3.4h-.3A2.3 2.3 0 0 1 4 13.2z" fill="#ecfdf5" stroke="#10b981" strokeWidth="1.8" {...round} />
          <circle cx="9" cy="9.4" r="1.2" fill="#34d399" />
          <circle cx="12.5" cy="9.4" r="1.2" fill="#34d399" />
          <circle cx="16" cy="9.4" r="1.2" fill="#6ee7b7" />
        </>
      );
    case "zap":
      return (
        <>
          <path d="M13.4 3.3 5.6 13.5h4.9l-.9 7.2 7.9-10.4h-4.8z" fill="#4f7cff" stroke="#2f55d4" strokeWidth="1.2" {...round} />
          <path d="m12.2 6.6-3.4 5" stroke="#a5c0ff" strokeWidth="1.6" {...round} />
          <circle cx="18.6" cy="4.6" r="1.4" fill="#22d3ee" />
        </>
      );
    case "briefcase":
      return (
        <>
          <rect x="3.5" y="7.4" width="17" height="11.6" rx="3" fill="#eafaf6" stroke="#0d9488" strokeWidth="1.8" />
          <path d="M9 7.6V6a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v1.6" stroke="#0d9488" strokeWidth="1.8" {...round} />
          <path d="M3.9 12.1h16.2" stroke="#5eead4" strokeWidth="1.6" />
          <rect x="10" y="10.7" width="4" height="3" rx="1" fill="#14b8a6" />
        </>
      );
    case "code":
      return (
        <>
          <path d="M8.5 8 4.2 12l4.3 4M15.5 8l4.3 4-4.3 4" stroke="#4f46e5" strokeWidth="2.1" {...round} />
          <path d="M13.4 6.3 10.8 17.7" stroke="#22d3ee" strokeWidth="2" {...round} />
        </>
      );
    case "globe":
      return (
        <>
          <circle cx="12" cy="12" r="8.1" fill="#e8f8ff" stroke="#0ea5e9" strokeWidth="1.8" />
          <path d="M3.9 12h16.2M12 3.9c2.6 2.4 3.9 5.1 3.9 8.1s-1.3 5.7-3.9 8.1c-2.6-2.4-3.9-5.1-3.9-8.1S9.4 6.3 12 3.9z" stroke="#38bdf8" strokeWidth="1.5" {...round} />
          <circle cx="15.9" cy="8.4" r="1.9" fill="#34d399" />
        </>
      );
    case "sparkles":
      return (
        <>
          <path d="M10 3.8 11.9 8.4 16.5 10.3 11.9 12.2 10 16.8 8.1 12.2 3.5 10.3 8.1 8.4z" fill="#fbbf24" stroke="#f59e0b" strokeWidth="1.1" {...round} />
          <path d="M17.4 13.2 18.3 15.3 20.4 16.2 18.3 17.1 17.4 19.2 16.5 17.1 14.4 16.2 16.5 15.3z" fill="#f472b6" {...round} />
        </>
      );
    case "shieldCheck":
      return (
        <>
          <path d="M12 3.6 5 6.2v5.4c0 4.2 2.8 7.3 7 8.8 4.2-1.5 7-4.6 7-8.8V6.2z" fill="#fff1f2" stroke="#f43f5e" strokeWidth="1.8" {...round} />
          <path d="m8.8 11.8 2.2 2.2 4.2-4.4" stroke="#10b981" strokeWidth="2" {...round} />
        </>
      );
    case "slide":
      return (
        <>
          <rect x="3" y="4.4" width="18" height="12" rx="2.8" fill="#fff4e8" stroke="#f97316" strokeWidth="1.8" />
          <path d="M12 16.6V20M8.5 20h7" stroke="#fb923c" strokeWidth="1.8" {...round} />
          <rect x="6.4" y="10.4" width="3" height="3.6" rx="0.8" fill="#fb923c" />
          <rect x="10.7" y="8.3" width="3" height="5.7" rx="0.8" fill="#f472b6" />
          <rect x="15" y="9.3" width="3" height="4.7" rx="0.8" fill="#fbbf24" />
        </>
      );
    case "sheet":
      return (
        <>
          <rect x="4" y="4" width="16" height="16" rx="3.4" fill="#ecfdf5" stroke="#10b981" strokeWidth="1.8" />
          <path d="M4.6 9.2h14.8M4.6 14h14.8M9.8 4.5v15" stroke="#6ee7b7" strokeWidth="1.5" />
          <rect x="10.4" y="9.6" width="4.2" height="4" rx="0.8" fill="#34d399" />
        </>
      );
    case "doc":
      return (
        <>
          <path d="M6.5 3.8h7.2l4 4v12.4a1.8 1.8 0 0 1-1.8 1.8H6.5a1.8 1.8 0 0 1-1.8-1.8V5.6a1.8 1.8 0 0 1 1.8-1.8z" fill="#eff5ff" stroke="#3b82f6" strokeWidth="1.8" {...round} />
          <path d="M13.5 3.9v4.1h4" stroke="#93c5fd" strokeWidth="1.6" {...round} />
          <path d="M8 11.6h7.4M8 14.8h5.4" stroke="#60a5fa" strokeWidth="1.7" {...round} />
        </>
      );
    case "chart":
      return (
        <>
          <rect x="4" y="4" width="16" height="16" rx="3.4" fill="#ecfeff" stroke="#14b8a6" strokeWidth="1.8" />
          <path d="M8 16.4v-4M12 16.4V8.3M16 16.4v-6" stroke="#2dd4bf" strokeWidth="2.4" {...round} />
          <circle cx="16" cy="8.2" r="1.4" fill="#f59e0b" />
        </>
      );
    case "image":
      return (
        <>
          <rect x="3.5" y="4.4" width="17" height="15.2" rx="3.4" fill="#f5f3ff" stroke="#8b5cf6" strokeWidth="1.8" />
          <circle cx="8.6" cy="9.2" r="1.7" fill="#fbbf24" />
          <path d="m5.6 17.6 4.2-4.8 3 3.1 2.3-2.4 3.4 4.1z" fill="#c4b5fd" />
        </>
      );
    case "video":
      return (
        <>
          <rect x="3" y="5.4" width="18" height="13.2" rx="3.2" fill="#fff1f2" stroke="#f43f5e" strokeWidth="1.8" />
          <path d="m10.4 9.2 4.8 2.8-4.8 2.8z" fill="#fb7185" />
          <circle cx="17.4" cy="8.4" r="1.2" fill="#fda4af" />
        </>
      );
    case "calendar":
      return (
        <>
          <rect x="3.5" y="5.5" width="17" height="15" rx="3.2" fill="#eff6ff" stroke="#3b82f6" strokeWidth="1.8" />
          <path d="M3.9 10h16.2M8 3.5v4M16 3.5v4" stroke="#60a5fa" strokeWidth="1.8" {...round} />
          <circle cx="8.5" cy="14" r="1.3" fill="#f97316" />
          <circle cx="12" cy="14" r="1.3" fill="#fbbf24" />
          <circle cx="15.5" cy="14" r="1.3" fill="#34d399" />
        </>
      );
    case "bell":
      return (
        <>
          <path d="M12 3.6a5.6 5.6 0 0 0-5.6 5.6v3.1c0 1.2-.5 2.1-1.4 3h14c-.9-.9-1.4-1.8-1.4-3V9.2A5.6 5.6 0 0 0 12 3.6z" fill="#fffbeb" stroke="#f59e0b" strokeWidth="1.8" {...round} />
          <path d="M9.8 18.4a2.3 2.3 0 0 0 4.4 0" stroke="#f59e0b" strokeWidth="1.8" {...round} />
          <circle cx="17.6" cy="5.6" r="2.1" fill="#fb7185" />
        </>
      );
    case "agent":
      return (
        <>
          <rect x="4" y="6.6" width="16" height="13" rx="4" fill="#f5f3ff" stroke="#8b5cf6" strokeWidth="1.8" />
          <path d="M12 3.2v3.4" stroke="#8b5cf6" strokeWidth="1.8" {...round} />
          <circle cx="12" cy="3.2" r="1.4" fill="#a78bfa" />
          <circle cx="9" cy="12.4" r="1.5" fill="#8b5cf6" />
          <circle cx="15" cy="12.4" r="1.5" fill="#8b5cf6" />
          <path d="M9.4 15.7h5.2" stroke="#c4b5fd" strokeWidth="1.7" {...round} />
        </>
      );
    case "model":
      return (
        <>
          <rect x="6" y="6" width="12" height="12" rx="3" fill="#f1f5f9" stroke="#64748b" strokeWidth="1.8" />
          <rect x="9.2" y="9.2" width="5.6" height="5.6" rx="1.4" fill="#818cf8" />
          <path d="M9 3.6v2.4M12 3.6v2.4M15 3.6v2.4M9 18v2.4M12 18v2.4M15 18v2.4M3.6 9H6M3.6 12H6M3.6 15H6M18 9h2.4M18 12h2.4M18 15h2.4" stroke="#94a3b8" strokeWidth="1.6" {...round} />
        </>
      );
    case "layers":
      return (
        <>
          <path d="m12 4 8.2 4.2L12 12.4 3.8 8.2z" fill="#e0e7ff" stroke="#6366f1" strokeWidth="1.7" {...round} />
          <path d="m4.2 12 7.8 4 7.8-4M4.2 15.8l7.8 4 7.8-4" stroke="#a5b4fc" strokeWidth="1.8" {...round} />
        </>
      );
    case "plugin":
    default:
      return (
        <>
          <rect x="4" y="4" width="16" height="16" rx="4.5" fill="#eef0ff" stroke="#6366f1" strokeWidth="1.8" />
          <path d="m12 7.2 1.4 3.4 3.4 1.4-3.4 1.4L12 16.8l-1.4-3.4L7.2 12l3.4-1.4z" fill="#818cf8" />
          <circle cx="17" cy="7" r="1.3" fill="#22d3ee" />
        </>
      );
  }
}

export function CapabilityGlyph({ name, size = 26 }: GlyphProps) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true" focusable="false">
      <Body name={name} />
    </svg>
  );
}
