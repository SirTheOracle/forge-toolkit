"""launch.launch(): the project launch sequence (plan §3.4), driven through ToolSim."""

from __future__ import annotations

import ast
import os
from pathlib import Path

import pytest

from forge_web import launch as launch_module
from forge_web import repo_identity
from forge_web.actions import OUTPUT_CAPTURE_MAX
from forge_web.launch import (
    HEAD_DRY_RUN,
    HEAD_ENSURE,
    HEAD_SHOW_REF,
    HEAD_SPAWN,
    LaunchSpec,
    choose_placement,
    classify_spawn,
    divergence_sentence,
    parse_plan,
    slug,
)
from forge_web.projects import ProjectStore
from launch_fixtures import FakeRunner, ToolSim, make_repo, verbs


@pytest.fixture(autouse=True)
def _fresh_memo():
    repo_identity.clear_cache()
    yield
    repo_identity.clear_cache()


@pytest.fixture
def base(tmp_path: Path) -> Path:
    return Path(os.path.realpath(tmp_path))


@pytest.fixture
def world(base, checkout, monkeypatch):
    """A real git project saved in a real ProjectStore, and a ToolSim for every child."""
    repo = make_repo(base / "alpha")
    store = ProjectStore(base / "projects.json")
    record = store.create("alpha", str(repo))
    sim = ToolSim(repo=repo)
    monkeypatch.setattr(launch_module, "_inventory", sim.inventory)
    runner = FakeRunner(checkout.cfg(), sim)

    async def go(name: str | None = None, project_id: str | None = None):
        return await launch_module.launch(runner, LaunchSpec(project_id or record.id, name, store))

    return {"repo": repo, "store": store, "record": record, "sim": sim, "go": go, "runner": runner}


def child_calls(sim: ToolSim) -> list[list[str]]:
    return [c for c in sim.calls if c[:2] != ["tmux", "list-sessions"]]


# ── argv order and flags ─────────────────────────────────────────────────────


async def test_generated_name_argv_order_and_flags(world):
    result = await world["go"]()
    assert result.state == "exited" and result.components["spawn_result"] == "spawned"
    assert verbs(world["sim"].calls) == ["list-sessions", "dry-run", "list-sessions", "ensure", "spawn"]
    dry, ensure, spawn = child_calls(world["sim"])
    assert "--allow-dirty-base" in dry and "--allow-dirty-base" in ensure
    for argv in child_calls(world["sim"]):
        assert "--force" not in argv and "--allow-api-billing" not in argv
    assert spawn[spawn.index("--name") + 1] == "alpha-1"
    assert spawn[spawn.index("--root") + 1] == str(world["sim"].path_for("alpha-1"))


async def test_a_start_queued_before_its_project_moved_repositories_is_refused(world, base):
    record = world["record"]
    pinned = LaunchSpec(record.id, None, world["store"], repo_id=str(base / "elsewhere" / ".git"))
    result = await launch_module.launch(FakeRunnerFor(world), pinned)
    assert result.state == "refused" and "moved to a different Git repository" in result.summary
    assert child_calls(world["sim"]) == [] and world["sim"].calls == [], "nothing ran, not even tmux"
    same = LaunchSpec(record.id, None, world["store"], repo_id=record.repo_id)
    assert (await launch_module.launch(FakeRunnerFor(world), same)).state == "exited"


def FakeRunnerFor(world):
    return world["runner"]


async def test_requested_unregistered_name_runs_show_ref_between_the_inventories_and_ensure(world):
    result = await world["go"]("mine")
    assert verbs(world["sim"].calls) == ["list-sessions", "dry-run", "list-sessions", "show-ref", "ensure", "spawn"]
    show_ref = child_calls(world["sim"])[1]
    assert show_ref == ["git", "-C", str(world["repo"]), "show-ref", "--verify", "--quiet", "refs/heads/forge/mine"]
    assert result.components["launch_session"] == "mine"
    assert result.summary.startswith("Started mine in a new worktree at %s." % world["sim"].path_for("mine"))


# ── generated names ──────────────────────────────────────────────────────────


