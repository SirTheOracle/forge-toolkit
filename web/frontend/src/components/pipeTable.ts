/** The deliberately small pipe-table dialect used by the transcript.
 * A bad or incomplete block stays readable as its original text.
 */
type Alignment = "left" | "center" | "right";
interface Table {
  heading: string[];
  alignment: Alignment[];
  rows: string[][];
}
interface Block {
  next: number;
  table: Table | null;
}

// Split on real boundaries only. Keep backticks for the non-linking inline renderer.
// A matched pair wins over pipes inside it. Avoid repeatedly scanning unmatched runs.
function cells(line: string): string[] | null {
  const text = line.trim();
  const parts: string[] = [];
  let current = "";
  let closed = false;
  for (let i = 0; i < text.length; i++) {
    const ch = text[i]!;
    if (ch === "\\" && (text[i + 1] === "|" || text[i + 1] === "\\")) {
      current += text[++i];
    } else if (ch === "`") {
      const end = text.indexOf("`", i + 1);
      if (end < 0) current += ch;
      else {
        current += text.slice(i, end + 1);
        i = end;
      }
    } else if (ch === "|") {
      if (i !== 0) parts.push(current.trim());
      current = "";
      closed = i === text.length - 1;
    } else {
      current += ch;
    }
  }
  if (!closed) parts.push(current.trim());
  return parts.length >= 2 ? parts : null;
}

function divider(line: string | undefined): string[] | null {
  if (!line?.includes("|") || !line.includes("-")) return null;
  const parts = cells(line);
  return parts?.every((part) => /^:?-+:?$/.test(part)) ? parts : null;
}

export function startsTable(lines: string[], index: number): boolean {
  const line = lines[index];
  return !!line && (line.trimStart().startsWith("|") ||
    (line.includes("|") && !!divider(lines[index + 1]) && !!cells(line)));
}

export function pipeTable(
  lines: string[], start: number, startsOtherBlock: (line: string) => boolean,
): Block | null {
  if (!startsTable(lines, start)) return null;
  const heading = cells(lines[start]!);
  const rule = divider(lines[start + 1]);
  // A table whose own header used a leading pipe never absorbs a bare continuation line that
  // lacks one (T4): that is exactly the shape of prose or a pipe-containing shell command
  // following the table, not a further row of it.
  const leadingPipe = lines[start]!.trimStart().startsWith("|");
  const rows: string[][] = [];
  let valid = !!heading && heading.length === rule?.length;
  let next = start + (rule ? 2 : 1);
  while (next < lines.length) {
    const line = lines[next]!;
    if (!line.includes("|") || startsOtherBlock(line)) break;
    if (!rule && !line.trimStart().startsWith("|")) break;
    if (leadingPipe && !line.trimStart().startsWith("|")) break;
    if (divider(lines[next + 1]) && cells(line)) break; // adjacent table
    const row = cells(line);
    if (!row || row.length !== heading?.length) valid = false;
    else rows.push(row);
    next++;
  }
  if (!valid || !heading || !rule || !rows.length) return { next, table: null };
  const alignment = rule.map<Alignment>((part) =>
    part.endsWith(":") ? (part.startsWith(":") ? "center" : "right") : "left");
  return { next, table: { heading, alignment, rows } };
}
