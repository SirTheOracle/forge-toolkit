# Pane-0 turn-boundary probe — 2026-12-03

Basis: `3927ce3` (`feat/orchestrator-p1-native-probes`) with the orchestrator-view hook (plan
Steps 1–8) applied uncommitted at default knobs. Providers: Claude Code `2.1.335`, Codex CLI
`0.173.0`. Disposable two-pane tmux sessions in scratch roots; every message synthetic
(`PROBE-S<n>-<hex>` / `ACK-S<n>-<hex>`). Traces: `2026-12-03-pane0-turn-probe-{claude,codex}.json`
(event order, hashed ids and tokens only). Event numbers below index those files' `events`.

## Deviations from the written procedure

- `sleep N` does not hold a turn open: both providers moved it to the background and ended the
  turn. Busy turns used `python3 -c "import time; time.sleep(N)"` in the foreground instead.
- `forge dispatch` could not inject: the bridge refuses a session `forge-start` did not create.
  The dispatch record and payload were written with `--dry-run` and the identical one-line
  pointer was typed into pane 0, which is what the bridge would have typed.
- S4 was run twice on Claude: with a tool call in the first turn, and with none (four pairs at
  0.1–2.0 s gaps), because the two behave differently.
- S5 (repeated Stop) has no supported trigger on either provider. S6/S7 have no Codex equivalent
  in this build.

## Observed sequences

| Scenario | Claude | Codex |
|---|---|---|
| S1 one message | Prompt, Stop. Stop has no `turn_id`. | Prompt, Stop. Same `turn_id` on both. |
| S2 messages while busy | Each prompt hook fires when the message is SUBMITTED, not when it is taken up. All three were absorbed into the running turn: ONE Stop acknowledging all three (events 9–14). | The second prompt fires at submission with the SAME `turn_id` as the running turn and steers it: one Stop acknowledging only the second (5–7). A message sent after that Stop is a new turn with a new id (8–10). |
| S3 Esc, then a message | No Stop for the interrupted turn; the next prompt and its Stop follow (15–17). | Same; the new prompt has a new `turn_id` (15–17). |
| S4 two messages, first turn has a tool call | Both absorbed: one Stop acknowledging both (18–21). | Same id, one Stop acknowledging the second (11–13). |
| S4 two messages, no tool call | Prompt, Prompt, Stop(first), Stop(second) when the second lands before the first Stop (34–41); otherwise two ordinary turns (42–49). | not run |
| S6 notification mid-turn | The `<task-notification>` prompt fires inside the running turn; ONE Stop, carrying the owner's acknowledgement (22–26). | not reproducible |
| S7 notification while idle | The notification prompt (`<task-notification>` or `<agent-message>`) is followed by its own Stop (7–8, 32–33). That Stop can carry the answer to an EARLIER owner request (event 8 acknowledges the prompt of event 2). | not reproducible |
| Hook process overlap | 2 overlapping pairs. | none observed |

## Decisions

| # | Default assumption | Result | Evidence | Action |
|---|---|---|---|---|
| A1 | Claude Stop has no native `turn_id` | CONFIRMED | all Claude Stops | none |
| A2 | Codex Stop `turn_id` equals its prompt's | CONFIRMED | Codex 0–1, 8–10, 16–17 | none |
| A3 | After an overlapping prompt, a Claude Stop is not paired | CONFIRMED as the only safe setting | Claude 9–14 and 18–21 (one Stop answers all) versus 34–41 (one Stop each): the same prefix `Prompt, Prompt, Stop` has two meanings | keep `CLAUDE_PAIR_AFTER_OVERLAP = False`. Replaying this trace with `True` attaches the first reply to the second prompt, and T-TURN-PROBE fails |
| A4 | Esc emits no Stop | CONFIRMED (both) | Claude 15–17, Codex 15–17 | none |
| A5 | A repeated Stop has an identical body | NOT-REPRODUCIBLE | — | none |
| A6 | A mid-turn harness prompt blocks local pairing | CONTRADICTED | Claude 22–26 | `HARNESS_MIDTURN_SAME_TURN = True`; T-OV-HARNESS expects the Stop to pair the owner turn |
| A7 | Hook processes for one pane can overlap | CONFIRMED (Claude) | `hook_overlap_pairs` | keep the lock |
| A8 | An idle harness notification is not provably a distinct turn | CONTRADICTED | Claude 7–8, 32–33 | `HARNESS_TURNS = True`; T-OV-HARNESS-IDLE expects one `harness` turn. With the default, the reply in event 8 was dropped and T-TURN-PROBE failed |
| A9 | A second prompt with the open turn's native id is not merged | CONFIRMED | Codex 5–7, 11–13: the Stop answers the newest prompt only | none |

Provider gate: S1 passes for both providers; both stay in `TURN_CAPTURE_AGENTS`.

## Replay result

With `HARNESS_MIDTURN_SAME_TURN` and `HARNESS_TURNS` on, T-TURN-PROBE passes for both traces:
every live reply is recorded exactly once and no proved turn carries another prompt's reply. On
the Claude trace that is 9 proved owner turns, 2 harness turns and 7 replies kept unpaired (the
overlap cases of A3).

## Known limit this leaves

Claude owner turns that overlap (a message typed or dispatched while a turn is running) keep
their reply as an unpaired message. Pairing them needs evidence the hook events alone do not
carry.
