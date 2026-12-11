"""The command table, the child environment at the call site, and the operation lifecycle."""

from __future__ import annotations

import asyncio

import pytest

from forge_web.actions import (
    ActionRefused,
    ActionRunner,
    CommandTable,
    OUTPUT_CAPTURE_MAX,
    PAUSE_TEXT,
    Plan,
    STOP_TEXT,
    parse_dismiss,
    parse_dispatch,
    parse_park,
    parse_spawn,
)
from forge_web.handles import ReceiptStore
from forge_web.models import MessageRequest, OperationState, SpawnRequest, TEXT_MAX_BYTES
from forge_web.sampler import BoardSampler

NAME, ROOT, SID, CREATED = "forge-x", "/p/a", "$4", "1700000000"


async def _alive(_name):
    return {"name": NAME, "root": ROOT, "session_id": SID, "created": CREATED}


def runner_for(checkout) -> ActionRunner:
    return ActionRunner(
        checkout.cfg(), receipts=ReceiptStore(), sampler=BoardSampler(),
        live_identity=_alive, mutations_enabled=lambda: (True, ""),
    )


# ── argv ─────────────────────────────────────────────────────────────────────


def test_message_argv_is_seat_pointer_expectations_then_the_literal_boundary(checkout):
    argv = CommandTable(checkout.cfg()).message(NAME, ROOT, SID, CREATED, "hello\nworld", None)
    assert argv[1:6] == ["dispatch", "@forge-x", "--sender", "seat", "--pointer"]
    assert argv[-2:] == ["--", "hello\nworld"]
    assert "--expected-session-id" in argv and argv[argv.index("--expected-session-id") + 1] == "$4"
    # `$N` is a SESSION id; `%N` is a PANE id. A `%` here would be the F2 outage.
    assert not any(a.startswith("%") for a in argv)
    assert "--force" not in argv and "--allow-api-billing" not in argv


def test_answer_argv_adds_answers_before_the_boundary(checkout):
    argv = CommandTable(checkout.cfg()).message(NAME, ROOT, SID, CREATED, "yes", "ask-1")
    assert argv[argv.index("--answers") + 1] == "ask-1"
    assert argv.index("--answers") < argv.index("--")


def test_dismiss_argv_is_fixed_and_carries_the_receipt_join(checkout):
    argv = CommandTable(checkout.cfg()).dismiss(ROOT, NAME, "ask-1", "request-1")
    assert argv[1:4] == ["asks", "dismiss", "ask-1"]
    assert argv[argv.index("--root") + 1] == ROOT
    assert argv[argv.index("--by") + 1] == "app"
    assert argv[argv.index("--viewer-session") + 1] == NAME
    assert argv[argv.index("--request-id") + 1] == "request-1"
    assert argv[argv.index("--reason") + 1] == "Dismissed by the owner in the Command Center"


def test_dismiss_parser_distinguishes_closed_already_closed_and_stage_note():
    assert parse_dismiss("CLOSED: ask-1", "", 0).recorded is True
    assert parse_dismiss("ALREADY_CLOSED: ask-1 closed by terminal_reply", "", 3).recorded is False
    assert parse_dismiss("CLOSED: ask-1\nNOTE: stage s/coding stays blocked", "", 0).cleanup == "not-applicable"


def test_pause_stop_argv_is_the_fixed_phrase_with_no_pointer(checkout):
    table = CommandTable(checkout.cfg())
    pause = table.control(NAME, ROOT, SID, CREATED, "pause")
    stop = table.control(NAME, ROOT, SID, CREATED, "stop")
    assert "--pointer" not in pause and "--pointer" not in stop
    assert pause[-2:] == ["--", PAUSE_TEXT]
    assert stop[-2:] == ["--", STOP_TEXT]


def test_park_argv_puts_routing_and_expectations_before_the_boundary(checkout):
    argv = CommandTable(checkout.cfg()).park(
        NAME, ROOT, SID, CREATED, slug="s", stage="coding", reason="--target-session evil",
        pending_ts="T1", callback_id="cb1", callback_sha="deadbeef",
    )
    boundary = argv.index("--")
    assert argv[boundary - 1] == "park"
    for flag in ("--target-session", "--cross-session", "--target-root",
                 "--expected-session-id", "--expected-incarnation"):
        assert argv.index(flag) < boundary
    # The reason travels AFTER the boundary, so a reserved-flag-shaped reason is opaque.
    assert argv[argv.index("--reason") + 1] == "--target-session evil"
    assert argv.index("--reason") > boundary


