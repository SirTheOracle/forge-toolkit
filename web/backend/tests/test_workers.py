"""cc-worker-live-activity (core scope, ledger C12): the worker-seat witnesses and truth table,
with the SHIPPED Step 0a tables (no synthetic pins)."""

from __future__ import annotations

from pathlib import Path

import pytest

from forge_web import workers as w
from forge_web.workers import PaneRow, Proc, SeatInput, SeatMemory

SID = "$5"
T0 = 1_800_000_000.0
FIXTURES = Path(__file__).parent / "fixtures" / "worker_screens"
REAL_SHELL = {
    "claude": "/bin/zsh -c source /Users/x/.claude/shell-snapshots/snapshot-zsh-1765-abc.sh && eval 'sleep 50'",
    "codex": "/bin/zsh -lc unsetopt BG_NICE\n./probe-sleep 50 &\nwait $!",
}
AGENT_ARGV = {"claude": "claude --dangerously-skip-permissions", "codex": "/opt/homebrew/bin/codex -C /p/root"}
LABEL = {"claude": "claude-opus", "codex": "codex-a"}


def pane(index=1, pane_id="%11", pid=100, receipt="claude-opus", window="@1", width=120):
    return PaneRow(SID, window, 0, index, pane_id, pid, "zsh", False, width, 40, receipt)


def procs(provider="claude", *, agent=True, work=None, shell_pid=100, extra=()):
    """pane shell 100 -> agent 101 [-> tool shell 102 (session leader) -> command 103]."""
    table = {shell_pid: Proc(shell_pid, 1, T0, "Ss", "-zsh")}
    if agent:
        table[101] = Proc(101, shell_pid, T0 + 1, "S", AGENT_ARGV[provider])
    if work is not None:
        table[102] = Proc(102, 101, work, "Ss", REAL_SHELL[provider])
        table[103] = Proc(103, 102, work, "S", "sleep 50")
    for proc in extra:
        table[proc.pid] = proc
    return table


def screen_of(provider, cls):
    """One real Step 0a capture of a class."""
    name = {"claude": {"busy": "busy-2.1.346-1", "idle": "idle-2.1.346-1", "agents": "bg-2.1.346-1",
                       "dialog_permission": "dialog_permission-2.1.346-1",
                       "dialog_question": "dialog_question-2.1.346-1", "unknown": "clipped-2.1.346-1"},
            "codex": {"busy": "busy-0.177.1-1", "idle": "idle-0.177.1-1", "bg": "bg-0.177.1-1",
                      "unknown": "clipped-0.177.1-1"}}[provider][cls]
    return (FIXTURES / provider / f"{name}.txt").read_text()


def describe(provider="claude", *, screen="idle", table="default", ok=True, pane_row="default", mem=None):
    label = LABEL[provider]
    if table == "default":
        table = procs(provider)
    if pane_row == "default":
        pane_row = pane(receipt=label)
    seat = SeatInput(label=label, inventory_ok=ok, pane=pane_row, procs=table, screen=screen)
    return w.describe(seat, mem if mem is not None else SeatMemory(), w.iso(T0) or "")


def state(a):
    return (a.state, a.kind, a.reason)


# ── truth table ─────────────────────────────────────────────────────────────

def test_inventory_failed_or_ambiguous_is_no_live_reading():
    assert state(describe(ok=False)) == ("unconfirmed", "none", "unreadable")
    assert state(describe(pane_row=w.AMBIGUOUS)) == ("unconfirmed", "none", "unreadable")
    assert describe(ok=False).line == "No live reading"


def test_no_pane_carries_the_seat():
    assert state(describe(pane_row=None)) == ("not_running", "none", "pane_gone")


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_agent_exited_when_ps_read_and_no_agent(provider):
    assert state(describe(provider, table=procs(provider, agent=False))) == ("not_running", "none", "agent_exited")


def test_agent_is_the_pane_shells_direct_child():
    deeper = procs(agent=False, extra=[Proc(150, 100, T0, "S", "node x"), Proc(151, 150, T0, "S", "claude x")])
    assert describe(table=deeper).reason == "agent_exited"