async def test_generated_names_skip_live_existing_registered_loose_and_packed(world, base):
    sim, repo = world["sim"], world["repo"]
    sim.live("alpha-1", base / "elsewhere")                                # a live name
    sim.path_for("alpha-2").mkdir(parents=True)                            # an existing path
    alias = base / "alias"
    alias.symlink_to(repo, target_is_directory=True)
    sim.register("alpha-3", via=alias / ".forge-worktrees" / "alpha-alpha-3", make_dir=False)  # realpath compare
    (sim.common / "refs" / "heads" / "forge").mkdir(parents=True, exist_ok=True)
    (sim.common / "refs" / "heads" / "forge" / "alpha-4").write_text("0" * 40 + "\n")  # loose branch
    with open(sim.common / "packed-refs", "a") as packed:
        packed.write("%s refs/heads/forge/alpha-5\n" % ("1" * 40))         # packed branch
    result = await world["go"]()
    assert result.components["launch_session"] == "alpha-6"
    assert verbs(sim.calls).count("dry-run") == 1, "the first three candidates were taken: still ONE probe"
    assert "show-ref" not in verbs(sim.calls), "generated names never ask git"


async def test_probe_rc4_without_plan_lines_moves_to_the_next_generated_name(world):
    sim = world["sim"]
    sim.path_for("alpha-1").mkdir(parents=True)                            # not a worktree
    result = await world["go"]()
    assert verbs(sim.calls) == ["list-sessions", "dry-run", "dry-run", "list-sessions", "ensure", "spawn"]
    assert result.components["launch_session"] == "alpha-2"


async def test_five_unusable_probes_refuse(world):
    for n in range(1, 6):
        world["sim"].path_for("alpha-%d" % n).mkdir(parents=True)
    result = await world["go"]()
    assert result.state == "refused" and verbs(world["sim"].calls).count("dry-run") == 5
    assert "ensure" not in verbs(world["sim"].calls)


async def test_a_suffix_assertion_failure_creates_nothing(world):
    world["sim"].overrides["dry-run"] = lambda argv: (
        0, "PLAN worktree=/elsewhere/other\nPLAN branch=forge/other\n"
           "PLAN divergence tracked_dirty=no untracked=0 ahead=0\n", "")
    result = await world["go"]()
    assert result.state == "exited" and "unexpected plan output" in result.summary
    assert verbs(world["sim"].calls) == ["list-sessions", "dry-run"]


async def test_reftable_refuses_a_generated_name(world):
    (world["sim"].common / "reftable").mkdir()
    result = await world["go"]()
    assert result.state == "refused" and "reftable; type a session name" in result.summary
    assert child_calls(world["sim"]) == []


async def test_an_empty_slug_becomes_session(world, base):
    repo = make_repo(base / "punct")
    record = world["store"].create("!!!", str(repo))
    world["sim"].repo = repo
    result = await world["go"](project_id=record.id)
    assert result.components["launch_session"] == "session-1"


def test_slug_rules():
    assert slug("Forge Toolkit (live)") == "Forge-Toolkit-live"
    assert slug("--x--") == "x" and slug("") == "session" and slug("...") == "session"
    assert len(slug("a" * 200)) <= 60


# ── requested names (C11) ────────────────────────────────────────────────────


async def test_a_typed_registered_name_resumes_its_worktree(world):
    sim = world["sim"]
    wt = sim.register("old")
    result = await world["go"]("old")
    assert result.state == "exited"
    assert result.components["worktree_resumed"] is True and result.components["branch_adopted"] is False
    assert result.summary.startswith("Resumed existing worktree %s for session old." % wt)
    assert verbs(sim.calls) == ["list-sessions", "dry-run", "list-sessions", "ensure", "spawn"], "no show-ref"


async def test_a_typed_live_name_is_already_running_and_no_child_runs(world, base):
    session = world["sim"].live("busy", base / "somewhere")
    result = await world["go"]("busy")
    assert result.state == "refused"
    assert result.components == {"spawn_result": "already_running", "launch_session": "busy",
                                 "launch_root": session.root}
    assert result.summary == "Session busy is already running; nothing was started."
    assert verbs(world["sim"].calls) == ["list-sessions"]


async def test_a_name_that_goes_live_during_the_probe_is_already_running(world, base):
    sim = world["sim"]

    def dry(argv):
        sim.live("racer", base / "x")
        sim.overrides.pop("dry-run")
        return sim.reply(argv)

    sim.overrides["dry-run"] = dry
    result = await world["go"]("racer")
    assert result.components["spawn_result"] == "already_running"
    assert verbs(sim.calls) == ["list-sessions", "dry-run", "list-sessions"]


async def test_a_worktree_occupied_by_another_live_session_is_refused(world):
    sim = world["sim"]
    wt = sim.register("old")
    sim.live("someone-else", wt)
    result = await world["go"]("old")
    assert result.state == "refused" and "is in use by session someone-else" in result.summary
    assert "ensure" not in verbs(sim.calls)


