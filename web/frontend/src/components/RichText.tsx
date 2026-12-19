import { Fragment, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { splitLinks, wholeLink } from "../links";
import type { LinkTarget, RichLinks } from "../links";
import { pipeTable, startsTable } from "./pipeTable";

/**
 * Message prose, lightly formatted. Orchestrators write Markdown; showing the raw asterisks and
 * backticks made replies hard to read. This understands only paragraphs, bullet and numbered
 * lists, headings, fenced code, pipe tables, `code` and **bold**.
 *
 * Everything is a React text node. Nothing here parses or emits HTML, so message text can never
 * become markup; unknown syntax is shown as written.
 *
 * Links (cc-clickable-links) appear ONLY when the caller passes `links` — OrchestratorView does,
 * for orchestrator text. A URL links at once; a path links only once the backend confirms it
 * exists for this session. A link is a <button> that asks the backend to open it; the page never
 * navigates. Without `links`, `inline()` below is the untouched pre-link code path, so the
 * non-linking formatter handles the original message without resolution (C4). Fenced code and
 * pipe tables are never linked.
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

/** Per-render link state. `found` collects every path candidate rendered, so RichText can ask
 * the backend about the ones it does not know yet. */
interface Linker { links: RichLinks; found: string[] }

function linkLabel(target: LinkTarget, kind: "file" | "directory" | null): string {
  if (target.kind === "url") return `Open ${target.text} in browser`;
  return kind === "directory" ? `Open folder ${target.text} in Finder` : `Show ${target.text} in Finder`;
}

/** A real, focusable, keyboard-activatable control (D5). It never navigates: it asks the
 * backend to open the target and shows any refusal inline, next to itself. */
function LinkControl({ target, label, open, children }: {
  target: LinkTarget; label: string; open: RichLinks["open"]; children: ReactNode;
}) {
  const [busy, setBusy] = useState(false);
  const [slow, setSlow] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const alive = useRef(true);
  const inFlight = useRef(false);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const activate = () => {
    // One click is one intent with a fresh request_id, so receipt dedup cannot collapse a double
    // click: the control itself ignores clicks until this open has a final answer.
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true); setSlow(false); setProblem(null);
    open(target, () => { if (alive.current) setSlow(true); })
      .catch(() => "It could not be opened.").then((refusal) => {
        inFlight.current = false;
        if (!alive.current) return;
        setBusy(false); setSlow(false); setProblem(refusal);
      });
  };
  return (
    <>
      <button type="button" className="rich-link" aria-label={label} title={label}
        aria-busy={busy || undefined} onClick={activate}>{children}</button>
      {busy && slow && <span className="rich-link-note" role="status">Still opening…</span>}
      {problem && <span className="rich-link-problem" role="alert">{problem}</span>}
    </>
  );
}

function linkTo(linker: Linker, target: LinkTarget, children: ReactNode, key: number): ReactNode {
  const open: RichLinks["open"] = (t, onSlow) => linker.links.open(t, onSlow);
  if (target.kind === "url") {
    return <LinkControl key={key} target={target} label={linkLabel(target, null)} open={open}>{children}</LinkControl>;
  }
  linker.found.push(target.text);
  const kind = linker.links.known(target.text);
  if (kind !== "file" && kind !== "directory") return <Fragment key={key}>{children}</Fragment>;
  return <LinkControl key={key} target={target} label={linkLabel(target, kind)} open={open}>{children}</LinkControl>;
}

function linkify(text: string, linker: Linker): ReactNode {
  const pieces = splitLinks(text);
  if (!pieces.some((piece) => typeof piece !== "string")) return text;
  return pieces.map((piece, n) => (typeof piece === "string" ? piece : linkTo(linker, piece, piece.text, n)));
}

/** `inline()` plus links: prose, **bold**, and an inline `code` span whose whole content is
 * one target (the link then wraps the <code>, so it keeps code styling). */