@pytest.mark.parametrize("cls,reason", [("dialog_permission", "permission"), ("dialog_question", "question")])
def test_dialog_is_at_a_prompt_and_outranks_background(cls, reason):
    a = describe(screen=cls, table=procs(work=T0))
    assert state(a) == ("at_prompt", "none", reason)
    assert a.line.endswith(" · background command running")
    assert describe(screen=cls).line in ("At a permission prompt", "At a question")


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_busy_is_working_turn(provider):
    assert state(describe(provider, screen="busy")) == ("working", "turn", None)
    assert state(describe(provider, screen="busy", table=None)) == ("working", "turn", None)   # ps unread


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_background_command_after_the_turn_is_working_background(provider):
    a = describe(provider, screen="idle", table=procs(provider, work=T0 + 5))
    assert state(a) == ("working", "background", None) and a.line == "Background command"
    assert a.since == w.iso(T0 + 5) and a.witness == "process"


def test_screen_bg_marker_is_working_background_even_without_ps():
    assert state(describe("codex", screen="bg", table=None)) == ("working", "background", None)


def test_claude_sub_agent_panel_is_working_agents():
    assert state(describe(screen="agents")) == ("working", "agents", None)


def test_ps_unread_never_idle():
    for screen in ("idle", "unknown"):
        assert state(describe(screen=screen, table=None)) == ("unconfirmed", "none", "unreadable")


def test_idle_composer_with_ps_read_is_idle():
    a = describe(screen="idle")
    assert state(a) == ("idle", "none", None)
    assert a.since is None  # cc-worker-idle-since: first look is not a witnessed start


def test_unreadable_screen_is_no_live_reading_and_never_decided_by_cpu():
    """C10: rows 8 and 11 do not exist. An unreadable screen with no other witness is
    'No live reading' every slot it lasts, whatever the agent's CPU time."""
    mem = SeatMemory()
    for _ in range(4):
        a = describe(screen="unknown", mem=mem)
        assert state(a) == ("unconfirmed", "none", "screen_unreadable") and a.line == "No live reading"
    assert not hasattr(Proc(1, 0, T0, "S", "x"), "cpu_ms")
    assert "cpu" not in w.WorkerActivity.model_fields["witness"].annotation.__args__


def test_unreadable_screen_still_yields_to_a_background_command():
    assert describe(screen="unknown", table=procs(work=T0)).state == "working"


def test_detached_command_is_not_counted_but_a_normal_one_is():
    """C9: a nohup/disown command reparented to pid 1 is not the worker's work (granted limit)."""
    daemon = procs(extra=[Proc(300, 1, T0, "Ss", "./probe-sleep 50")])
    assert describe(screen="idle", table=daemon).state == "idle"
    assert describe(screen="idle", table=procs(work=T0)).state == "working"


def test_claude_git_helpers_are_not_work():
    git = procs(extra=[Proc(163, 101, T0, "Ss", "/usr/bin/git -c core.fsmonitor= status")])
    assert describe(screen="idle", table=git).state == "idle"


def test_zombie_and_exiting_tool_shells_are_not_work():
    zombie = procs(extra=[Proc(170, 101, T0, "Zs", REAL_SHELL["claude"])])
    exiting = procs(extra=[Proc(171, 101, T0, "Ss", "(zsh)")])
    assert describe(screen="idle", table=zombie).state == "idle"
    assert describe(screen="idle", table=exiting).state == "idle"


def test_since_holds_while_the_state_holds_and_resets_on_relaunch():
    mem = SeatMemory()
    first = w.describe(SeatInput("claude-opus", True, pane(), procs(), "busy"), mem, "2026-12-14T00:00:00.000Z")
    later = w.describe(SeatInput("claude-opus", True, pane(), procs(), "busy"), mem, "2026-12-14T00:00:10.000Z")
    assert first.since is None and later.since is None  # already busy at the first look
    moved = w.describe(SeatInput("claude-opus", True, pane(pid=200), procs(shell_pid=200), "busy"), mem,
                       "2026-12-14T00:00:12.000Z")
    assert moved.since == "2026-12-14T00:00:12.000Z"  # the relaunch was watched


