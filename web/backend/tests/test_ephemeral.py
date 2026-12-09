"""Test-fixture sessions (rooted in a system temp location) are flagged, never seeded, never
offered as projects (cc-hide-test-sessions plan). Display only: nothing is killed or altered."""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from forge_web import ephemeral
from forge_web.app import create_app
from forge_web.collector import Collector
from forge_web.discovery import Inventory, LiveSession, session_parent
from forge_web.handles import HandleTable
from forge_web.projects import ProjectStore, view
from forge_web.sampler import BoardSampler

from test_projects import repo, worktree


@pytest.fixture
def fake_temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A stand-in system temp dir: `<tmp_path>/T` is "temp", anything else under tmp_path is not."""
    temp = tmp_path / "T"
    temp.mkdir()
    monkeypatch.setattr(ephemeral, "temp_prefixes", lambda: (os.path.realpath(temp),))
    return temp


# ── the helper ───────────────────────────────────────────────────────────────


def test_a_temp_root_and_a_nested_temp_root_are_ephemeral(tmp_path):
    temp = tmp_path / "T"
    nested = temp / "fbid.XXXX" / "rootA"
    nested.mkdir(parents=True)
    prefixes = (os.path.realpath(temp),)
    assert ephemeral.is_ephemeral_root(str(temp), prefixes)
    assert ephemeral.is_ephemeral_root(str(nested), prefixes)


def test_a_normal_repo_root_is_not_ephemeral_even_when_its_name_contains_tmp(tmp_path):
    temp = tmp_path / "T"
    temp.mkdir()
    prefixes = (os.path.realpath(temp),)
    for name in ("forge-toolkit", "tmp", "T-tmp", "Tx"):           # "Tx" shares the prefix text
        root = tmp_path / name
        root.mkdir()
        assert not ephemeral.is_ephemeral_root(str(root), prefixes), name
    assert not ephemeral.is_ephemeral_root("", prefixes)


def test_a_symlink_into_temp_is_classified_by_its_realpath(tmp_path):
    temp = tmp_path / "private" / "tmp"
    (temp / "run").mkdir(parents=True)
    link = tmp_path / "tmp"
    link.symlink_to(temp)                                         # /tmp -> /private/tmp shape
    assert ephemeral.is_ephemeral_root(str(link / "run"), (os.path.realpath(temp),))
    assert ephemeral.is_ephemeral_root(str(temp / "run"), (os.path.realpath(link),))


def test_the_system_prefixes_cover_the_real_temp_locations():
    prefixes = ephemeral.system_temp_prefixes()
    for path in (tempfile.gettempdir(), "/tmp", "/private/tmp", "/var/folders", "/private/var/folders"):
        assert os.path.realpath(path) in prefixes or os.path.abspath(path) in prefixes, path
    run = tempfile.mkdtemp(prefix="fbid.")
    try:
        assert ephemeral.is_ephemeral_root(run, prefixes)
        assert ephemeral.is_ephemeral_root("/tmp/fbguard-1/rootA", prefixes)
        assert not ephemeral.is_ephemeral_root(str(Path.home() / "tmp-project"), prefixes)
    finally:
        os.rmdir(run)


# ── projects ─────────────────────────────────────────────────────────────────


def live(name: str, root: Path) -> LiveSession:
    return LiveSession(name=name, root=os.path.realpath(root), session_id="$1", created="1700000000", has_dev=False)


def test_the_seed_skips_ephemeral_sessions(tmp_path, fake_temp):
    store = ProjectStore(tmp_path / "cfg" / "command-center-projects.json")
    throwaway = repo(fake_temp / "fbid.1" / "rootA")
    real = repo(tmp_path / "alpha")
    assert store.seed_once([live("fbid1-9", throwaway), live("alpha", real)]) == 1
    assert [r.directory for r in store.load()[1]] == [str(real)]


def test_ephemeral_sessions_are_never_unassigned_prompts(tmp_path, fake_temp):
    throwaway = repo(fake_temp / "rootA")
    real = repo(tmp_path / "alpha")
    out = view("ok", "", [], [("s-temp", str(throwaway)), ("s-real", str(real))])
    assert [u["session_key"] for u in out["unassigned"]] == ["s-real"]


# ── the collector ────────────────────────────────────────────────────────────


def test_the_collector_flags_a_temp_rooted_session_and_not_a_normal_one(checkout, tmp_path, fake_temp):
    throwaway = fake_temp / "fbid.XXXX" / "rootA"
    normal = tmp_path / "proj"
    for root in (throwaway, normal):
        (root / ".dev").mkdir(parents=True)
    checkout.set_sessions([("fbid1-9", str(throwaway), "$7", "1700000000"),
                           ("forge-x", str(normal), "$4", "1700000000")])
    with TestClient(create_app(checkout.cfg())) as client:
        fleet = None
        for _ in range(80):
            fleet = client.get("/api/fleet").json()
            if len(fleet["sessions"]) == 2:
                break
            time.sleep(0.1)
        assert fleet and len(fleet["sessions"]) == 2
        flags = {s["identity"]["name"]: s["identity"]["ephemeral"] for s in fleet["sessions"]}
        assert flags == {"fbid1-9": True, "forge-x": False}
        temp_key = next(s["identity"]["key"] for s in fleet["sessions"] if s["identity"]["ephemeral"])
        # Hiding is the client's job: the session detail and the fleet still serve it.
        assert client.get("/api/sessions/%s" % temp_key).status_code == 200
        assert temp_key not in {u["session_key"] for u in fleet["projects"]["unassigned"]}
        assert fleet["projects"]["unassigned_tests"] == [temp_key]


# ── test-session parents (command-center-project-inbox, D3) ──────────────────


def test_a_temp_rooted_linked_worktree_of_a_saved_repo_is_a_member_not_an_unassigned_test(tmp_path, fake_temp):
    main = repo(tmp_path / "alpha")
    wt = worktree(main, fake_temp / "vfy-cc", "vfy")
    store = ProjectStore(tmp_path / "p.json")
    record = store.create("alpha", str(main))
    out = view("ok", "", store.load()[1], [("s-wt", str(wt))])
    assert out["items"][0]["members"] == [{"session_key": "s-wt", "location": "worktree", "source": "repo"}]
    assert out["unassigned_tests"] == [] and out["unassigned"] == [] and out["items"][0]["id"] == record.id


def test_a_stamped_test_session_joins_its_parent_project_and_an_unstamped_one_is_an_unassigned_test(tmp_path, fake_temp):
    main = repo(tmp_path / "forge-toolkit")
    store = ProjectStore(tmp_path / "p.json")
    store.create("forge-toolkit", str(main))
    stamped = repo(fake_temp / "fbid.1" / "rootA")                # its own fresh `git init`
    legacy = repo(fake_temp / "fbid.2" / "rootA")
    out = view("ok", "", store.load()[1], [("s-new", str(stamped)), ("s-old", str(legacy))],
               parents={"s-new": str(main)})
    assert [m["session_key"] for m in out["items"][0]["members"]] == ["s-new"]
    assert out["unassigned_tests"] == ["s-old"] and out["unassigned"] == []


def test_a_stamped_parent_never_moves_a_regular_session(tmp_path, fake_temp):
    main = repo(tmp_path / "alpha")
    plain = tmp_path / "plain"
    plain.mkdir()
    store = ProjectStore(tmp_path / "p.json")
    store.create("alpha", str(main))
    out = view("ok", "", store.load()[1], [("s-reg", str(plain))], parents={"s-reg": str(main)})
    assert out["items"][0]["members"] == [] and [u["session_key"] for u in out["unassigned"]] == ["s-reg"]


_ENV_TMUX = """#!/bin/bash
if [ "$1" = "show-environment" ]; then
  printf '%s\\n' "$3" >> "$FAKE_TMUX_PROBES"
  if [ "$3" = '$7' ]; then printf 'FORGE_LAYOUT=2\\n-FORGE_GONE\\nFORGE_PARENT_ROOT=%s\\nFORGE_PARENT_SESSION=forgetoolkit\\n' "$FAKE_PARENT"; fi
  exit 0