def test_resolve_uses_the_none_sentinels_when_the_displayed_object_had_no_callback(checkout):
    argv = CommandTable(checkout.cfg()).resolve(
        NAME, ROOT, SID, CREATED, slug="s", stage="coding", note="ok",
        pending_ts="T1", callback_id="", callback_sha="",
    )
    assert argv[argv.index("--expected-callback-id") + 1] == "none"
    assert argv[argv.index("--expected-callback-sha256") + 1] == "none"
    assert "--resolve" in argv


def test_spawn_argv_never_carries_force_or_billing(checkout):
    argv = CommandTable(checkout.cfg()).spawn("/p/a", "forge-new")
    assert argv[1:] == ["spawn", "--root", "/p/a", "--name", "forge-new"]


def test_launch_argv_passes_allow_dirty_base_and_never_force_or_billing(checkout):
    cfg = checkout.cfg()
    table = CommandTable(cfg)
    plan = table.worktree_plan("/p/a", "s1")
    ensure = table.worktree_ensure("/p/a", "s1")
    assert plan == [str(cfg.exe.forge), "worktree", "ensure", "--session", "s1", "--from", "/p/a",
                    "--allow-dirty-base", "--dry-run"]
    assert ensure == plan[:-1] + ["--print-path"]
    assert "--allow-dirty-base" not in table.worktree_plan("/p/a", "s1", allow_dirty_base=False)
    show_ref = table.branch_exists("/p/a", "forge/s1")
    assert show_ref == ["git", "-C", "/p/a", "show-ref", "--verify", "--quiet", "refs/heads/forge/s1"]
    for argv in (plan, ensure, show_ref):
        assert "--force" not in argv and "--allow-api-billing" not in argv


def test_the_g1_test_double_matches_the_real_command_table(checkout):
    from launch_fixtures import FakeCommands

    table, fake = CommandTable(checkout.cfg()), FakeCommands()
    for method in ("worktree_plan", "worktree_ensure"):
        assert getattr(table, method)("/p", "n")[1:] == getattr(fake, method)("/p", "n")[1:]
    assert table.branch_exists("/p", "b") == fake.branch_exists("/p", "b")
    assert table.spawn("/w", "n")[1:] == fake.spawn("/w", "n")[1:]


def test_no_worker_pane_is_ever_a_target(checkout):
    """Every browser message goes to pane 0 via `forge dispatch`, which targets the
    orchestrator by construction (bin/forge:537). Nothing in the table names a pane."""
    table = CommandTable(checkout.cfg())
    for argv in (
        table.message(NAME, ROOT, SID, CREATED, "t", None),
        table.control(NAME, ROOT, SID, CREATED, "pause"),
        table.park(NAME, ROOT, SID, CREATED, slug="s", stage="c", reason="r",
                   pending_ts="T", callback_id="i", callback_sha="h"),
    ):
        assert not any(a in ("--pane", "--worker", "codex-a", "codex-b") for a in argv)


# ── validation ───────────────────────────────────────────────────────────────


