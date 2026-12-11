import { ApiProblem, checkLinks, getOperation, newRequestId, postOpenLink } from "./api";
import type { OperationReceipt, PathKind } from "./types";

/**
 * Clickable links in orchestrator message text (cc-clickable-links).
 *
 * Detection is here; EXISTENCE is the backend's call. `splitLinks` finds `http(s)://` URLs and
 * path candidates (absolute, `~/`, or relative with at least one `/`) in plain prose; a URL links
 * at once, a path only after the backend confirms it exists for this session (C3). Every click
 * goes to the backend, which runs `/usr/bin/open`; the page never navigates (D1).
 *
 * Known limits (final-plan): paths with spaces, bare filenames with no `/`, and anything inside
 * fenced code or a pipe table are not linked.
 */

/** Mirrors web/backend/src/forge_web/links.py CANDIDATES_MAX / CANDIDATE_MAX_CHARS. */
export const CANDIDATES_PER_REQUEST = 64;
export const CANDIDATE_MAX_CHARS = 1024;

export type LinkKind = "url" | "path";
export interface LinkTarget { kind: LinkKind; text: string }
export type LinkPiece = string | LinkTarget;

/** What RichText needs from its caller. Absent = no links at all (C4). */
export interface RichLinks {
  /** Cached backend answer: a kind, `null` (names nothing), or `undefined` (not asked yet). */
  known: (candidate: string) => PathKind | null | undefined;
  /** Ask the backend about candidates not yet known; resolves once they are cached. */
  resolve: (candidates: string[]) => Promise<void>;
  /** Open one target. Resolves to `null` on success or a plain-English note to show (a refusal,
   * a failure, or "not confirmed"). `onSlow` fires once if the outcome takes more than ~3 s. */
  open: (target: LinkTarget, onSlow?: () => void) => Promise<string | null>;
}

