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
from forge_web.discovery import LiveSession
from forge_web.projects import ProjectStore, view

from test_projects import repo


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
