# Forge control center (`web/`)

A locally run browser layer over the Forge system. It **renders what `.dev/` and the CLIs
already expose** and **invokes commands that already exist**. It is not a second source of
truth, it has no database, and it never writes pipeline state. The one file it writes is its
own list of saved projects (see [Projects](#projects)).

## Setup

The [full Forge installation](../README.md#from-zero-to-first-pipeline) builds
the frontend, creates `web/.venv` and installs Forge Gate with its icon. Run
`forge-web --app` and open `~/Applications/Forge Gate.app` to use the native app
on `127.0.0.1:58730`. Run `forge-web` for the browser at `127.0.0.1:8765`.

To build just the web layer from the toolkit checkout, use Homebrew Python 3.11+,
tmux, npm, and Node 20.x at 20.19+, Node 22.x at 22.12+, or Node 24+:

```bash
/opt/homebrew/bin/python3 -m venv web/.venv
web/.venv/bin/pip install -e 'web/backend[test]'
npm --prefix web/frontend ci
npm --prefix web/frontend run build
bin/forge-web
```

`bin/forge-web --check` reports each unmet precondition and exits 1 without
starting anything. Browser tests need a browser binary:
`npm --prefix web/frontend run e2e:install` downloads `chromium-headless-shell`
into the Playwright cache.

## What it reads, and what stays authoritative

| Shown | Read from | Authoritative source |
|---|---|---|
| Live sessions | `tmux list-sessions` (name, physical path, `$N` session id, created) | tmux |
| Worktree label | `~/.config/forge/registry.yml` **only on exact realpath match**, else the root basename | the physical root |
| Objective | `.dev/proposals/<slug>/problem-statement.md`, first 400 plain-text characters | the file |
| Session pending stage | owned `response: null` entries in `.dev/proposals/<slug>/forge-log.yml` | the log |
| Board rows, ack scope | `forge board --json` | `forge-watch` |
| Asks | `.dev/attention/ask-*.json` | the records |
| Feed | `.dev/forge-tmp/orchestrator-events.log` + current attention records | those files |
| Responses | `.dev/attention/payloads/response.<dispatch-id>.txt` | the payload |

`.dev/` stays authoritative. Nothing here caches pipeline truth, and a GET never repairs,
rewrites or creates a source file.

## Two stage fields, deliberately

`forge-watch` computes supersession across `(slug, stage)` with **no session binding**, so a
sibling session finishing `coding` for the same slug suppresses another owner's open `coding`
row on the board. The web field is therefore labelled **"Session pending stage"** and computed
per owning session. **The two can legitimately disagree** under same-root, same-slug
concurrency. Both are shown with their provenance; neither is corrected into the other, and
the watcher's own rows are never mutated.

## Ack scope, and why the preview is an estimate in BOTH directions

`forge-watch ack TARGET` matches `session | slug | basename(root) | root` with an OR, across
the **full** board — including the collapsed maintenance rows the UI hides. The preview shows
what is visible in your fleet plus an aggregate count of matches outside it.

Ack **rescans at ack time**, so a condition can appear as well as disappear: the applied count
can be **higher** or lower than the preview. The UI never says "up to N".

Ack does **not** resolve asks or parks.

### "Not applied: watcher busy"

`forge-watch` takes its state lock before dispatching a mode. With the lock held, `ack` exits
**0 with empty stdout** and one stderr line — it did nothing. The control center classifies
that specific, positively identified case as **not applied** and retries it, at most five
attempts, starting retries within 15 s, with jittered backoff. **Every other unclear
outcome** — a timeout, truncated output, an unrecognised message, `rc 75` on the ack path — is
**unknown and is never retried**.

## Partial outcomes

An operation is never collapsed into an exit code:

- **Answer delivered; cleanup failed** — the answer reached pane 0 but the callback was not
  consumed. Reconcile the callback from pane 0. **Never re-answer the archive.**
- **Answer recorded; delivery failed** — only this case offers a plain redispatch.
- **`PARK PARTIAL`** — the parked record stands but the infra lock was not released.
- **`FINALIZE_DEFERRED`** — the terminal cleanup write failed; retry finalize.
- **Spawn partial** — the session is alive and on the board but population was incomplete.
- **Stop pipeline** sends `forge-stop` to pane 0. It does not kill tmux or any running worker.
- **Pause pipeline** sends `forge-pause`; it leaves the session open.
- **End session** requires an inline second confirmation, closes the exact tmux incarnation and
  its pane processes, and cleans owned runtime records. The worktree, branch, uncommitted and
  untracked files, stashes, proposals, QA artifacts, and logs are kept. A partial or unknown
  result remains in the app with **Finish cleanup** or **Check again**; the owner is never sent
  to a terminal. A Command Center process running inside the target session refuses End:
  "This Command Center is running inside session `<name>`, so it cannot end that session.
  Nothing was changed." Running the Command Center from inside the session it ends is unsupported.

## Projects

A **project** is a saved name and an existing directory **inside a Git repository**. A folder
that is not in one is refused with the instruction to create the repository first (`git init`,
then a first commit). Projects live in
`${FORGE_WEB_PROJECTS_FILE:-~/.config/forge/command-center-projects.json}`, written only by
forge-web (it is not the repository registry, which `forge spawn` rewrites). A project stays
listed with zero live sessions and across restarts.

- **Where.** The toolbar's **Projects** picker and the **Projects** rail scope the single
  session inbox to one project, a subset or **All projects** (every saved project, plus the
  regular sessions under **No project**). Scope, per-project test disclosures and the two panel
  collapse states are remembered in the browser (`localStorage`, by project id).
- **Adding and editing.** *Add project* (rail or **Manage projects**) opens the shared editor with
  a folder browser (`GET /api/directories`). It lists directory **names only** — never files,
  contents, sizes or times — anywhere the server's own account can read, hidden folders on
  request, and it answers only requests addressed to `127.0.0.1` or `localhost` (a DNS-rebinding
  guard shared with every `/api/projects` route). A folder is chosen by clicking; *Go to folder*
  is a typed shortcut to the same listing. The server re-validates the folder when it is saved.
  *Save changes* (`PATCH /api/projects/{id}`) renames or re-points a project with the same checks
  and keeps its id; a start queued before a folder change that moved the project to another
  repository is refused ("Refresh and start it again").
- **Membership.** Every live session whose root is in the project's repository — the project
  directory or any of its linked worktrees, terminal-started sessions included — belongs to it
  ("Matched by repository"). Membership is computed on every poll from the git common directory.
  The one stored exception is a **manual assignment** from *Manage projects*
  (`PUT`/`DELETE /api/projects/assignments/{session}`): it is kept in a sibling file,
  `<projects file stem>.assignments.json` (`cc-assignments/1`), keyed by the session's server
  handle, so it survives a reload and a forge-web restart but never a new incarnation (a reused
  name or tmux id starts over); it is pruned only after a successful tmux inventory. *Use repo
  match* removes it. The projects file itself is unchanged, so an older forge-web build that
  rewrites it cannot drop assignments; a malformed assignments file is ignored (repository
  matching applies) and never written over. Sessions in no saved project are listed under
  **No project**; one in a Git repository offers *Save as project*.
- **Test sessions.** Sessions rooted in a system temp location are hidden until their project's
  **Test sessions (N)** is opened. A test belongs to the project of its own repository, or — for
  a fresh `git init` fixture — of the checkout its producer stamped as tmux session environment
  `FORGE_PARENT_ROOT` (and `FORGE_PARENT_SESSION`, shown in its detail); the repository test
  harnesses stamp both. Unstamped legacy tests are counted under **Unassigned test sessions
  (N)** and are never seeded or offered *Save as project*.
- **Seeding, once.** The first successful poll that finds the file **absent** (tmux answered,
  the launcher enabled mutations) creates one project per repository of the live sessions,
  named after its main checkout, skipping sessions that are not in Git, and writes the file even
  with zero projects. It never runs again, so a deleted project never reappears. To seed again:
  stop forge-web, remove the file, restart with the sessions running.
- **Starting.** Every Command Center session is started in a project, and every start gets its
  own worktree from `forge worktree ensure` — the call `forge-start` makes — cut from the
  project's base ref, never the project folder itself and never a reuse of a running session.
  Uncommitted changes, untracked files or unpushed commits in the project folder do not block a
  start; the result says they were not carried into the worktree. Leave the name empty for
  `<project>-<n>`; type the name of an ended session to **resume** its worktree (the result says
  "Resumed existing worktree"), or a running session's name to be told it is already running.
  A launch needs `.claude/forge-project.yml` in the repository; *Start session* is disabled with
  that reason when it is missing.
- **Removing** (*Remove project*, confirmed) removes the saved entry and the manual assignments
  to it only. Its folder, worktrees and running sessions are left as they are; the sessions it
  matched by repository move to **No project**, and sessions assigned to it manually go back to
  repository matching.

**Every non-production run of this build — dev server, QA stage, manual check — must set
`FORGE_WEB_PROJECTS_FILE` to a scratch path**, or it consumes the one-time seed of the real
file. pytest and Playwright already run with a temporary `HOME`.

## Terminal-required

A native permission or trust selector in a pane is **not** a Forge ask and cannot be answered
by a pane-0 dispatch. The control center shows it as **terminal required** and offers **no**
answer control. Attach to the session in tmux. Ordinary messaging to pane 0 is still
available, but it is not modal approval.

## The orchestrator view (Summary and Transcript)

Selecting a session opens an owner-facing **Orchestrator activity** banner above the
conversation: the orchestrator's state (working, waiting on background work, waiting for you,
waiting in the terminal, queued, idle, or unconfirmed) with its current activity and any evidence
or freshness qualifier (a retained view reads **Last known**), then **Last completed** (the
recorded stage from the context file, never queued or returned work) and **Needs you** (the
leading open obligation and a count, in the inbox's order). A collapsed **Context used**
disclosure follows it; the choice to open it is kept across session switches, polls and rail
toggles until the page is reloaded. The objective and the latest captured reply are under
**Details**. **Transcript** shows the pane-0 conversation. The composer, **Reply to orchestrator**, is available in both. Controls, stage
facts, the feed, sources and the collection budget are under **Session controls and
diagnostics**, collapsed by default.

**What it reads.** Observational history under `.dev/attention/`, never pipeline truth and never
a database:

- `turns/turn.<capture-id>.json` (`cc-orchestrator-turn/1`): one record per observed pane-0 turn,
  written by `forge-cc-hook` only with exact tmux identity (name, `$N`, creation stamp, pane 0).
  `turns/current.<key>.json` is the per-incarnation pointer to the open turn.
- `payloads/turn.<capture-id>.owner.txt` / `.assistant.txt`: redacted text you typed directly in
  pane 0, and the orchestrator's final reply for that turn.
- `payloads/display.<dispatch-id>.txt`: a redacted display copy of each real (non-dry-run)
  dispatch. `dispatch-<id>.json` gains `delivery` (`unconfirmed` → `queued` | `failed`);
  "received by the orchestrator" is shown only when a recorded prompt or turn names the
  dispatch.

forge-watch, the feed, ask readers and `forge recover` enumerate only top-level attention files,
so `turns/` never appears as a board row or recovery candidate.

**Bounds.** 64 KiB of redacted UTF-8 per message, clipped on a character boundary (raw size
recorded separately). Newest transcript page: 20 messages / 64 KiB; older pages: 100 messages /
512 KiB. The 2-second detail route carries only a 4 KiB excerpt plus obligations. Collection
reads at most 64 turn and 128 attention names per session per tick and indexes at most 2000
records per session. Everything follows the attention TTL (`FORGE_ATTENTION_TTL_D`, 7 days);
payloads survive while a valid record that names them survives.

**Incomplete history is labelled, never hidden.** The heading reads **Retained transcript** with
the exact reason when records are legacy, malformed, over the cap, missing a body, or older than
retention. Replies from before this feature are reconstructed from `response.<id>.txt` with
uncertain times. "Still loading retained history." means collection has not finished a full pass.

**What is and is not captured.** Stage progress comes from the context file, forge-log and
session-proved bridge events, so it updates during a long turn. The orchestrator's text is
captured at Stop, so a turn shows "in progress" until it finishes. When a turn cannot be paired
with certainty (interrupts, overlapping input, absorbed dispatches) it is marked incomplete and
any reply text is shown unpaired. CLI dispatches that cannot be matched to the live tmux session
carry **limited identity evidence**.

**Unchanged.** Browser messages still go to pane 0 with `sender=seat` through `forge dispatch`. A
native permission dialog, including AskUserQuestion, is still **terminal required**: the Summary
shows its question and options, but you answer it in the terminal. Acknowledging board rows never
dismisses it. Worker permission notices are labelled by pane and never mean the orchestrator is
waiting.

**Non-goals.** No worker transcripts, no new operator action, no history for sessions that have
exited, no authentication, no multi-host view.

## Pause, then resume

Resume through the **composer**: send `forge-resume` as ordinary free text. There are no
dedicated Resume or Skip controls, and nothing in this action set can bypass verify.

## Restart and duplicates

Every mutation carries a client-generated `request_id`. The same id with the same body returns
the same receipt and launches nothing twice; the same id with a different body is refused.
Receipts are **in memory only** and are bounded. A server restart loses them and may leave a
child process running: the UI reports the outcome as **uncertain** and nothing is replayed.
Refresh `.dev/` before acting again.

## Collection and action recovery

The fleet shows each active slug and objective. Board findings join exact session/root
and recorded incarnation; a board row with no session is a data defect and is withheld from
every session's feed rather than shown as a notice. Collection failures
retain successful observations with stale labels. Board read age advances independently of
board scans. File work rotates across sessions and proposal/attention directories; large
inventories take multiple ticks, and missing owner/time proof is omitted from session feeds.
Callback, task and episode adapters include only current proved ownership. A callback
directory above 256 entries refuses pending actions until the selection can be proved.

The browser retains composer, answer and entry-note drafts, polls queued operations, and
keeps results on the originating session. Reconcile same request reuses its exact body and
request ID. Mutation bodies include an expected server instance; a restarted server refuses
old intents before lookup or launch. Active reservations cannot expire while work is queued
or running. Completed receipts remain bounded; uncertainty after eviction is explicit.

Each parked entry has its own Resolve control; pending/current and concurrent entries have
separate Park controls. Callback ID/hash/absence is captured when that entry is displayed.
Changing the acknowledgement scope replaces its exact target, matching preview and outside
fleet aggregate. Completed ack output reports actual applied conditions, aggregating details
outside the visible fleet.

Child PATH pins this checkout and the Forge venv before preserving operator toolchain
paths. A standalone web development run uses its backend interpreter when the Forge
venv is absent. Startup checks PyYAML in the selected child interpreter. Operator credentials, billing and
configuration remain inherited; ambient tmux/role identity and test seams are removed,
then trusted Forge binaries and identity enforcement are pinned. Test fixture variables are
accepted only with the existing server-side test override switch.

The browser fixture copies the launcher, package and production assets into its own
`.e2e-checkout` and installs an isolated venv. `npm run test:e2e:ci` actually launches the
headless shell and fails when it cannot run. To inspect the disposable service without a
browser test runner, use `node scripts/e2e-server.mjs` from `web/frontend`; set
`FORGE_WEB_E2E_PORT` if another fixture uses the default port. The optional
`scripts/fixture-smoke.py --port PORT` exercises its HTTP action lifecycle after fresh startup.
Never point the fixture smoke script at a live service; it requires the fixture root marker.