async def test_a_registered_name_whose_folder_is_gone_is_refused(world):
    sim = world["sim"]
    sim.register("ghost", make_dir=False)
    result = await world["go"]("ghost")
    assert result.state == "refused" and "git worktree prune" in result.summary
    assert "ensure" not in verbs(sim.calls)


async def test_an_unregistered_folder_at_the_typed_path_is_refused(world):
    world["sim"].path_for("taken").mkdir(parents=True)
    result = await world["go"]("taken")
    assert result.state == "refused" and "a folder already exists" in result.summary
    assert verbs(world["sim"].calls) == ["list-sessions", "dry-run"]


async def test_an_existing_branch_is_adopted(world):
    world["sim"].show_ref_rc = 0
    result = await world["go"]("feature")
    assert result.components["branch_adopted"] is True and result.components["worktree_resumed"] is False
    assert result.summary.startswith("Started feature in a new worktree on existing branch forge/feature.")


async def test_reftable_with_no_loose_or_packed_ref_still_adopts_through_git(world):
    """Reviewer blocker 3: file reads cannot see a reftable ref; git show-ref can."""
    sim = world["sim"]
    (sim.common / "reftable").mkdir()
    sim.show_ref_rc = 0
    assert not launch_module.branch_exists_files(str(sim.common), "forge/rt")
    result = await world["go"]("rt")
    assert result.components["branch_adopted"] is True
    assert "on existing branch" in result.summary


async def test_show_ref_rc1_is_a_fresh_worktree(world):
    world["sim"].show_ref_rc = 1
    result = await world["go"]("fresh")
    assert result.components["branch_adopted"] is False and result.components["worktree_resumed"] is False
    assert result.summary.startswith("Started fresh in a new worktree at")


async def test_show_ref_other_rc_fails_closed(world):
    world["sim"].show_ref_rc = 128
    result = await world["go"]("unsure")
    assert result.state == "refused" and "could not determine whether branch forge/unsure exists" in result.summary
    assert "ensure" not in verbs(world["sim"].calls) and "spawn" not in verbs(world["sim"].calls)


async def test_a_show_ref_spawn_error_fails_closed(world):
    def boom(_argv):
        raise OSError("git: not found")
    world["sim"].overrides["show-ref"] = boom
    result = await world["go"]("nogit")
    assert result.state == "refused" and "could not determine" in result.summary


@pytest.mark.parametrize("bad", ["a.b", "a:b", "-lead", "with space", "x" * 65])
async def test_an_invalid_typed_name_is_refused_before_any_child(world, bad):
    result = await world["go"](bad)
    assert result.state == "refused" and child_calls(world["sim"]) == []


# ── receipt output ───────────────────────────────────────────────────────────


async def test_combined_output_keeps_the_last_8k_and_flags_truncation(world):
    sim = world["sim"]
    plain = ToolSim(repo=sim.repo)

    def dry(argv):
        rc, out, _err = plain.reply(argv)
        return rc, out, "d" * 6144

    sim.overrides["dry-run"] = dry
    sim.spawn_reply = lambda name, root: (0, "SPAWNED @%s\n" % name, "s" * 4095 + "Z")
    result = await world["go"]()
    assert len(result.stderr.encode()) == OUTPUT_CAPTURE_MAX
    assert result.stderr.endswith("Z") and result.truncated_output is True
    assert result.components["spawn_result"] == "spawned"


async def test_small_output_keeps_every_section_header_in_order(world):
    world["sim"].show_ref_rc = 1
    result = await world["go"]("ordered")
    for stream in (result.stdout, result.stderr):
        positions = [stream.index(h) for h in (HEAD_DRY_RUN, HEAD_SHOW_REF, HEAD_ENSURE, HEAD_SPAWN)]
        assert positions == sorted(positions)
    assert result.truncated_output is False


# ── outcomes ─────────────────────────────────────────────────────────────────


async def test_ensure_at_spawn_is_refused_reuse(world):
    world["sim"].spawn_reply = lambda name, root: (0, "ENSURE @other (already active at %s, 5 panes) — no-op\n" % root, "")
    result = await world["go"]()
    assert result.components["spawn_result"] == "refused_reuse"
    assert result.summary == "A session was already there; nothing new was started."
    assert "launch_session" not in result.components


