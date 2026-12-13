import { useState } from "react";
import type { InitiativePR, InitiativeProgress, InitiativeStep } from "../types";
import type { RichLinks } from "../links";
import { isUrl } from "../links";

/**
 * cc-initiative-progress-bar S10. The initiative's progress as a segmented bar.
 *
 * ONE TRACK GEOMETRY ON EVERY SURFACE (R2): the track holds exactly `total` segments, one per
 * COUNTED step (state != skipped), each `flex: 1 1 0`. Skipped steps take no width; they are named
 * in the words and the tooltip. The only fill is a whole `done` segment, so the filled share of the
 * track = done/total = the "n of N" text = aria-valuenow/aria-valuemax, by construction.
 *
 * Progress inside a step (ticked tasks, an open PR) is NEVER fill: the strip draws a progress mark
 * (`.initiative-tick`, the outline colour) inside the current segment's outline, and says it in words.
 * The mini bar draws no mark, so its filled share equals the strip's exactly.
 *
 * Nothing is drawn without data (C6): both components return null for a null initiative or a
 * zero total.
 */

type Status = string | null | undefined;

const STATE_WORDS: Record<InitiativeStep["state"], string> = {
  done: "done", current: "in progress", unrecorded: "no completion recorded", skipped: "skipped", todo: "not started",
};

const plural = (noun: string) => (noun.endsWith("s") ? noun : `${noun}s`);

/** The steps that take width in the track, in plan order. */
export const countedSteps = (initiative: InitiativeProgress) => initiative.steps.filter((s) => s.state !== "skipped");

export const hasInitiative = (initiative: InitiativeProgress | null | undefined): initiative is InitiativeProgress =>
  Boolean(initiative && initiative.total > 0);

export function stepTitle(step: InitiativeStep): string {
  const noun = plural(step.task_noun ?? "task");
  if (step.state === "unrecorded") return `${step.title} — no completion recorded`;
  if (step.state === "done") {
    return step.units_total > 0 ? `${step.title} done · ${step.units_done} of ${step.units_total} ${noun} recorded` : `${step.title} — done`;
  }
  const words = `${step.title} — ${STATE_WORDS[step.state]}`;
  return step.units_total > 0 ? `${words} · ${step.units_done} of ${step.units_total} ${noun} done` : words;
}

/** "Skipped: <title> — <reason>; …" for the strip's tooltip, or "". */
export function skippedTitle(initiative: InitiativeProgress): string {
  const skipped = initiative.steps.filter((s) => s.state === "skipped");
  return skipped.length ? `Skipped: ${skipped.map((s) => `${s.title} — ${s.skip_reason ?? "skipped"}`).join("; ")}` : "";
}

function tone(initiative: InitiativeProgress, status: Status): string {
  if (status === "waiting_owner" || status === "waiting_terminal") return "warn";
  return initiative.attention ? "danger" : "accent";
}

function ProgressMark({ step }: { step: InitiativeStep }) {
  if (step.units_total <= 6) {
    return (
      <span className="initiative-ticks">
        {Array.from({ length: step.units_total }, (_, n) => (
          <span key={n} className="initiative-tick" data-done={n < step.units_done ? "" : undefined} />
        ))}
      </span>
    );
  }
  return <span className="initiative-tick initiative-tick-line" style={{ width: `${(step.units_done / step.units_total) * 100}%` }} />;
}

function Segments({ initiative, status, mark }: { initiative: InitiativeProgress; status: Status; mark: boolean }) {
  return (
    <>
      {countedSteps(initiative).map((step) => {
        const current = step.id === initiative.current_step && step.state !== "done";
        return (
          <span key={step.id} className="initiative-seg" data-state={step.state} aria-hidden="true" title={stepTitle(step)}
            data-current={current ? "" : undefined} data-tone={current ? tone(initiative, status) : undefined}>
            {mark && current && step.units_total > 1 ? <ProgressMark step={step} /> : null}
          </span>
        );
      })}
    </>
  );
}