fi
[ -f "${FAKE_TMUX_TSV:-/nonexistent}" ] && cat "$FAKE_TMUX_TSV"
exit "${FAKE_TMUX_RC:-0}"
"""


def test_the_collector_reads_the_parent_stamp_once_and_only_for_test_sessions(checkout, tmp_path, fake_temp, monkeypatch):
    main = repo(tmp_path / "forge-toolkit")
    throwaway = repo(fake_temp / "fbid.1" / "rootA")
    probes = tmp_path / "probes.log"
    (checkout.tools / "tmux").write_text(_ENV_TMUX)
    monkeypatch.setenv("FAKE_TMUX_PROBES", str(probes))
    monkeypatch.setenv("FAKE_PARENT", str(main))
    store = ProjectStore(tmp_path / "p.json")
    record = store.create("forge-toolkit", str(main))
    collector = Collector(checkout.cfg(), handles=HandleTable(), sampler=BoardSampler(), server_instance="i",
                          mutations_enabled=True, mutations_detail="", projects=store)
    inventory = Inventory(sessions=[LiveSession("fbid1-9", str(throwaway), "$7", "1700000000", False),
                                    LiveSession("forgeB", str(main), "$4", "1700000000", False)])
    collector._publish(inventory)
    collector._publish(inventory)
    assert probes.read_text().splitlines() == ["$7"], "one probe, test session only"
    fleet = collector.snapshot().fleet
    test_card = next(c for c in fleet.sessions if c.identity.ephemeral)
    assert (test_card.identity.parent_root, test_card.identity.parent_session) == (str(main), "forgetoolkit")
    (item,) = fleet.projects.items
    assert item.id == record.id and {m.session_key for m in item.members} == {c.identity.key for c in fleet.sessions}
    assert fleet.projects.unassigned_tests == []


_FLAKY_TMUX = """#!/bin/bash
if [ "$1" = "show-environment" ]; then
  printf '%s\\n' "$3" >> "$FAKE_TMUX_PROBES"
  [ -f "$FAKE_TMUX_DOWN" ] && exit 1
  printf 'FORGE_PARENT_ROOT=%s\\nFORGE_PARENT_SESSION=forgetoolkit\\n' "$FAKE_PARENT"
  exit 0