async def test_on_spawn_failed_is_partial_and_names_the_session(world):
    world["sim"].spawn_reply = lambda name, root: (
        4, "", "forge: spawn — on_spawn FAILED (exit 1) for %s; the headless session is ALIVE\n" % name)
    result = await world["go"]()
    assert result.rc == 4 and result.components["spawn_result"] == "partial"
    assert result.components["launch_session"] == "alpha-1"
    assert "Do not start it again; open it." in result.summary


async def test_partial_markers_win_over_spawned(world):
    world["sim"].spawn_reply = lambda name, root: (
        0, "SPAWNED @%s root=%s\n" % (name, root),
        "forge: spawn — WARNING: %s has 1 panes after populate (expected 5).\n" % name)
    result = await world["go"]()
    assert result.components["spawn_result"] == "partial" and result.components["launch_session"] == "alpha-1"
    assert result.summary.startswith("Session alpha-1 is alive but its panes did not finish starting.")


async def test_a_spawn_that_exits_before_creating_names_the_leftover_worktree(world):
    world["sim"].spawn_reply = lambda name, root: (3, "", "forge: RUNTIME_INVENTORY_DRIFT\n")
    result = await world["go"]()
    wt = world["sim"].path_for("alpha-1")
    assert result.state == "exited" and result.rc == 3 and "spawn_result" not in result.components
    assert result.summary == ("No session was started. The worktree %s exists and is unused. The next "
                              "generated name will skip it; type alpha-1 to resume it." % wt)


async def test_a_qualified_route_json_reply_is_unconfirmed_not_not_started(world):
    world["sim"].spawn_reply = lambda name, root: (
        0, '{"admission": "verified", "role": "orchestrator", "session": "%s"}\n' % name, "")
    result = await world["go"]()
    wt = world["sim"].path_for("alpha-1")
    assert result.state == "exited" and result.rc == 0 and "spawn_result" not in result.components
    assert "No session was started" not in result.summary
    assert "launch_session" not in result.components
    assert result.summary == ("Session alpha-1 could not be confirmed: forge spawn exited 0 through the "
                              "qualified orchestrator route without printing SPAWNED @alpha-1. Check the "
                              "session list for %s before starting it again." % wt)
    assert result.uncertainty and "alpha-1" in result.uncertainty


async def test_a_json_reply_with_a_failing_rc_is_still_not_started(world):
    world["sim"].spawn_reply = lambda name, root: (3, '{"status": "error"}\n', "")
    result = await world["go"]()
    assert result.summary.startswith("No session was started.") and not result.uncertainty


async def test_a_failed_ensure_never_spawns(world):
    world["sim"].overrides["ensure"] = lambda argv: (4, "", "forge worktree: could not create\n")
    result = await world["go"]()
    assert result.state == "exited" and "the worktree could not be prepared" in result.summary
    assert "spawn" not in verbs(world["sim"].calls)


async def test_an_ensure_that_prints_another_path_never_spawns(world, base):
    (base / "decoy").mkdir()
    world["sim"].overrides["ensure"] = lambda argv: (0, "%s\n" % (base / "decoy"), "")
    result = await world["go"]()
    assert "the worktree could not be prepared" in result.summary
    assert "spawn" not in verbs(world["sim"].calls)


@pytest.mark.parametrize("states", [["unavailable"], ["ok", "unavailable"]])
async def test_tmux_unavailable_refuses(world, states):
    world["sim"].inventory_states = list(states)
    result = await world["go"]()
    assert result.state == "refused" and "cannot be proven free" in result.summary
    assert "ensure" not in verbs(world["sim"].calls)


async def test_a_project_deleted_before_the_lock_is_refused(world):
    world["store"].delete(world["record"].id)
    result = await world["go"]()
    assert result.state == "refused" and "the project no longer exists" in result.summary
    assert world["sim"].calls == []


async def test_a_project_whose_directory_vanished_or_lost_git_is_refused(world):
    import shutil
    shutil.rmtree(world["repo"] / ".git")
    result = await world["go"]()
    assert result.state == "refused" and "no longer in a Git repository" in result.summary
    shutil.rmtree(world["repo"])
    result = await world["go"]()
    assert result.state == "refused" and "is missing" in result.summary


async def test_two_launches_in_one_project_give_two_sessions_at_two_worktrees(world):
    first = await world["go"]()
    second = await world["go"]()
    assert first.components["launch_session"] == "alpha-1" and second.components["launch_session"] == "alpha-2"
    assert first.components["launch_root"] != second.components["launch_root"]
    assert all(os.path.isdir(r.components["launch_root"]) for r in (first, second))