function PrChip({ pr, prs, links }: { pr: InitiativePR; prs: InitiativePR[]; links?: RichLinks }) {
  // R3 rule 7: the shown PR's own number and state; repo-qualified when the recorded PRs span more
  // than one repository; the tooltip lists every recorded PR.
  const multiRepo = new Set(prs.map((p) => p.repo)).size > 1;
  const label = `PR ${multiRepo ? `${pr.repo}#${pr.number}` : `#${pr.number}`} ${pr.state}`;
  const listing = prs.length > 1 ? prs.map((p) => `${p.repo}#${p.number} ${p.state}`).join("\n") : null;
  // A link only through the orchestrator-link rule (cc-clickable-links): `isUrl` decides, and the click
  // goes to the backend's open (`links.open`, as RichText's links do), never page navigation. It is
  // deliberately NOT a RichText: RichText's links context stays OrchestratorView's alone (that
  // feature's C4, pinned by OrchestratorLinks.test.tsx). Otherwise plain text.
  const url = links && pr.url && isUrl(pr.url) ? pr.url : null;
  // Like RichText's LinkControl: the open's outcome is shown — a refusal or failure note (role=alert),
  // and "Still opening…" when it takes more than ~3 s. Never silent.
  const [busy, setBusy] = useState(false);
  const [slow, setSlow] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const open = (target: string) => {
    if (!links || busy) return;
    setBusy(true); setSlow(false); setProblem(null);
    links.open({ kind: "url", text: target }, () => setSlow(true))
      .then((note) => setProblem(note), () => setProblem("It could not be opened."))
      .finally(() => { setBusy(false); setSlow(false); });
  };
  return (
    <div className="initiative-pr" data-state={pr.state} title={listing ?? undefined}>
      {links && url ? (
        <button type="button" className="rich-link" aria-label={`Open ${url} in browser`} title={listing ?? url}
          aria-busy={busy || undefined} onClick={() => open(url)}>{`${label}: ${url}`}</button>
      ) : <span>{pr.url ? `${label}: ${pr.url}` : label}</span>}
      {busy && slow && <span className="rich-link-note" role="status">Still opening…</span>}
      {problem && <span className="rich-link-problem" role="alert">{problem}</span>}
    </div>
  );
}

/** The pane strip: title, the bar, "n of N steps [· k skipped] · words", the shown PR. */
export function InitiativeStrip({ initiative, status, links }: {
  initiative: InitiativeProgress | null | undefined; status?: Status; links?: RichLinks;
}) {
  if (!hasInitiative(initiative)) return null;
  const { done, total, skipped, text, title } = initiative;
  const tooltip = [skippedTitle(initiative), initiative.end_result ? `End result: ${initiative.end_result}` : ""]
    .filter(Boolean).join("\n");
  return (
    <section className="initiative-strip" aria-label={`Initiative: ${title}`} data-condition={initiative.condition}
      title={tooltip || undefined}>
      <p className="initiative-title" title={title}>{title}</p>
      <div className="initiative-bar" role="progressbar" aria-label={`${title} progress`} aria-valuemin={0}
        aria-valuemax={total} aria-valuenow={done} aria-valuetext={`${done} of ${total} steps done. ${text}`}>
        <Segments initiative={initiative} status={status} mark />
      </div>
      <p className="initiative-meta">
        <span className="initiative-count">{done} of {total} steps</span>
        {skipped > 0 && <span className="initiative-skipped"> · {skipped} skipped</span>}
        <span className="initiative-text"> · {text}</span>
      </p>
      {initiative.shown_pr && <PrChip pr={initiative.shown_pr} prs={initiative.prs ?? []} links={links} />}
    </section>
  );
}

/** The inbox and Details variant: a 3 px bar with the same geometry, no progress mark, and "n of N". */
export function InitiativeMini({ initiative }: { initiative: InitiativeProgress | null | undefined }) {
  if (!hasInitiative(initiative)) return null;
  return (
    <span className="initiative-mini" data-condition={initiative.condition}>
      <span className="initiative-bar" aria-hidden="true">
        <Segments initiative={initiative} status={null} mark={false} />
      </span>
      <span className="initiative-mini-count">{initiative.done} of {initiative.total}</span>
    </span>
  );
}