const URL_START = /https?:\/\//;
const URL_WHOLE = /^https?:\/\/[^\s<>"'`]+$/;
const URL_HOST = /^https?:\/\/[^\s/?#<>"'`]/;
const LEADING = /^[(["'<{]+/;
const TRAILING = new Set([".", ",", ";", ":", "!", "?", "'", "\""]);
const OPENER: Record<string, string> = { ")": "(", "]": "[", "}": "{" };
const NOT_IN_PATH = /[\u0000-\u001f\u007f`<>"|*]/;

function count(text: string, ch: string): number {
  let n = 0;
  for (const c of text) if (c === ch) n += 1;
  return n;
}

/** Drop trailing sentence punctuation and unbalanced closing brackets (D2). A `:12` line suffix
 * survives: only a bare trailing `:` is punctuation. */
export function trimTrailing(raw: string): string {
  let text = raw;
  for (;;) {
    const last = text.slice(-1);
    if (!last) return text;
    if (TRAILING.has(last)) { text = text.slice(0, -1); continue; }
    const opener = OPENER[last];
    if (opener && count(text, opener) < count(text, last)) { text = text.slice(0, -1); continue; }
    return text;
  }
}

export function isUrl(text: string): boolean {
  return URL_WHOLE.test(text) && URL_HOST.test(text);
}

export function isPathCandidate(text: string): boolean {
  if (!text || text.length > CANDIDATE_MAX_CHARS || /\s/.test(text) || text.includes("://")
    || text.startsWith("-") || NOT_IN_PATH.test(text)) return false;
  if (text.startsWith("~/")) return text.length > 2;
  if (text.startsWith("/")) return /^\/[^/]/.test(text);
  return text.includes("/") && !text.startsWith("~");
}

/** Split prose into text and link targets. Joining every piece's text gives back `text`
 * exactly, so nothing is ever dropped or reordered. */
export function splitLinks(text: string): LinkPiece[] {
  const out: LinkPiece[] = [];
  let plain = "";
  const add = (piece: LinkPiece) => {
    if (typeof piece === "string") { plain += piece; return; }
    if (plain) { out.push(plain); plain = ""; }
    out.push(piece);
  };
  for (const part of text.split(/(\s+)/)) {
    if (!part || /^\s+$/.test(part)) { add(part); continue; }
    const at = part.search(URL_START);
    if (at >= 0) {
      const url = trimTrailing(part.slice(at));
      if (isUrl(url)) {
        add(part.slice(0, at)); add({ kind: "url", text: url }); add(part.slice(at + url.length));
      } else {
        add(part);
      }
      continue;
    }
    const lead = LEADING.exec(part)?.[0] ?? "";
    const core = trimTrailing(part.slice(lead.length));
    if (isPathCandidate(core)) {
      add(lead); add({ kind: "path", text: core }); add(part.slice(lead.length + core.length));
    } else {
      add(part);
    }
  }
  if (plain) out.push(plain);
  return out;
}

/** An inline `code` span links only when its WHOLE content is one URL or one path (D2). */
export function wholeLink(content: string): LinkTarget | null {
  if (isUrl(content)) return { kind: "url", text: content };
  if (isPathCandidate(content)) return { kind: "path", text: content };
  return null;
}

type Check = (candidates: string[]) => Promise<Record<string, PathKind | null> | undefined>;

/**
 * Cached, batched path confirmation (D5). Every RichText on the page asks through one resolver
 * per session: calls within `delayMs` are coalesced into ONE request (chunked at
 * CANDIDATES_PER_REQUEST), a candidate already answered is never asked again, and one already
 * in flight is awaited rather than re-sent. A failed request caches nothing: those candidates
 * stay plain text and are asked again only when a message remounts or its text changes, never
 * on a bare poll.
 */
export function createPathResolver(check: Check, delayMs = 20): Pick<RichLinks, "known" | "resolve"> {
  const cache = new Map<string, PathKind | null>();
  const inflight = new Map<string, Promise<void>>();
  let queued: string[] = [];
  let batch: Promise<void> | null = null;

  const flush = async (names: string[]) => {
    for (let i = 0; i < names.length; i += CANDIDATES_PER_REQUEST) {
      const chunk = names.slice(i, i + CANDIDATES_PER_REQUEST);
      try {
        const found = await check(chunk);
        for (const name of chunk) {
          if (found && Object.prototype.hasOwnProperty.call(found, name)) cache.set(name, found[name] ?? null);
        }
      } catch {
        /* left unknown: rendered as plain text */
      }
    }
  };

  const schedule = (): Promise<void> => {
    if (batch) return batch;
    const next = new Promise<void>((done) => {
      setTimeout(() => {
        const names = queued;
        queued = [];
        batch = null;
        void flush(names).finally(() => {
          for (const name of names) inflight.delete(name);
          done();
        });
      }, delayMs);
    });
    batch = next;
    return next;
  };

  return {
    known: (candidate) => cache.get(candidate),
    resolve: (candidates) => {
      const waits: Promise<void>[] = [];
      for (const name of new Set(candidates)) {
        if (cache.has(name) || name.length > CANDIDATE_MAX_CHARS) continue;
        const running = inflight.get(name);
        if (running) { waits.push(running); continue; }
        const pending = schedule();
        queued.push(name);
        inflight.set(name, pending);
        waits.push(pending);
      }
      return Promise.all(waits).then(() => undefined);
    },
  };
}

/** What a click carries besides the target, like every other action (D4): the revision on screen
 * and the server instance the page last saw, so a click aimed at a restarted server is refused by
 * the reconcile middleware instead of acting on a new process's view. */
export interface OpenEnvelope { revision: number; serverInstance: string | null }

/** How long a click follows its receipt. Defaults: poll every 200 ms, "Still opening…" after
 * 3 s, give up after 15 s with an explicit "not confirmed" (never silently). */
export interface FollowOptions { pollMs?: number; slowAfter?: number; maxPolls?: number; onSlow?: () => void }

export const NOT_CONFIRMED = "Sent to macOS, but whether it opened is not confirmed.";
export const SERVER_RESTARTED = "The Command Center server restarted; click the link again.";

/** Open one target through the backend and follow its receipt to a terminal state (D4).
 * `null` = opened. Validation refusals arrive at once as a Problem; an `open` failure arrives in
 * the receipt summary (with macOS's stderr); a receipt still running at the cap, or one that can
 * no longer be read, is reported as NOT_CONFIRMED rather than dropped. */
export async function openLink(sessionKey: string, target: LinkTarget, envelope: OpenEnvelope,
  options: FollowOptions = {}): Promise<string | null> {
  const { pollMs = 200, slowAfter = 15, maxPolls = 75, onSlow } = options;
  let receipt: OperationReceipt | undefined;
  try {
    receipt = await postOpenLink(sessionKey, {
      request_id: newRequestId(), revision: envelope.revision,
      expected_server_instance: envelope.serverInstance, kind: target.kind, target: target.text,
    });
  } catch (e) {
    if (!(e instanceof ApiProblem)) return "The Command Center server could not be reached.";
    return e.problem.code === "request_id_conflict" ? SERVER_RESTARTED : e.problem.detail;
  }
  if (!receipt) return NOT_CONFIRMED;
  for (let n = 0; receipt.state === "queued" || receipt.state === "running"; n += 1) {
    if (n >= maxPolls) return NOT_CONFIRMED;
    if (n === slowAfter) onSlow?.();
    await new Promise((done) => setTimeout(done, pollMs));
    try {
      receipt = await getOperation(receipt.operation_id);
    } catch {
      return NOT_CONFIRMED;
    }
  }
  if (receipt.state === "exited" && receipt.rc === 0) return null;
  return receipt.summary || "It could not be opened.";
}

/** The `links` value OrchestratorView hands to RichText for one session. `envelope` is read at
 * click time, so a click always carries the CURRENT revision and server instance. */
export function sessionLinks(sessionKey: string, envelope: () => OpenEnvelope): RichLinks {
  const paths = createPathResolver(async (candidates) => (await checkLinks(sessionKey, candidates))?.results);
  return { known: paths.known, resolve: paths.resolve,
    open: (target, onSlow) => openLink(sessionKey, target, envelope(), onSlow ? { onSlow } : {}) };
}