# ── C9 ───────────────────────────────────────────────────────────────────────


async def test_c9_dirty_and_ahead_are_reported(world):
    world["sim"].divergence = ("yes", 0, 2)
    result = await world["go"]()
    assert result.components["spawn_result"] == "spawned"
    assert result.components["source_tracked_dirty"] is True and result.components["source_ahead"] == 2
    assert "Uncommitted changes and 2 commit(s) ahead in the project directory were not carried" in result.summary


async def test_c9_untracked_only_is_reported(world):
    world["sim"].divergence = ("no", 3, 0)
    result = await world["go"]()
    assert result.components["spawn_result"] == "spawned" and result.components["source_untracked"] == 3
    assert "3 untracked file(s)" in result.summary and "were not carried" in result.summary


async def test_c9_clean_source_reports_nothing(world):
    result = await world["go"]()
    assert "were not carried" not in result.summary
    assert (result.components["source_tracked_dirty"], result.components["source_untracked"],
            result.components["source_ahead"]) == (False, 0, 0)


async def test_c9_reported_on_refused_reuse(world):
    world["sim"].divergence = ("yes", 0, 0)
    world["sim"].spawn_reply = lambda name, root: (0, "ENSURE @other (already active at %s, 5 panes) — no-op\n" % root, "")
    result = await world["go"]()
    assert result.components["spawn_result"] == "refused_reuse"
    assert result.summary == ("A session was already there; nothing new was started. Uncommitted "
                              "changes in the project directory were not carried into the worktree.")


async def test_c9_reported_on_not_started(world):
    world["sim"].divergence = ("yes", 0, 0)
    world["sim"].spawn_reply = lambda name, root: (3, "", "forge: RUNTIME_INVENTORY_DRIFT\n")
    result = await world["go"]()
    wt = world["sim"].path_for("alpha-1")
    assert result.state == "exited" and result.rc == 3 and "spawn_result" not in result.components
    assert result.summary == ("No session was started. The worktree %s exists and is unused. The next "
                              "generated name will skip it; type alpha-1 to resume it. Uncommitted "
                              "changes in the project directory were not carried into the worktree." % wt)


def test_divergence_sentence_order():
    assert divergence_sentence(True, 1, 2) == ("Uncommitted changes, 1 untracked file(s) and 2 commit(s) "
                                              "ahead in the project directory were not carried into the worktree.")
    assert divergence_sentence(False, 0, 0) == ""


# ── C7: the single placement switch ──────────────────────────────────────────


def test_choose_placement_worktree_always_worktree(monkeypatch):
    monkeypatch.setattr(launch_module, "PLACEMENT", "worktree")
    assert choose_placement("/p", []) == "worktree"
    assert choose_placement("/p", ["/elsewhere"]) == "worktree"


def test_choose_placement_root_when_free(monkeypatch, base):
    monkeypatch.setattr(launch_module, "PLACEMENT", "root_when_free")
    assert choose_placement(str(base), []) == "root"
    assert choose_placement(str(base), [str(base / "x")]) == "root"
    assert choose_placement(str(base), [str(base)]) == "worktree"


def test_choose_placement_rejects_an_unknown_value(monkeypatch):
    monkeypatch.setattr(launch_module, "PLACEMENT", "sometimes")
    with pytest.raises(ValueError):
        choose_placement("/p", [])


def test_the_default_is_reading_a_and_placement_is_read_in_exactly_one_place():
    assert launch_module.PLACEMENT == "worktree"
    tree = ast.parse(Path(launch_module.__file__).read_text())
    loads = [node for node in ast.walk(tree) if isinstance(node, ast.Name) and node.id == "PLACEMENT"
             and isinstance(node.ctx, ast.Load)]
    assert len(loads) == 1
    owner = next(fn for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef) and fn.name == "choose_placement")
    assert any(node is loads[0] for node in ast.walk(owner))


async def test_root_placement_is_refused_with_nothing_run(world, monkeypatch):
    monkeypatch.setattr(launch_module, "PLACEMENT", "root_when_free")
    result = await world["go"]()
    assert result.state == "refused" and "project root is not enabled" in result.summary
    assert child_calls(world["sim"]) == []


async def test_root_when_free_with_an_occupied_root_still_launches_in_a_worktree(world, monkeypatch):
    monkeypatch.setattr(launch_module, "PLACEMENT", "root_when_free")
    world["sim"].live("at-root", world["repo"])
    result = await world["go"]()
    assert result.components["spawn_result"] == "spawned"


