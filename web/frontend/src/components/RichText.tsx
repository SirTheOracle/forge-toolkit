import type { ReactNode } from "react";

/**
 * Message prose, lightly formatted. Orchestrators write Markdown; showing the raw asterisks and
 * backticks made replies hard to read. This understands only paragraphs, bullet and numbered
 * lists, headings, fenced code, pipe tables (kept as aligned text), `code` and **bold**.
 *
 * Everything is a React text node. Nothing here parses or emits HTML, so message text can never
 * become markup; unknown syntax is shown as written.
 */

const INLINE = /(`[^`\n]+`|\*\*[^*\n]+\*\*)/;

function inline(text: string): ReactNode {
  if (!INLINE.test(text)) return text;
  return text.split(INLINE).map((part, n) => {
    if (part.length > 2 && part.startsWith("`") && part.endsWith("`")) {
      return <code key={n}>{part.slice(1, -1)}</code>;
    }
    if (part.length > 4 && part.startsWith("**") && part.endsWith("**")) {
      return <strong key={n}>{part.slice(2, -2)}</strong>;
    }
    return part;
  });
}

const BULLET = /^\s*[-*]\s+(.*)$/;
const NUMBERED = /^\s*\d+[.)]\s+(.*)$/;
const HEADING = /^#{1,6}\s+(.*)$/;

export default function RichText({ text }: { text: string }) {
  const lines = text.split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;
  const key = () => blocks.length;
  while (i < lines.length) {
    const line = lines[i]!;
    if (!line.trim()) { i += 1; continue; }
    if (line.trimStart().startsWith("```")) {
      const body: string[] = [];
      i += 1;
      while (i < lines.length && !lines[i]!.trimStart().startsWith("```")) { body.push(lines[i]!); i += 1; }
      i += 1;
      blocks.push(<pre key={key()} className="rich-code">{body.join("\n")}</pre>);
      continue;
    }
    if (line.trimStart().startsWith("|")) {
      const body: string[] = [];
      while (i < lines.length && lines[i]!.trimStart().startsWith("|")) { body.push(lines[i]!); i += 1; }
      blocks.push(<pre key={key()} className="rich-code">{body.join("\n")}</pre>);
      continue;
    }
    const heading = HEADING.exec(line);
    if (heading) {
      blocks.push(<p key={key()} className="rich-heading">{inline(heading[1]!)}</p>);
      i += 1;
      continue;
    }
    const listKind = BULLET.test(line) ? BULLET : NUMBERED.test(line) ? NUMBERED : null;
    if (listKind) {
      const items: string[] = [];
      while (i < lines.length) {
        const match = listKind.exec(lines[i]!);
        if (match) { items.push(match[1]!); i += 1; continue; }
        // A wrapped continuation line belongs to the item above it.
        if (lines[i]!.trim() && /^\s{2,}/.test(lines[i]!) && items.length) {
          items[items.length - 1] += `\n${lines[i]!.trim()}`; i += 1; continue;
        }
        break;
      }
      const children = items.map((item, n) => <li key={n}>{inline(item)}</li>);
      blocks.push(listKind === BULLET ? <ul key={key()}>{children}</ul> : <ol key={key()}>{children}</ol>);
      continue;
    }
    const para: string[] = [];
    while (i < lines.length && lines[i]!.trim() && !lines[i]!.trimStart().startsWith("```")
      && !lines[i]!.trimStart().startsWith("|") && !HEADING.test(lines[i]!)
      && !BULLET.test(lines[i]!) && !NUMBERED.test(lines[i]!)) {
      para.push(lines[i]!); i += 1;
    }
    blocks.push(<p key={key()}>{inline(para.join("\n"))}</p>);
  }
  return <div className="rich">{blocks}</div>;
}
