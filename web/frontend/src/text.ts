// Pure text helpers for the inbox and the session pane. Every result is plain text that is
// rendered as a React text node, never as HTML.

const BLOCK_MARKER = /^\s*(?:#{1,6}\s+|>\s*|[-*+]\s+|\d+[.)]\s+)/;
const LINK = /!?\[([^\]]*)\]\([^)]*\)/g;
const INLINE_MARKER = /\*\*|__|~~|`/g;

function clip(text: string, max: number): string {
  if (text.length <= max) return text;
  const cut = text.slice(0, Math.max(1, max - 1));
  const space = cut.lastIndexOf(" ");
  return `${(space > max / 2 ? cut.slice(0, space) : cut).trimEnd()}…`;
}

/** The first non-empty line, Markdown markers stripped, whitespace collapsed, clipped at a
 * word boundary. Empty input gives "". */
export function oneLine(value: string | null | undefined, max = 160): string {
  if (!value) return "";
  for (const raw of value.split(/\r?\n/)) {
    const line = raw.replace(BLOCK_MARKER, "").replace(LINK, "$1").replace(INLINE_MARKER, "")
      .replace(/\s+/g, " ").trim();
    if (line) return clip(line, max);
  }
  return "";
}

function millis(value: string | null | undefined): number | null {
  if (!value) return null;
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : null;
}

/** "<1m", "4m", "1h 5m", "2d". `now` is the fleet's generated_at, never the browser clock.
 * Null when either time is missing or unparseable. */
export function formatWait(since: string | null | undefined, now: string | null | undefined): string | null {
  const start = millis(since);
  const end = millis(now);
  if (start === null || end === null) return null;
  const minutes = Math.max(0, Math.floor((end - start) / 60_000));
  if (minutes < 1) return "<1m";
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return minutes % 60 ? `${hours}h ${minutes % 60}m` : `${hours}h`;
  return `${Math.floor(hours / 24)}d`;
}

/** "just now", "31m ago"; null when the time is unknown. */
export function relativeAge(at: string | null | undefined, now: string | null | undefined): string | null {
  const wait = formatWait(at, now);
  if (wait === null) return null;
  return wait === "<1m" ? "just now" : `${wait} ago`;
}