fi
[ -f "${FAKE_TMUX_TSV:-/nonexistent}" ] && cat "$FAKE_TMUX_TSV"
exit "${FAKE_TMUX_RC:-0}"
"""


def test_a_failed_parent_probe_is_retried_next_tick_and_refresh_projects_never_probes(checkout, tmp_path, fake_temp, monkeypatch):
    main = repo(tmp_path / "forge-toolkit")
    throwaway = repo(fake_temp / "fbid.3" / "rootA")
    probes, down = tmp_path / "probes.log", tmp_path / "down"
    down.touch()
    (checkout.tools / "tmux").write_text(_FLAKY_TMUX)
    monkeypatch.setenv("FAKE_TMUX_PROBES", str(probes))
    monkeypatch.setenv("FAKE_TMUX_DOWN", str(down))
    monkeypatch.setenv("FAKE_PARENT", str(main))
    store = ProjectStore(tmp_path / "p.json")
    record = store.create("forge-toolkit", str(main))
    collector = Collector(checkout.cfg(), handles=HandleTable(), sampler=BoardSampler(), server_instance="i",
                          mutations_enabled=True, mutations_detail="", projects=store)
    inventory = Inventory(sessions=[LiveSession("fbid1-9", str(throwaway), "$7", "1700000000", False)])
    collector._publish(inventory)
    key = collector.snapshot().fleet.sessions[0].identity.key
    assert collector.snapshot().fleet.projects.unassigned_tests == [key], "tmux failed: no parent yet"
    down.unlink()
    collector.refresh_projects()                                   # a read path: never a subprocess
    assert probes.read_text().splitlines() == ["$7"]
    collector._publish(inventory)
    collector._publish(inventory)
    assert probes.read_text().splitlines() == ["$7", "$7"], "retried once after the failure, then cached"
    fleet = collector.snapshot().fleet
    assert fleet.projects.unassigned_tests == [] and [m.session_key for m in fleet.projects.items[0].members] == [key]
    assert fleet.projects.items[0].id == record.id


def test_session_parent_is_unstamped_for_a_plain_session_and_unknown_when_tmux_fails(checkout, tmp_path, monkeypatch):
    (checkout.tools / "tmux").write_text(_ENV_TMUX)
    monkeypatch.setenv("FAKE_TMUX_PROBES", str(tmp_path / "probes.log"))
    assert session_parent(checkout.cfg(), "$4") == (None, None)
    (checkout.tools / "tmux").write_text("#!/bin/bash\nexit 1\n")
    assert session_parent(checkout.cfg(), "$4") is None


# ── cc-idle-status-flicker D1: test sessions have their own projection lane ──────────────────


def test_ephemeral_cold_start_remains_eventually_visible_under_full_regular_lane(checkout, tmp_path, fake_temp, monkeypatch):
    from forge_web import collector as collector_module
    monkeypatch.setattr(collector_module, "REGULAR_BUDGET_S", 60.0)
    monkeypatch.setattr(collector_module, "EPHEMERAL_BUDGET_S", 60.0)
    normal = tmp_path / "proj"
    (normal / ".dev").mkdir(parents=True)
    regular = [LiveSession("reg-%02d" % n, str(normal), "$%d" % (n + 10), "1700000000", True) for n in range(12)]
    tests = []
    for n in range(5):
        r = fake_temp / ("fbid.%d" % n) / "rootA"
        (r / ".dev").mkdir(parents=True)
        tests.append(LiveSession("fbid%d-1" % n, str(r), "$%d" % (n + 60), "1700000000", True))
    collector = Collector(checkout.cfg(), handles=HandleTable(), sampler=BoardSampler(), server_instance="i",
                          mutations_enabled=True, mutations_detail="")
    inventory = Inventory(sessions=tests[:2] + regular + tests[2:])      # test sessions first: adversarial
    seen: dict[str, int] = {}
    for tick in range(1, 4):                                            # ceil(5 / 2) = 3 ticks
        collector._publish(inventory)
        fleet = collector.snapshot().fleet
        regs = [c for c in fleet.sessions if not c.identity.ephemeral]
        assert len(regs) == min(12, 8 * tick)                           # the regular lane is full and unslowed
        for card in fleet.sessions:
            if card.identity.ephemeral:
                seen.setdefault(card.identity.name, tick)
                assert collector.snapshot().details[card.identity.key].identity == card.identity
    assert set(seen) == {s.name for s in tests} and max(seen.values()) <= 3
    for _ in range(3):                                                  # cached retention afterwards
        collector._publish(inventory)
        fleet = collector.snapshot().fleet
        assert {c.identity.name for c in fleet.sessions if c.identity.ephemeral} == {s.name for s in tests}
        assert all(c.identity.key in collector.snapshot().details for c in fleet.sessions)