# ── cc-worker-idle-since: a duration only from a witnessed change or a measured start ──

def at(n):
    return f"2026-12-14T00:00:{n:02d}.000Z"


def look(mem, screen, n, table="default", provider="claude"):
    table = procs(provider) if table == "default" else table
    return w.describe(SeatInput(LABEL[provider], True, pane(receipt=LABEL[provider]), table, screen), mem, at(n))


@pytest.mark.parametrize("provider,screen", [
    ("claude", "idle"), ("claude", "busy"), ("claude", "agents"), ("claude", "dialog_permission"),
    ("claude", "dialog_question"), ("codex", "idle"), ("codex", "busy"), ("codex", "bg")])
def test_first_seen_state_has_no_since_for_every_pre_existing_state(provider, screen):
    mem = SeatMemory()
    for n in (0, 10, 20):
        a = look(mem, screen, n, provider=provider)
        assert a.state in ("idle", "working", "at_prompt") and a.since is None, (provider, screen, n)


def test_working_then_idle_since_is_the_transition_time():
    mem = SeatMemory()
    assert look(mem, "busy", 0).since is None
    assert look(mem, "idle", 7).since == at(7)
    assert look(mem, "idle", 30).since == at(7)  # holds while the state holds, as before
    assert look(mem, "busy", 40).since == at(40)  # and the next change is witnessed too


def test_restart_like_fresh_memory_drops_since():
    """C1: a backend restart forgets every witnessed start; no seat shows the restart time."""
    before = SeatMemory()
    look(before, "busy", 0)
    assert look(before, "idle", 5).since == at(5)
    for screen in ("idle", "busy", "dialog_permission"):
        assert look(SeatMemory(), screen, 9).since is None


def test_background_command_keeps_its_process_start_on_first_look():
    a = look(SeatMemory(), "idle", 0, table=procs(work=T0 + 5))
    assert state(a) == ("working", "background", None) and a.since == w.iso(T0 + 5)


def test_change_out_of_no_live_reading_is_not_witnessed():
    mem = SeatMemory()
    look(mem, "busy", 0)
    assert look(mem, "idle", 5).since == at(5)
    assert look(mem, "unknown", 10).state == "unconfirmed"
    assert look(mem, "idle", 15).since is None  # it may have been idle all along


def test_a_seat_seen_gone_then_relaunched_is_witnessed():
    mem = SeatMemory()
    gone = w.describe(SeatInput("claude-opus", True, None, procs(), "unknown"), mem, at(0))
    assert gone.state == "not_running"
    assert look(mem, "idle", 4).since == at(4)


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_never_inverts(provider):
    """Working cases are never idle/not_running; stopped cases are never working."""
    working = [("busy", procs(provider)), ("idle", procs(provider, work=T0)),
               ("unknown", procs(provider, work=T0))]
    stopped = [("idle", procs(provider)), ("idle", procs(provider, agent=False)),
               ("unknown", procs(provider)), ("idle", None), ("unknown", None)]
    if provider == "claude":
        working.append(("agents", procs(provider)))
        stopped += [("dialog_permission", procs(provider, work=T0)), ("dialog_question", procs(provider))]
    for screen, table in working:
        assert describe(provider, screen=screen, table=table).state == "working", (screen,)
    for screen, table in stopped:
        assert describe(provider, screen=screen, table=table).state != "working", (screen,)


# ── seats ───────────────────────────────────────────────────────────────────

def row(index, pane_id, receipt="", window="@1"):
    return PaneRow(SID, window, 0, index, pane_id, 100 + index, "zsh", False, 120, 40, receipt)