function inlineLinked(text: string, linker: Linker): ReactNode {
  if (!INLINE.test(text)) return linkify(text, linker);
  return text.split(INLINE).map((part, n) => {
    if (part.length > 2 && part.startsWith("`") && part.endsWith("`")) {
      const body = part.slice(1, -1);
      const target = wholeLink(body);
      return target ? linkTo(linker, target, <code>{body}</code>, n) : <code key={n}>{body}</code>;
    }
    if (part.length > 4 && part.startsWith("**") && part.endsWith("**")) {
      return <strong key={n}>{linkify(part.slice(2, -2), linker)}</strong>;
    }
    return <Fragment key={n}>{linkify(part, linker)}</Fragment>;
  });
}

const BULLET = /^\s*[-*]\s+(.*)$/;
const NUMBERED = /^\s*\d+[.)]\s+(.*)$/;
const HEADING = /^#{1,6}\s+(.*)$/;

function startsOtherBlock(line: string): boolean {
  return line.trimStart().startsWith("```") || HEADING.test(line) || BULLET.test(line) || NUMBERED.test(line);
}

export default function RichText({ text, links }: { text: string; links?: RichLinks }) {
  const [, setChecked] = useState(0);
  const linker: Linker | undefined = links ? { links, found: [] } : undefined;
  const format = linker ? (part: string) => inlineLinked(part, linker) : inline;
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
    const block = startsOtherBlock(line) ? null : pipeTable(lines, i, startsOtherBlock);
    if (block) {
      const { table, next } = block;
      if (!table) {
        blocks.push(<pre key={key()} className="rich-code">{lines.slice(i, next).join("\n")}</pre>);
      } else {
        // Use inline(), never format(). Cells must not resolve paths or open URLs.
        blocks.push(
          <div className="rich-table-scroll" role="region" aria-label="Message table" tabIndex={0} key={key()}>
            <table className="rich-table">
              <thead>
                <tr>{table.heading.map((cell, col) => (
                  <th key={col} scope="col" style={{ textAlign: table.alignment[col] }}>{inline(cell)}</th>
                ))}</tr>
              </thead>
              <tbody>
                {table.rows.map((row, index) => (
                  <tr key={index}>{row.map((cell, col) => (
                    <td key={col} style={{ textAlign: table.alignment[col] }}>{inline(cell)}</td>
                  ))}</tr>
                ))}
              </tbody>
            </table>
          </div>,
        );
      }
      i = next;
      continue;
    }
    const heading = HEADING.exec(line);
    if (heading) {
      blocks.push(<p key={key()} className="rich-heading">{format(heading[1]!)}</p>);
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
        if (!startsTable(lines, i) && lines[i]!.trim() && /^\s{2,}/.test(lines[i]!) && items.length) {
          items[items.length - 1] += `\n${lines[i]!.trim()}`; i += 1; continue;
        }
        break;
      }
      const children = items.map((item, n) => <li key={n}>{format(item)}</li>);
      blocks.push(listKind === BULLET ? <ul key={key()}>{children}</ul> : <ol key={key()}>{children}</ol>);
      continue;
    }
    const para: string[] = [];
    while (i < lines.length && lines[i]!.trim() && !startsOtherBlock(lines[i]!)
      && !startsTable(lines, i)) {
      para.push(lines[i]!); i += 1;
    }
    blocks.push(<p key={key()}>{format(para.join("\n"))}</p>);
  }
  // Only candidates the resolver has never answered. The joined string is the effect's
  // dependency, so a re-render or a poll with the same text never asks again (D5).
  const pending = linker
    ? [...new Set(linker.found)].filter((candidate) => linker.links.known(candidate) === undefined).join("\n")
    : "";
  useEffect(() => {
    if (!links || !pending) return undefined;
    let live = true;
    links.resolve(pending.split("\n")).then(() => { if (live) setChecked((n) => n + 1); }, () => undefined);
    return () => { live = false; };
  }, [links, pending]);
  return <div className="rich">{blocks}</div>;
}