# ── parsers ──────────────────────────────────────────────────────────────────


def test_parse_plan_strips_the_probe_from_path_and_branch():
    out = ("PLAN worktree=/r/.forge-worktrees/r-x1\nPLAN branch=forge/x1\n"
           "PLAN divergence tracked_dirty=yes untracked=4 ahead=1\n")
    info = parse_plan(out, "x1")
    assert (info.path_stem, info.branch_stem) == ("/r/.forge-worktrees/r-", "forge/")
    assert (info.tracked_dirty, info.untracked, info.ahead) == (True, 4, 1)
    assert parse_plan(out, "x2") is None
    assert parse_plan(out.replace("PLAN divergence", "PLAN other"), "x1") is None


def test_classify_spawn():
    assert classify_spawn("SPAWNED @c root=/w\n", "", "c") == "spawned"
    assert classify_spawn("SPAWNED @c\n", "forge: spawn — WARNING: c has 1 panes after populate\n", "c") == "partial"
    assert classify_spawn("ENSURE @x (raced; now active at /w) — no-op\n", "", "c") == "refused_reuse"
    assert classify_spawn("", "die\n", "c") == "not_started"


# ── headless-start-update-prompts step 12 ────────────────────────────────────


def test_classify_spawn_panes_not_ready_marker_is_partial_on_both_routes():
    assert classify_spawn("SPAWNED @c root=/w\n", "PANES-NOT-READY @c 3:codex-a:exited\n", "c") == "partial"
    assert classify_spawn('{"session": "c"}\n', "PANES-NOT-READY @c 3:codex-a:exited\n", "c") == "partial"


def test_panes_not_ready_summary_names_each_pane_and_state():
    err = "PANES-NOT-READY @c 3:codex-a:unrecognised 4:codex-b:exited\n  pane 3 codex-a (unrecognised): x\n"
    assert launch_module.panes_not_ready_summary("", err, "c") == (
        "Started c, but 2 pane(s) are not at their input prompt: codex-a (unrecognised), codex-b (exited). "
        "Their screens are on the board. Do not start it again.")
    assert launch_module.panes_not_ready_summary("SPAWNED @c\n", "", "c") is None


async def test_panes_not_ready_marker_is_partial_and_names_the_panes(world):
    world["sim"].spawn_reply = lambda name, root: (
        0, "SPAWNED @%s root=%s (stamps set; board via forge-watch)\n" % (name, root),
        "PANES-NOT-READY @%s 3:codex-a:unrecognised 4:codex-b:exited\n"
        "  pane 3 codex-a (unrecognised): Update available\n" % name)
    result = await world["go"]()
    assert result.rc == 0 and result.components["spawn_result"] == "partial"
    assert result.components["launch_session"] == "alpha-1"
    assert result.summary.startswith("Started alpha-1, but 2 pane(s) are not at their input prompt: "
                                     "codex-a (unrecognised), codex-b (exited). Their screens are on the board. "
                                     "Do not start it again.")
    assert "open it" not in result.summary


async def test_qualified_json_with_marker_is_partial_not_unconfirmed(world):
    world["sim"].spawn_reply = lambda name, root: (
        0, '{"admission": "verified", "role": "orchestrator", "session": "%s"}\n' % name,
        "PANES-NOT-READY @%s 3:codex-a:unrecognised\n" % name)
    result = await world["go"]()
    assert result.components["spawn_result"] == "partial"
    assert "could not be confirmed" not in result.summary and not result.uncertainty
    assert result.summary.startswith("Started alpha-1, but 1 pane(s) are not at their input prompt: "
                                     "codex-a (unrecognised).")


async def test_the_running_receipt_says_checking_panes(monkeypatch):
    from types import SimpleNamespace

    seen = {}
    receipt = SimpleNamespace(summary="Running spawn", rc=None, stdout="", stderr="", truncated_output=False,
                              uncertainty="", components=None, state=None, finished_at=None)

    async def fake_launch(runner, spec):
        seen["summary"] = receipt.summary
        return launch_module.LaunchResult(state="exited", summary="done", rc=0)

    monkeypatch.setattr(launch_module, "launch", fake_launch)
    await launch_module.run(object(), SimpleNamespace(launch=None), receipt)
    assert seen["summary"] == launch_module.CHECKING_PANES and "checking panes" in seen["summary"].lower()
    assert receipt.summary == "done"