def test_seats_come_from_receipts_in_any_window_and_order():
    rows = [row(0, "%10", "claude"), row(3, "%11", "claude-opus", "@2"), row(1, "%12", "codex-a"),
            row(9, "%13", "claude-sonnet"), row(2, "%14", "codex-b")]
    seats = w.resolve_seats(rows, None)
    assert {k: v.pane_id for k, v in seats.items()} == {
        "claude-opus": "%11", "claude-sonnet": "%13", "codex-a": "%12", "codex-b": "%14"}


def test_missing_and_duplicate_receipts():
    rows = [row(0, "%10", "claude"), row(1, "%11", "claude-opus"), row(2, "%12", "claude-opus"),
            row(3, "%13", "codex-a"), row(4, "%15")]
    seats = w.resolve_seats(rows, None)
    assert seats["claude-opus"] == w.AMBIGUOUS and seats["claude-sonnet"] is None and seats["codex-b"] is None
    assert seats["codex-a"].pane_id == "%13"


def test_pre_receipt_layout_fallback():
    rows = [row(0, "%20", window="@1"), row(1, "%21", window="@1"), row(2, "%22", window="@1"),
            row(0, "%30", window="@2"), row(1, "%31", window="@2")]
    seats = w.resolve_seats(rows, "%30")
    assert seats["claude-opus"].pane_id == "%31" and seats["claude-sonnet"] is None
    assert w.resolve_seats(rows, None) == {name: w.AMBIGUOUS for name in w.SEAT_NAMES}
    one_window = [row(1, "%40"), row(2, "%41"), row(3, "%42"), row(4, "%43"), row(5, "%44")]
    seats = w.resolve_seats(one_window, None)
    assert [seats[n].pane_id for n in w.SEAT_NAMES] == ["%41", "%42", "%43", "%44"]


def test_not_a_forge_layout_has_no_seats():
    assert w.resolve_seats([], None) is None
    assert w.resolve_seats([row(0, "%1")], None) is None


def test_parse_panes_drops_invalid_rows_individually():
    good = "\t".join(["$5", "@1", "0", "1", "%11", "4242", "claude", "0", "120", "40", "claude-opus"])
    no_receipt = good.rsplit("\t", 1)[0] + "\t"
    text = "\n".join([good, "id\t0\t%0\tzsh", good.replace("%11", "11"), good.replace("$5", "5"),
                      good + "\textra", no_receipt])
    rows = w.parse_panes(text)
    assert [(r.pane_id, r.receipt) for r in rows] == [("%11", "claude-opus"), ("%11", "")]


def test_parse_ps_ignores_cpu_time():
    text = ("  101   100 Mon Dec 14 10:00:00 2026     0:03.21 S    claude --x\n"
            "  102   101 Mon Dec 14 10:00:05 2026   1-02:00:00 Ss   /bin/zsh -c source x\n"
            "garbage line\n")
    table = w.parse_ps(text)
    assert set(table) == {101, 102} and table[102].stat == "Ss" and table[101].command == "claude --x"


# ── classifier: every Step 0a capture, with the shipped tables ──────────────

#: The class each capture must read. Claude `bg` captures show the background-agent panel row
#: (`agents`); copy-mode and narrowed captures keep the class underneath; Codex sub-agents after
#: the turn draw nothing (M4-codex, granted limit C11), so those captures read idle.
RECORDED = {
    "claude": {"busy": "busy", "idle": "idle", "dialog_permission": "dialog_permission",
               "dialog_question": "dialog_question", "bg": "agents", "clipped": "unknown"},
    "codex": {"busy": "busy", "idle": "idle", "bg": "bg", "clipped": "unknown", "agents_after_turn": "idle"},
}
UNDERNEATH = {"claude/copy-mode-2.1.346-1.txt": "busy", "claude/copy-mode-2.1.346-2.txt": "idle",
              "claude/narrowed-2.1.346-1.txt": "busy", "codex/copy-mode-0.177.1-1.txt": "idle",
              "codex/copy-mode-0.177.1-2.txt": "idle", "codex/narrowed-0.177.1-1.txt": "idle"}


def expected_class(path):
    key = f"{path.parent.name}/{path.name}"
    return UNDERNEATH.get(key) or RECORDED[path.parent.name][path.name.rsplit("-", 2)[0]]