def test_the_text_limit_is_sixty_four_kibibytes_of_utf8():
    ok = "é" * (TEXT_MAX_BYTES // 2)
    MessageRequest(request_id="11111111-1111-4111-a111-111111111111", revision=1, text=ok)
    with pytest.raises(ValueError):
        MessageRequest(request_id="11111111-1111-4111-a111-111111111111", revision=1,
                       text=ok + "é")


def test_nul_bytes_are_refused():
    with pytest.raises(ValueError):
        MessageRequest(request_id="11111111-1111-4111-a111-111111111111", revision=1,
                       text="a\x00b")


PROJECT = "p-" + "a" * 12


@pytest.mark.parametrize("name", ["with space", "a/b", "x\x00", "", "z" * 129, "a.b", "a:b", "-lead", "z" * 65])
def test_spawn_names_reject_separators_nul_dots_and_absurd_lengths(name):
    with pytest.raises(ValueError) as excinfo:
        SpawnRequest(request_id="11111111-1111-4111-a111-111111111111", revision=1,
                     project_id=PROJECT, name=name)
    assert "name" in str(excinfo.value)


@pytest.mark.parametrize("name", ["forge-e2e", "a", "_x", "A1_b-2", "z" * 64])
def test_spawn_names_accept_the_launch_charset(name):
    assert SpawnRequest(request_id="11111111-1111-4111-a111-111111111111", revision=1,
                        project_id=PROJECT, name=name).name == name


def test_a_spawn_request_needs_a_project_and_refuses_root_key():
    rid = "11111111-1111-4111-a111-111111111111"
    with pytest.raises(ValueError):
        SpawnRequest(request_id=rid, revision=1)
    with pytest.raises(ValueError):
        SpawnRequest(request_id=rid, revision=1, root_key="o-" + "a" * 32)
    with pytest.raises(ValueError):
        SpawnRequest(request_id=rid, revision=1, project_id=PROJECT, root_key="o-" + "a" * 32)
    with pytest.raises(ValueError):
        SpawnRequest(request_id=rid, revision=1, project_id="/home/me/project")
    assert SpawnRequest(request_id=rid, revision=1, project_id=PROJECT).name is None


def test_the_session_name_pattern_is_the_launch_pattern():
    from forge_web import launch, models
    assert models.SESSION_NAME_RE == launch.NAME_RE.pattern


def test_a_request_body_cannot_name_a_path_cwd_pane_or_executable():
    """Every request model is enumerated: the ONLY path-typed fields anywhere are
    ProjectCreateRequest.directory and ProjectUpdateRequest.directory (models docstring rule 2)."""
    from pydantic import BaseModel

    from forge_web import models

    requests = {name: cls for name, cls in vars(models).items()
                if isinstance(cls, type) and issubclass(cls, BaseModel) and name.endswith("Request")}
    assert {"MessageRequest", "AnswerRequest", "ControlRequest", "AckRequest", "ParkRequest",
            "ResolveRequest", "SpawnRequest", "ProjectCreateRequest", "ProjectUpdateRequest",
            "AssignmentRequest"} <= set(requests)
    pathlike = ("path", "cwd", "pane", "executable", "argv", "root", "root_key", "session", "command",
                "directory", "dir", "folder")
    found = {(name, field) for name, cls in requests.items() for field in cls.model_fields if field in pathlike}
    assert found == {("ProjectCreateRequest", "directory"), ("ProjectUpdateRequest", "directory")}


# ── the child environment at the actual call site ────────────────────────────


async def test_the_child_receives_every_pinned_binary_and_no_routing_variable(checkout, monkeypatch):
    for key in ("TMUX", "TMUX_PANE", "TMUX_SESSION", "FORGE_ROLE", "FORGE_SENDER"):
        monkeypatch.setenv(key, "leaked")
    runner = runner_for(checkout)
    cfg = checkout.cfg()
    rc, _out, _err, _done = await runner.execute([str(cfg.exe.forge), "board", "--json"],
                                                 str(checkout.root))
    assert rc == 0, "the stub exits 97 unless FORGE_WEB_CHILD=1 reached it"
    line = checkout.calls()[-1]
    env = dict(part.split("=", 1) for part in line[line.index("ENV") + 1:] if "=" in part)
    assert env["FORGE_BROKER_BIN"].startswith(str(cfg.checkout))
    assert env["FORGE_CODEX_DOCTOR_BIN"].startswith(str(cfg.checkout))
    assert env["FORGE_IDENTITY_ENFORCE"] == "1"
    for key in ("TMUX", "TMUX_PANE", "TMUX_SESSION", "FORGE_ROLE", "FORGE_SENDER"):
        assert env[key] == ""


# ── lifecycle ────────────────────────────────────────────────────────────────


def make_slow(tmp_path):
    script = tmp_path / "slow"
    script.write_text(
        "#!/bin/bash\n"
        "while [ ! -f \"$1\" ]; do sleep 0.02; done\n"
        "echo 'DISPATCHED @forge-x pane=0 sender=seat'\n"
    )
    script.chmod(0o755)
    return script


def plan_for(argv, *, action="message", lock="s-11111111"):
    return Plan(action=action, argv=argv, cwd="/tmp", lock_key=lock, lock_kind="session")


async def test_a_hanging_child_keeps_the_lock_and_blocks_a_second_action(checkout, tmp_path):
    runner = runner_for(checkout)
    gate = tmp_path / "gate"
    slow = make_slow(tmp_path)

    first = await runner.submit(
        "message",
        {"request_id": "11111111-1111-4111-a111-111111111111", "revision": 1, "text": "a"},
        lambda: plan_for([str(slow), str(gate)]), "s-11111111",
    )
    second = await runner.submit(
        "message",
        {"request_id": "22222222-2222-4222-a222-222222222222", "revision": 1, "text": "b"},
        lambda: plan_for(["/bin/echo", "DISPATCHED @forge-x pane=0 sender=seat"]), "s-11111111",
    )
    await asyncio.sleep(0.2)
    assert runner.operation(second.operation_id).state is OperationState.QUEUED, (
        "the second action must wait for the first child to EXIT, not for its request"
    )
    gate.write_text("go")
    for _ in range(200):
        if runner.operation(second.operation_id).state is OperationState.EXITED:
            break
        await asyncio.sleep(0.05)
    assert runner.operation(first.operation_id).state is OperationState.EXITED
    assert runner.operation(second.operation_id).state is OperationState.EXITED


async def test_a_client_disconnect_releases_nothing(checkout, tmp_path):
    """The handler returning is the ONLY thing a disconnect can affect; the operation task
    owns the lock and is not cancelled with the request."""
    runner = runner_for(checkout)
    gate = tmp_path / "gate"
    receipt = await runner.submit(
        "message",
        {"request_id": "11111111-1111-4111-a111-111111111111", "revision": 1, "text": "a"},
        lambda: plan_for([str(make_slow(tmp_path)), str(gate)]), "s-11111111",
    )
    del receipt                                   # the "client" goes away
    await asyncio.sleep(0.2)
    assert runner._session_locks["s-11111111"].locked() is True
    gate.write_text("go")
    await asyncio.sleep(0.4)


async def test_read_collection_never_contends_for_the_mutation_lock(checkout, tmp_path):
    runner = runner_for(checkout)
    gate = tmp_path / "gate"
    await runner.submit(
        "message",
        {"request_id": "11111111-1111-4111-a111-111111111111", "revision": 1, "text": "a"},
        lambda: plan_for([str(make_slow(tmp_path)), str(gate)]), "s-11111111",
    )
    await asyncio.sleep(0.15)
    # A read is a pure dict lookup; it must complete while the mutation lock is held.
    assert runner.operation("nope").state is OperationState.UNKNOWN
    gate.write_text("go")
    await asyncio.sleep(0.3)


async def test_a_refused_precondition_launches_nothing(checkout):
    runner = ActionRunner(
        checkout.cfg(), receipts=ReceiptStore(), sampler=BoardSampler(),
        live_identity=_alive, mutations_enabled=lambda: (False, "read-only mode"),
    )
    before = len(checkout.calls())
    with pytest.raises(ActionRefused) as excinfo:
        await runner.submit(
            "message",
            {"request_id": "11111111-1111-4111-a111-111111111111", "revision": 1, "text": "a"},
            lambda: plan_for(["/bin/echo", "x"]), "s-11111111",
        )
    assert excinfo.value.code == "mutations_disabled"
    assert len(checkout.calls()) == before


async def test_output_is_bounded_for_the_receipt_but_the_child_is_fully_drained(checkout, tmp_path):
    chatty = tmp_path / "chatty"
    chatty.write_text("#!/bin/bash\nfor i in $(seq 1 3000); do echo \"line $i padding\"; done\n")
    chatty.chmod(0o755)
    runner = runner_for(checkout)
    receipt = await runner.submit(
        "message",
        {"request_id": "11111111-1111-4111-a111-111111111111", "revision": 1, "text": "a"},
        lambda: plan_for([str(chatty)]), "s-11111111",
    )
    for _ in range(200):
        if runner.operation(receipt.operation_id).state is OperationState.EXITED:
            break
        await asyncio.sleep(0.05)
    final = runner.operation(receipt.operation_id)
    assert final.rc == 0, "a chatty child must EXIT, not block on a full pipe"
    assert len(final.stdout) <= OUTPUT_CAPTURE_MAX and final.truncated_output


# ── outcome components ───────────────────────────────────────────────────────


def test_delivered_and_cleanup_are_independent_components():
    ok = parse_dispatch("DISPATCHED @forge-x pane=0 sender=seat answers=ask-1\n",
                        "forge: consume ask=ask-1 slug=s stage=coding cleanup=failed\n",
                        0, True)
    assert ok.delivered is True and ok.cleanup == "failed"
    assert ok.offers_redispatch is False, "cleanup failure must NOT offer a redispatch"

    lost = parse_dispatch("", "injection failed (forge-bridge send)\n", 1, True)
    assert lost.delivered is False and lost.offers_redispatch is True


def test_a_missing_cleanup_token_on_an_answer_is_unknown_not_not_applicable():
    result = parse_dispatch("DISPATCHED @forge-x pane=0 sender=seat\n", "", 0, True)
    assert result.cleanup == "unknown"


@pytest.mark.parametrize(
    "line,expected,lock",
    [
        ("PARKED slug=s stage=coding lock_release_state=released parked_at=T", "parked", "released"),
        ("PARK PARTIAL slug=s stage=coding lock_release_state=failed — parked record stands",
         "partial", "failed"),
        ("PARK NOOP slug=s stage=coding reason=no-blocked-callback", "noop", None),
        ("PARK RESOLVED slug=s stage=coding", "resolved", None),
    ],
)
def test_every_park_receipt_shape_is_recognised(line, expected, lock):
    components = parse_park(line + "\n", "")
    assert components.park_result == expected
    assert components.lock_release_state == lock


def test_finalize_ready_and_deferred_are_preserved():
    assert parse_park("PARK_RESOLVED FINALIZE_READY slug=s stage=verify\n", "").finalize == "ready"
    assert parse_park("", "PARK_RESOLVED FINALIZE_DEFERRED slug=s stage=verify (retry)\n"
                      ).finalize == "deferred"


@pytest.mark.parametrize(
    "out,err,expected",
    [
        ("SPAWNED @forge-new root=/p/a (stamps set; board via forge-watch)\n", "", "spawned"),
        ("ENSURE @forge-x (already active at /p/a, 5 panes) — no-op\n", "", "ensured"),
        ("SPAWNED @forge-new root=/p/a\n",
         "forge: spawn — WARNING: forge-new has 1 panes after populate (expected 5).\n",
         "partial"),
        ("PLAN ATTACH session=forge-x root=/p/a billing=OK\n", "", "plan"),
        ("SPAWNED @forge-new root=/p/a\n", "PANES-NOT-READY @forge-new 3:codex-a:unrecognised\n", "partial"),
    ],
)
def test_every_spawn_receipt_shape_is_recognised(out, err, expected):
    assert parse_spawn(out, err).spawn_result == expected


def test_spawn_summaries_cover_the_launch_outcomes_and_drop_the_old_worktree_claim():
    from forge_web.actions import _spawn_summary
    from forge_web.models import OutcomeComponents

    assert _spawn_summary(OutcomeComponents(spawn_result="refused_reuse"), 0) == \
        "A session was already there; nothing new was started."
    assert "already running" in _spawn_summary(OutcomeComponents(spawn_result="already_running"), 0)
    assert "No worktree was created implicitly" not in _spawn_summary(OutcomeComponents(spawn_result="partial"), 4)


# ── project launches through the real ActionRunner ───────────────────────────


async def _finished(runner, receipt):
    for _ in range(400):
        current = runner.operation(receipt.operation_id)
        if current.state not in (OperationState.QUEUED, OperationState.RUNNING):
            return current
        await asyncio.sleep(0.05)
    raise AssertionError("launch never finished")


def _launch_plan(store, record, name=None):
    from forge_web.launch import LaunchSpec
    from forge_web.projects import effective_repo_id

    return Plan(action="spawn", argv=[], cwd=record.directory, lock_kind="root",
                lock_key="project:" + effective_repo_id(record),
                launch=LaunchSpec(project_id=record.id, requested_name=name, store=store))


async def test_a_launch_plan_takes_the_early_branch_and_fills_typed_components(checkout, tmp_path):
    import os

    from forge_web.projects import ProjectStore
    from launch_fixtures import git_project, install_launch_stub

    install_launch_stub(checkout)
    base = tmp_path.resolve()
    store = ProjectStore(base / "p.json")
    record = store.create("alpha", str(git_project(base / "alpha")))
    runner = runner_for(checkout)
    receipt = await runner.submit("spawn", {"request_id": "11111111-1111-4111-a111-111111111111", "revision": 0},
                                  lambda: _launch_plan(store, record), None)
    final = await _finished(runner, receipt)
    assert final.state is OperationState.EXITED and final.rc == 0
    assert final.components.spawn_result == "spawned" and final.components.launch_session == "alpha-1"
    assert os.path.isdir(final.components.launch_root)
    assert final.components.worktree_resumed is False and final.components.source_untracked == 0
    assert final.summary.startswith("Started alpha-1 in a new worktree at ")
    verbs = [c[1:3] for c in checkout.calls() if c[1] in ("worktree", "spawn")]
    assert verbs == [["worktree", "ensure"], ["worktree", "ensure"], ["spawn", "--root"]]
    assert "[forge worktree --dry-run]" in final.stdout and "[forge spawn]" in final.stdout


async def test_a_qualified_host_reply_marks_the_receipt_uncertain(checkout, tmp_path, monkeypatch):
    from forge_web.projects import ProjectStore
    from launch_fixtures import git_project, install_launch_stub

    install_launch_stub(checkout)
    monkeypatch.setenv("LAUNCH_STUB_SPAWN_JSON", "1")
    base = tmp_path.resolve()
    store = ProjectStore(base / "p.json")
    record = store.create("alpha", str(git_project(base / "alpha")))
    runner = runner_for(checkout)
    receipt = await runner.submit("spawn", {"request_id": "11111111-1111-4111-a111-111111111111", "revision": 0},
                                  lambda: _launch_plan(store, record), None)
    final = await _finished(runner, receipt)
    assert final.state is OperationState.EXITED and final.rc == 0
    assert final.components.spawn_result is None and final.components.launch_session is None
    assert "could not be confirmed" in final.summary and "No session was started" not in final.summary
    assert final.uncertainty, "the receipt renders as 'check the result', never as done"


async def test_two_concurrent_launches_serialise_on_the_project_lock(checkout, tmp_path, monkeypatch):
    from forge_web.projects import ProjectStore
    from launch_fixtures import git_project, install_launch_stub

    install_launch_stub(checkout)
    monkeypatch.setenv("LAUNCH_STUB_SPAWN_SLEEP", "0.4")
    base = tmp_path.resolve()
    store = ProjectStore(base / "p.json")
    record = store.create("alpha", str(git_project(base / "alpha")))
    runner = runner_for(checkout)
    first, second = await asyncio.gather(
        runner.submit("spawn", {"request_id": "11111111-1111-4111-a111-111111111111", "revision": 0},
                      lambda: _launch_plan(store, record), None),
        runner.submit("spawn", {"request_id": "22222222-2222-4222-a222-222222222222", "revision": 0},
                      lambda: _launch_plan(store, record), None))
    done = [await _finished(runner, first), await _finished(runner, second)]
    assert sorted(r.components.launch_session for r in done) == ["alpha-1", "alpha-2"]
    assert len({r.components.launch_root for r in done}) == 2
    lines = ["\t".join(c) for c in checkout.calls()]
    ensures = [i for i, line in enumerate(lines) if "--print-path" in line]
    spawned = [i for i, line in enumerate(lines) if "spawn-done" in line]
    assert len(ensures) == 2 and len(spawned) == 2
    assert ensures[1] > spawned[0], "the second ensure starts only after the first spawn EXITED (C3)"


async def test_a_launch_refusal_is_a_refused_receipt_with_typed_components(checkout, tmp_path):
    from forge_web.projects import ProjectStore
    from launch_fixtures import git_project, install_launch_stub

    install_launch_stub(checkout)
    base = tmp_path.resolve()
    store = ProjectStore(base / "p.json")
    record = store.create("alpha", str(git_project(base / "alpha")))
    checkout.set_sessions([("busy", str(base), "$9", "1700000000")])
    runner = runner_for(checkout)
    receipt = await runner.submit("spawn", {"request_id": "11111111-1111-4111-a111-111111111111", "revision": 0},
                                  lambda: _launch_plan(store, record, "busy"), None)
    final = await _finished(runner, receipt)
    assert final.state is OperationState.REFUSED
    assert final.components.spawn_result == "already_running" and final.components.launch_root == str(base)
    assert [c for c in checkout.calls() if c[1] in ("worktree", "spawn")] == []

def test_clear_types_the_fixed_command_into_pane_zero_of_the_resolved_session(checkout):
    from forge_web.actions import CLEAR_TEXT
    cfg = checkout.cfg()
    argv = CommandTable(cfg).clear(SID)
    target = "%s:0.0" % SID
    assert argv[0] == str(cfg.exe.tmux)
    assert argv[argv.index("-l") + 1] == CLEAR_TEXT == "/clear"
    assert argv[-3:] == ["-t", target, "Enter"]
    assert all(a == target for i, a in enumerate(argv) if argv[i - 1] == "-t")


def test_answer_terminal_sends_only_the_digit_and_no_enter(checkout):
    cfg = checkout.cfg()
    argv = CommandTable(cfg).answer_terminal(SID, "2")
    target = "%s:0.0" % SID
    assert argv[0] == str(cfg.exe.tmux)
    assert argv[argv.index("-l") + 1] == "2"
    # No trailing "Enter": an unneeded Enter could land on a later, unrelated dialog.
    assert "Enter" not in argv
    assert argv[-4:] == ["-t", target, "-l", "2"]
    assert all(a == target for i, a in enumerate(argv) if argv[i - 1] == "-t")


def test_pane_context_is_normalised_to_percent_used():
    from forge_web.panes import parse_context
    assert parse_context("stuff\n  [Opus 5.5] ctx: 91k (9%)\n  auto mode on\n") == (9, "91k")
    assert parse_context("› Ask Codex\n  GPT high · Context 42% left · ~/x\n") == (58, None)
    assert parse_context("$ ls\nfile\n") == (None, None)
    assert parse_context("") == (None, None)


# ── answer-terminal screen check (review finding 1c) ─────────────────────────


def test_option_visible_matches_a_numbered_selector_row():
    from forge_web.panes import option_visible
    screen = "Pick one:\n  1. Yes, proceed\n  2. No, cancel\n"
    assert option_visible(screen, 1, "Yes, proceed") is True
    assert option_visible(screen, 2, "No, cancel") is True
    assert option_visible(screen, 1, "No, cancel") is False       # wrong option/label pairing
    assert option_visible(screen, 2, "Yes, proceed") is False


def test_option_visible_tolerates_a_cursor_glyph_and_wrapping():
    from forge_web.panes import option_visible
    # A selection cursor before the number, and the label's tail wrapped to its own line by
    # a narrow terminal: only a short, whitespace-collapsed PREFIX is required.
    screen = "❯ 1. This option's label is long enough to\nwrap onto a second physical line\n"
    assert option_visible(screen, 1, "This option's label is long enough to wrap onto a second physical line") is True


def test_option_visible_fails_closed():
    from forge_web.panes import option_visible
    assert option_visible(None, 1, "Yes") is False                # capture error
    assert option_visible("", 1, "Yes") is False                  # empty capture
    assert option_visible("  1. Yes\n", 1, "") is False            # no label to prove
    assert option_visible("  1. Yes\n", 2, "Yes") is False         # no matching line
    assert option_visible("  1. Yes\n", 9, "Yes") is False         # out of the 1-8 selector range


def test_capture_pane0_reads_the_fake_tmux_screen(checkout):
    from forge_web.panes import capture_pane0
    checkout.set_screen(["  1. Yes"])
    screen = capture_pane0(checkout.cfg(), "%s:0.0" % SID)
    assert screen is not None and "1. Yes" in screen


def test_capture_pane0_fails_closed_on_a_nonzero_exit(checkout, monkeypatch):
    from forge_web.panes import capture_pane0
    checkout.set_screen(["  1. Yes"])
    monkeypatch.setenv("FAKE_TMUX_RC", "1")
    checkout.env["FAKE_TMUX_RC"] = "1"
    assert capture_pane0(checkout.cfg(), "%s:0.0" % SID) is None
