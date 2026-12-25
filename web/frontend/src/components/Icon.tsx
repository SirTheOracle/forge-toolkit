// Inline Lucide icons (ISC licence) used by the approved mock; no icon dependency. Decorative:
// always aria-hidden, so they never become an accessible name or an `img`.
const PATHS: Record<string, string[]> = {
  folder: ["M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.69-.9L9.6 3.9A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z"],
  folders: ["M20 17a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-3.9a2 2 0 0 1-1.69-.9l-.81-1.2a2 2 0 0 0-1.67-.9H8a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2Z",
    "M2 8v11a2 2 0 0 0 2 2h14"],
  "list-filter": ["M3 6h18", "M7 12h10", "M10 18h4"],
  "chevron-down": ["m6 9 6 6 6-6"],
  "chevron-right": ["m9 18 6-6-6-6"],
  check: ["M20 6 9 17l-5-5"],
  plus: ["M5 12h14", "M12 5v14"],
  x: ["M18 6 6 18", "m6 6 12 12"],
  settings: ["M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"],
  "panel-right": ["M15 3v18"],
  "panel-left-close": ["M9 3v18", "m16 15-3-3 3-3"],
  "panel-left-open": ["M9 3v18", "m14 9 3 3-3 3"],
  maximize: ["M8 3H5a2 2 0 0 0-2 2v3", "M16 3h3a2 2 0 0 1 2 2v3", "M8 21H5a2 2 0 0 1-2-2v-3", "M16 21h3a2 2 0 0 0 2-2v-3"],
  minimize: ["M8 3v3a2 2 0 0 1-2 2H3", "M16 3v3a2 2 0 0 0 2 2h3", "M8 21v-3a2 2 0 0 0-2-2H3", "M16 21v-3a2 2 0 0 1 2-2h3"],
  sun: ["M17 12a5 5 0 1 0-10 0 5 5 0 0 0 10 0ZM12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1"],
  moon: ["M20 15a9 9 0 0 1-11-11 9 9 0 1 0 11 11Z"],
  // command-center-activity-banner: the approved Status banner's state and footer icons.
  "list-ordered": ["M10 12h11", "M10 18h11", "M10 6h11", "M4 10h2", "M4 6h1v4", "M6 18H4c0-1 2-2 2-3s-1-1.5-2-1"],
  activity: ["M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2"],
  terminal: ["m4 17 6-6-6-6", "M12 19h8"],
  "message-square": ["M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"],
  minus: ["M5 12h14"],
  "clock-3": ["M12 6v6h4.5"],
  "circle-help": ["M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3", "M12 17h.01"],
  "circle-check": ["m9 12 2 2 4-4"],
  info: ["M12 11v5", "M12 8h.01"],
  "circle-pause": ["M10 15V9", "M14 15V9"],
};
const FRAMED = new Set(["square", "panel-left-close", "panel-left-open", "panel-right"]);
/** Icons drawn inside the Lucide circle (r=10). */
const CIRCLED = new Set(["clock-3", "circle-help", "circle-check", "circle-pause", "info"]);

export type IconName = keyof typeof PATHS | "square";

export default function Icon({ name, className }: { name: IconName; className?: string }) {
  return (
    <svg className={`lucide${className ? ` ${className}` : ""}`} width="14" height="14" viewBox="0 0 24 24" fill="none"
      stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      {FRAMED.has(name) && <rect width="18" height="18" x="3" y="3" rx="2" />}
      {name === "settings" && <circle cx="12" cy="12" r="3" />}
      {CIRCLED.has(name) && <circle cx="12" cy="12" r="10" />}
      {(PATHS[name] ?? []).map((d) => <path key={d} d={d} />)}
    </svg>
  );
}