def test_step0a_fixtures_classify_as_recorded():
    files = sorted(FIXTURES.glob("*/*.txt"))
    assert len(files) >= 45 and {f.parent.name for f in files} == {"claude", "codex"}
    for f in files:
        assert w.classify(f.parent.name, f.read_text(), 120) == expected_class(f), f.name


def test_classify_is_unknown_never_idle_when_unreadable():
    assert w.classify("claude", None, 120) == "unknown"
    assert w.classify("claude", "", 120) == "unknown"
    assert w.classify("codex", "\n\n\n", 120) == "unknown"
    assert w.classify("other", screen_of("claude", "idle"), 120) == "unknown"
    assert w.classify("claude", "a renderer nobody knows\n> \n", 120) == "unknown"


def _claude_screen(box="❯\xa0", below=("  [Probe] ctx: 0k (0%)", "  ⏵⏵ accept edits on (shift+tab to cycle)"), above=()):
    rule = "─" * 60
    return "\n".join(["● transcript line", *above, rule, box, rule, *below, "", ""])


def test_claude_patterns_are_structural():
    assert w.classify("claude", _claude_screen(), 120) == "idle"
    assert w.classify("claude", _claude_screen(box="❯ some typed text\n  more typed text"), 120) == "idle"
    assert w.classify("claude", _claude_screen(below=("  ⏵⏵ accept edits on · esc to interrupt",)), 120) == "busy"
    assert w.classify("claude", _claude_screen(above=("  ⏵⏵ accept edits on · esc to interrupt",)), 120) == "idle"
    assert w.classify("claude", _claude_screen(below=()), 120) == "unknown"            # clipped
    assert w.classify("claude", _claude_screen(below=("  ⏵⏵ accept edits on · 1 shell · ↓ to manage",)), 120) == "bg"


def test_codex_patterns_need_the_footer_and_enough_above_the_composer():
    idle = "\n".join(["• history", "  answer text", "", "› ", "", "  ? for shortcuts", ""])
    assert w.classify("codex", idle, 120) == "idle"
    assert w.classify("codex", idle.replace("? for shortcuts", "something else"), 120) == "unknown"
    assert w.classify("codex", "\n".join(["› ", "", "  ? for shortcuts"]), 120) == "unknown"
    busy = "\n".join(["• history", "  answer", "• Working (3s • esc to interrupt)", "› ", "  ? for shortcuts"])
    assert w.classify("codex", busy, 120) == "busy"


def test_real_screens_end_to_end():
    for provider in ("claude", "codex"):
        cls = w.classify(provider, screen_of(provider, "busy"), 120)
        assert describe(provider, screen=cls).state == "working"
        cls = w.classify(provider, screen_of(provider, "idle"), 120)
        assert describe(provider, screen=cls).state == "idle"
        assert describe(provider, screen=cls, table=procs(provider, work=T0)).kind == "background"


# ── constants ───────────────────────────────────────────────────────────────

def test_stated_delays_are_the_sums_of_their_terms():
    assert w.STATED_DELAY_S == 2 * w.WORKER_PERIOD_S + 1.0 + 0.5 + 0.5
    assert w.STALE_DELAY_S == 7.5 + 0.5 + 0.5


def test_published_times_are_millisecond_iso():
    assert w.iso(T0 + 0.1234) == "2027-01-15T08:00:00.123Z"
    assert w.iso(None) is None


def test_claude_roster_restricts_receipts_and_fallback_layout():
    rows = [row(i, "%%%s" % i, name) for i, name in enumerate(("claude", *w.SEAT_NAMES))]
    roster = ("claude-opus", "claude-sonnet")
    assert tuple(w.resolve_seats(rows, "%0", roster)) == roster
    unlabeled = [row(i, "%%%s" % i) for i in range(5)]
    assert {label: pane.pane_id for label, pane in w.resolve_seats(unlabeled, "%0", roster).items()} == {
        "claude-opus": "%1", "claude-sonnet": "%2",
    }
