"""POST/DELETE /api/projects, GET /api/directories, the Host guard, collector seeding and the
project-based POST /api/spawn (plan §3.3-§3.6)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from forge_web import repo_identity
from forge_web.app import create_app
from forge_web.collector import Collector
from forge_web.discovery import Inventory, LiveSession
from forge_web.handles import HandleTable
from forge_web.projects import ProjectStore
from forge_web.sampler import BoardSampler
from launch_fixtures import git_project, install_launch_stub

RID = "11111111-1111-4111-a111-111111111111"
LOCAL = "http://127.0.0.1:8765"


@pytest.fixture(autouse=True)
def _fresh_memo():
    repo_identity.clear_cache()
    yield
    repo_identity.clear_cache()


@pytest.fixture
def base(tmp_path: Path) -> Path:
    return Path(os.path.realpath(tmp_path))


@pytest.fixture
def projects_file(base, monkeypatch) -> Path:
    path = base / "cc-projects.json"
    monkeypatch.setenv("FORGE_WEB_PROJECTS_FILE", str(path))
    return path


def make_client(checkout, **kwargs):
    return TestClient(create_app(checkout.cfg()), base_url=LOCAL, **kwargs)


def wait_until(predicate, what: str, attempts: int = 100):
    for _ in range(attempts):
        value = predicate()
        if value:
            return value
        time.sleep(0.1)
    raise AssertionError("timed out waiting for " + what)


def fleet(client) -> dict:
    return client.get("/api/fleet").json()


def seeded(client) -> dict:
    return wait_until(lambda: (f if (f := fleet(client))["projects"]["state"] == "ok" else None), "the seed")


# ── create / delete ──────────────────────────────────────────────────────────


def test_create_returns_201_and_the_fleet_lists_it_at_once(checkout, base, projects_file):
    repo = git_project(base / "alpha")
    with make_client(checkout) as client:
        before = seeded(client)
        response = client.post("/api/projects", json={"name": "alpha", "directory": str(repo)})
        assert response.status_code == 201, response.text
        body = response.json()
        assert body["name"] == "alpha" and body["directory"] == str(repo) and body["origin"] == "user"
        assert body["launchable"] is True and body["members"] == []
        after = fleet(client)
        assert [p["id"] for p in after["projects"]["items"]] == [body["id"]]
        assert after["revision"] >= before["revision"]
        assert "spawn_roots" not in after
    assert json.loads(projects_file.read_text())["projects"][0]["id"] == body["id"]


@pytest.mark.parametrize("payload,status,code", [
    ({"name": "   ", "directory": "/"}, 422, "invalid_name"),
    ({"name": "x", "directory": "relative/path"}, 422, "invalid_directory"),
])
def test_create_refusals_for_bad_input(checkout, projects_file, payload, status, code):
    with make_client(checkout) as client:
        seeded(client)
        response = client.post("/api/projects", json=payload)
        assert (response.status_code, response.json()["code"]) == (status, code)


def test_create_refusals_for_directories(checkout, base, projects_file):
    (base / "file.txt").write_text("x")
    (base / "plain").mkdir()
    with make_client(checkout) as client:
        seeded(client)
        cases = [(str(base / "missing"), "directory_not_found"), (str(base / "file.txt"), "not_a_directory"),
                 (str(base / "plain"), "not_a_git_repository")]
        for directory, code in cases:
            response = client.post("/api/projects", json={"name": "x", "directory": directory})
            assert (response.status_code, response.json()["code"]) == (422, code)
        detail = client.post("/api/projects", json={"name": "x", "directory": str(base / "plain")}).json()["detail"]
        assert "Create one there first (`git init`, then make a first commit)" in detail


def test_create_conflicts(checkout, base, projects_file):
    repo = git_project(base / "alpha")
    other = git_project(base / "beta")
    with make_client(checkout) as client:
        seeded(client)
        assert client.post("/api/projects", json={"name": "alpha", "directory": str(repo)}).status_code == 201
        taken = client.post("/api/projects", json={"name": "ALPHA", "directory": str(other)})
        assert (taken.status_code, taken.json()["code"]) == (409, "name_taken")
        dup = client.post("/api/projects", json={"name": "again", "directory": str(repo)})
        assert (dup.status_code, dup.json()["code"]) == (409, "project_exists")


def test_an_unavailable_store_refuses_writes(checkout, base, projects_file):
    projects_file.write_text("{broken")
    repo = git_project(base / "alpha")
    with make_client(checkout) as client:
        wait_until(lambda: fleet(client)["revision"] >= 1, "a publish")
        assert fleet(client)["projects"]["state"] == "unavailable"
        response = client.post("/api/projects", json={"name": "alpha", "directory": str(repo)})
        assert (response.status_code, response.json()["code"]) == (409, "project_store_unavailable")
        spawn = client.post("/api/spawn", json={"request_id": RID, "revision": 0, "project_id": "p-" + "a" * 12})
        assert (spawn.status_code, spawn.json()["code"]) == (409, "project_store_unavailable")
    assert projects_file.read_text() == "{broken"


def test_both_writes_are_refused_when_the_launcher_disabled_mutations(checkout, base, projects_file):
    checkout.env["FORGE_WEB_MUTATIONS_ENABLED"] = "0"
    repo = git_project(base / "alpha")
    store = ProjectStore(projects_file)
    record = store.create("alpha", str(repo))
    with make_client(checkout) as client:
        response = client.post("/api/projects", json={"name": "beta", "directory": str(repo)})
        assert (response.status_code, response.json()["code"]) == (409, "mutations_disabled")
        deleted = client.delete("/api/projects/" + record.id)
        assert (deleted.status_code, deleted.json()["code"]) == (409, "mutations_disabled")
    assert store.get(record.id) is not None


def test_delete_is_204_then_404_runs_nothing_and_touches_nothing_else(checkout, base, projects_file):
    repo = git_project(base / "alpha")
    (repo / ".forge-worktrees" / "alpha-s1").mkdir(parents=True)
    checkout.set_sessions([("alpha-s1", str(repo), "$7", "1700000000")])
    with make_client(checkout) as client:
        listed = seeded(client)
        (project,) = listed["projects"]["items"]
        key = listed["sessions"][0]["identity"]["key"]
        assert project["members"] == [{"session_key": key, "location": "root", "source": "repo"}]
        tree_before = sorted((str(p), p.stat().st_mtime_ns) for p in repo.rglob("*"))
        tsv_before = checkout.tmux_tsv.read_bytes()
        calls_before = [c for c in checkout.calls() if c[1] not in ("board", "web-contract-version")]
        response = client.delete("/api/projects/" + project["id"])
        assert response.status_code == 204 and response.content == b""
        calls_after = [c for c in checkout.calls() if c[1] not in ("board", "web-contract-version")]
        assert calls_after == calls_before == [], "DELETE runs no child process"
        assert sorted((str(p), p.stat().st_mtime_ns) for p in repo.rglob("*")) == tree_before
        assert checkout.tmux_tsv.read_bytes() == tsv_before
        now = fleet(client)
        assert now["projects"]["items"] == []
        assert [u["session_key"] for u in now["projects"]["unassigned"]] == [key]
        assert client.delete("/api/projects/" + project["id"]).status_code == 404
        assert client.delete("/api/projects/not-an-id").json()["code"] == "unknown_project"
    leftovers = {p.name for p in projects_file.parent.iterdir() if p.name.startswith(projects_file.name)}
    assert leftovers <= {projects_file.name, projects_file.name + ".lock"}


# ── folder browser ───────────────────────────────────────────────────────────


def test_directories_lists_names_and_runs_no_child(checkout, base, projects_file):
    repo = git_project(base / "alpha")
    (base / "plain").mkdir()
    (base / "note.txt").write_text("x")
    with make_client(checkout) as client:
        seeded(client)
        before = len(checkout.calls())
        listing = client.get("/api/directories", params={"path": str(base)}).json()
        assert {e["name"] for e in listing["entries"]} >= {"alpha", "plain"}
        assert "note.txt" not in json.dumps(listing)
        assert next(e for e in listing["entries"] if e["name"] == "alpha")["is_git"] is True
        assert client.get("/api/directories").json()["path"] == os.path.realpath(os.environ["HOME"])
        assert client.get("/api/directories", params={"path": str(repo), "hidden": "1"}).json()["in_git"] is True
        assert len(checkout.calls()) == before


def test_directories_error_shapes(checkout, base, projects_file):
    (base / "f").write_text("x")
    with make_client(checkout) as client:
        for params, status, code in (({"path": "rel"}, 422, "invalid_directory"),
                                     ({"path": str(base / "nope")}, 404, "directory_not_found"),
                                     ({"path": str(base / "f")}, 422, "not_a_directory")):
            response = client.get("/api/directories", params=params)
            assert (response.status_code, response.json()["code"]) == (status, code)


@pytest.mark.parametrize("method,path", [("GET", "/api/directories"), ("POST", "/api/projects"),
                                         ("DELETE", "/api/projects/p-aaaaaaaaaaaa")])
def test_a_foreign_host_is_refused_on_all_three_routes(checkout, base, projects_file, method, path):
    repo = git_project(base / "alpha")
    with make_client(checkout) as client:
        response = client.request(method, path, headers={"Host": "evil.example"},
                                  json={"name": "a", "directory": str(repo)} if method == "POST" else None)
        assert (response.status_code, response.json()["code"]) == (403, "forbidden_host")
    assert not projects_file.exists() or "alpha" not in projects_file.read_text()


@pytest.mark.parametrize("host", ["127.0.0.1:8765", "localhost:8765", "127.0.0.1:5190", "localhost"])
def test_loopback_hosts_including_the_vite_proxy_are_allowed(checkout, projects_file, host):
    with make_client(checkout) as client:
        assert client.get("/api/directories", headers={"Host": host}).status_code == 200


def test_other_routes_are_not_host_guarded(checkout, projects_file):
    with TestClient(create_app(checkout.cfg())) as client:          # Host: testserver
        assert client.get("/api/fleet").status_code == 200
        assert client.get("/api/fleet", headers={"host": "evil.example"}).status_code == 200


# ── collector seeding (plan §3.3) ────────────────────────────────────────────


def collector_for(checkout, store) -> Collector:
    return Collector(checkout.cfg(), handles=HandleTable(), sampler=BoardSampler(), server_instance="i",
                     mutations_enabled=True, mutations_detail="", projects=store)


def live(name: str, root: Path) -> LiveSession:
    return LiveSession(name, str(root), "$1", "1700000000", False)


def test_seed_waits_for_an_ok_inventory(checkout, base):
    store = ProjectStore(base / "p.json")
    collector = collector_for(checkout, store)
    collector._publish(Inventory(state="unavailable", detail="tmux timed out"))
    assert not store.path.exists(), "an unavailable inventory is not an empty one"
    collector._publish(Inventory(sessions=[live("a", git_project(base / "alpha"))]))
    assert store.load()[0] == "ok" and len(store.load()[1]) == 1


def test_saved_projects_stay_listed_while_tmux_is_unavailable(checkout, base):
    store = ProjectStore(base / "p.json")
    store.path.write_text(json.dumps({"schema": "cc-projects/1", "seeded_at": "2026-12-07T00:00:00Z",
                                      "projects": []}))
    record = store.create("alpha", str(git_project(base / "alpha")))
    collector = collector_for(checkout, store)
    collector._publish(Inventory(state="unavailable", detail="tmux timed out"))
    view = collector.snapshot().fleet.projects
    assert view.state == "ok" and [p.id for p in view.items] == [record.id], "C1: listed with tmux down"
    assert collector.snapshot().fleet.tmux_state == "unavailable"


def test_no_seed_when_the_launcher_disabled_mutations(checkout, base):
    checkout.env["FORGE_WEB_MUTATIONS_ENABLED"] = "0"
    store = ProjectStore(base / "p.json")
    collector_for(checkout, store)._publish(Inventory(sessions=[live("a", git_project(base / "alpha"))]))
    assert not store.path.exists()


def test_the_published_fleet_groups_sessions_and_tags_locations(checkout, base):
    repo = git_project(base / "alpha")
    import subprocess
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "w", str(base / "alpha-wt")],
                   check=True, capture_output=True)
    store = ProjectStore(base / "p.json")
    collector = collector_for(checkout, store)
    collector._publish(Inventory(sessions=[live("root", repo), LiveSession("wt", str(base / "alpha-wt"), "$2",
                                                                           "1700000000", False)]))
    view = collector.snapshot().fleet.projects
    (item,) = view.items
    keys = {c.identity.name: c.identity.key for c in collector.snapshot().fleet.sessions}
    assert {(m.session_key, m.location) for m in item.members} == {(keys["root"], "root"), (keys["wt"], "worktree")}


def test_delete_then_publish_with_the_session_live_then_restart_stays_deleted(checkout, base):
    repo = git_project(base / "alpha")
    store = ProjectStore(base / "p.json")
    collector = collector_for(checkout, store)
    inventory = Inventory(sessions=[live("a", repo)])
    collector._publish(inventory)
    (record,) = store.load()[1]
    store.delete(record.id)
    collector._publish(inventory)
    restarted = collector_for(checkout, ProjectStore(base / "p.json"))
    restarted._publish(inventory)
    assert restarted.snapshot().fleet.projects.items == []
    assert len(restarted.snapshot().fleet.projects.unassigned) == 1


def test_refresh_projects_updates_in_place_without_a_revision_bump(checkout, base):
    store = ProjectStore(base / "p.json")
    collector = collector_for(checkout, store)
    collector._publish(Inventory(sessions=[]))
    revision = collector.snapshot().fleet.revision
    store.create("alpha", str(git_project(base / "alpha")))
    collector.refresh_projects()
    fleet_now = collector.snapshot().fleet
    assert [p.name for p in fleet_now.projects.items] == ["alpha"] and fleet_now.revision == revision


# ── PATCH and manual assignments (command-center-project-inbox) ──────────────


def test_patch_renames_and_repoints_with_the_same_id_and_the_fleet_reflects_it(checkout, base, projects_file):
    alpha, beta = git_project(base / "alpha"), git_project(base / "beta")
    with make_client(checkout) as client:
        seeded(client)
        created = client.post("/api/projects", json={"name": "alpha", "directory": str(alpha)}).json()
        response = client.patch("/api/projects/" + created["id"], json={"name": "renamed", "directory": str(beta)})
        assert response.status_code == 200, response.text
        body = response.json()
        assert (body["id"], body["name"], body["directory"]) == (created["id"], "renamed", str(beta))
        assert [(p["id"], p["name"]) for p in fleet(client)["projects"]["items"]] == [(created["id"], "renamed")]


def test_patch_refusals(checkout, base, projects_file):
    alpha, beta = git_project(base / "alpha"), git_project(base / "beta")
    (base / "plain").mkdir()
    with make_client(checkout) as client:
        seeded(client)
        a = client.post("/api/projects", json={"name": "alpha", "directory": str(alpha)}).json()
        client.post("/api/projects", json={"name": "beta", "directory": str(beta)})
        cases = [({"name": "BETA", "directory": str(alpha)}, 409, "name_taken"),
                 ({"name": "alpha", "directory": str(beta)}, 409, "project_exists"),
                 ({"name": "alpha", "directory": str(base / "plain")}, 422, "not_a_git_repository"),
                 ({"name": "alpha", "directory": "rel"}, 422, "invalid_directory")]
        for body, status, code in cases:
            response = client.patch("/api/projects/" + a["id"], json=body)
            assert (response.status_code, response.json()["code"]) == (status, code), body
        assert client.patch("/api/projects/p-" + "f" * 12, json={"name": "x", "directory": str(alpha)}).status_code == 404
        assert client.patch("/api/projects/nope", json={"name": "x", "directory": str(alpha)}).status_code == 404
        assert client.patch("/api/projects/" + a["id"], json={"name": "x"}).status_code == 422


def test_patch_and_assignments_are_refused_when_the_launcher_disabled_mutations(checkout, base, projects_file):
    checkout.env["FORGE_WEB_MUTATIONS_ENABLED"] = "0"
    repo = git_project(base / "alpha")
    record = ProjectStore(projects_file).create("alpha", str(repo))
    with make_client(checkout) as client:
        for response in (client.patch("/api/projects/" + record.id, json={"name": "b", "directory": str(repo)}),
                         client.put("/api/projects/assignments/s-" + "a" * 32, json={"project_id": record.id}),
                         client.delete("/api/projects/assignments/s-" + "a" * 32)):
            assert (response.status_code, response.json()["code"]) == (409, "mutations_disabled")


def test_assignment_routes_set_and_clear_a_live_sessions_membership(checkout, base, projects_file):
    alpha, beta = git_project(base / "alpha"), git_project(base / "beta")
    checkout.set_sessions([("alpha-s1", str(alpha), "$7", "1700000000")])
    with make_client(checkout) as client:
        listed = wait_until(lambda: (f if (f := seeded(client))["sessions"] else None), "the session")
        key = listed["sessions"][0]["identity"]["key"]
        (a,) = listed["projects"]["items"]
        b = client.post("/api/projects", json={"name": "beta", "directory": str(beta)}).json()
        assert client.put("/api/projects/assignments/" + key, json={"project_id": b["id"]}).status_code == 204
        items = {p["id"]: p for p in fleet(client)["projects"]["items"]}
        assert items[b["id"]]["members"] == [{"session_key": key, "location": "root", "source": "manual"}]
        assert items[a["id"]]["members"] == []
        assert client.delete("/api/projects/assignments/" + key).status_code == 204
        items = {p["id"]: p for p in fleet(client)["projects"]["items"]}
        assert items[a["id"]]["members"][0]["source"] == "repo" and items[b["id"]]["members"] == []
        assert client.delete("/api/projects/assignments/" + key).status_code == 204          # idempotent
        gone = client.put("/api/projects/assignments/s-" + "c" * 32, json={"project_id": b["id"]})
        assert (gone.status_code, gone.json()["code"]) == (404, "unknown_session")
        bad = client.put("/api/projects/assignments/" + key, json={"project_id": "p-" + "f" * 12})
        assert (bad.status_code, bad.json()["code"]) == (404, "unknown_project")
        assert client.delete("/api/projects/assignments/not-a-handle").json()["code"] == "unknown_session"
    assert "assignments" not in json.loads(projects_file.read_text())


def test_an_assignment_needs_a_confirmed_inventory(checkout, base, projects_file, monkeypatch):
    monkeypatch.setenv("FAKE_TMUX_RC", "3")                # list-sessions fails: tmux is "unavailable"
    checkout.env["FAKE_TMUX_RC"] = "3"
    record = ProjectStore(projects_file).create("alpha", str(git_project(base / "alpha")))
    with make_client(checkout) as client:
        wait_until(lambda: fleet(client)["tmux_state"] == "unavailable", "an unavailable inventory")
        response = client.put("/api/projects/assignments/s-" + "a" * 32, json={"project_id": record.id})
        assert (response.status_code, response.json()["code"]) == (409, "inventory_unconfirmed")


def test_a_malformed_assignments_file_refuses_assignment_writes_with_its_own_code(checkout, base, projects_file):
    alpha, beta = git_project(base / "alpha"), git_project(base / "beta")
    checkout.set_sessions([("alpha-s1", str(alpha), "$7", "1700000000")])
    with make_client(checkout) as client:
        listed = wait_until(lambda: (f if (f := seeded(client))["sessions"] else None), "the session")
        key = listed["sessions"][0]["identity"]["key"]
        (a,) = listed["projects"]["items"]
        b = client.post("/api/projects", json={"name": "beta", "directory": str(beta)}).json()
        sidecar = projects_file.with_name(projects_file.stem + ".assignments.json")
        sidecar.write_text("not json")
        response = client.put("/api/projects/assignments/" + key, json={"project_id": b["id"]})
        assert (response.status_code, response.json()["code"]) == (409, "assignment_store_unavailable")
        cleared = client.delete("/api/projects/assignments/" + key)
        assert (cleared.status_code, cleared.json()["code"]) == (409, "assignment_store_unavailable")
        assert fleet(client)["projects"]["state"] == "ok"                       # the projects are fine
        assert {p["id"] for p in fleet(client)["projects"]["items"]} == {a["id"], b["id"]}
        assert client.patch("/api/projects/" + b["id"], json={"name": "beta2", "directory": str(beta)}).status_code == 200
        assert sidecar.read_text() == "not json"


def test_patch_renames_a_project_whose_folder_is_gone(checkout, base, projects_file):
    import shutil
    alpha = git_project(base / "alpha")
    with make_client(checkout) as client:
        seeded(client)
        project = client.post("/api/projects", json={"name": "alpha", "directory": str(alpha)}).json()
        shutil.rmtree(alpha)
        response = client.patch("/api/projects/" + project["id"], json={"name": "renamed", "directory": project["directory"]})
        assert response.status_code == 200, response.text
        assert (response.json()["id"], response.json()["name"]) == (project["id"], "renamed")
        moved = client.patch("/api/projects/" + project["id"], json={"name": "renamed", "directory": str(base / "gone")})
        assert (moved.status_code, moved.json()["code"]) == (422, "directory_not_found")


def test_the_new_routes_are_host_guarded(checkout, projects_file):
    with make_client(checkout) as client:
        for method, path in (("PATCH", "/api/projects/p-aaaaaaaaaaaa"), ("PUT", "/api/projects/assignments/s-" + "a" * 32),
                             ("DELETE", "/api/projects/assignments/s-" + "a" * 32)):
            response = client.request(method, path, headers={"host": "evil.example"}, json={})
            assert (response.status_code, response.json()["code"]) == (403, "forbidden_host"), (method, path)


def test_the_collector_prunes_assignments_only_from_a_confirmed_inventory(checkout, base):
    repo = git_project(base / "alpha")
    store = ProjectStore(base / "p.json")
    collector = collector_for(checkout, store)
    inventory = Inventory(sessions=[live("a", repo)])
    collector._publish(inventory)
    key = collector.snapshot().fleet.sessions[0].identity.key
    (record,) = store.load()[1]
    store.set_assignment(key, record.id)
    collector._publish(inventory)
    assert store.assignments() == {key: record.id}, "a live session keeps its override"
    collector._publish(Inventory(state="unavailable", detail="tmux timed out"))
    assert store.assignments() == {key: record.id}, "an unavailable inventory proves nothing"
    collector._publish(Inventory(sessions=[LiveSession("a", str(repo), "$9", "1800000000", False)]))
    assert store.assignments() == {}, "a reused name is a new incarnation; the old override is pruned"


# ── POST /api/spawn with a project ───────────────────────────────────────────


def spawn_body(fleet_json: dict, project_id: str, **extra) -> dict:
    return {"request_id": RID, "revision": fleet_json["revision"],
            "expected_server_instance": fleet_json["server_instance"], "project_id": project_id, **extra}


def test_spawn_requires_a_project(checkout, projects_file):
    with make_client(checkout) as client:
        current = seeded(client)
        for body in ({"request_id": RID, "revision": 0},
                     {"request_id": RID, "revision": 0, "root_key": "o-" + "a" * 32},
                     {"request_id": RID, "revision": 0, "project_id": "p-" + "a" * 12, "root_key": "o-" + "a" * 32},
                     {"request_id": RID, "revision": 0, "project_id": "/etc"},
                     {"request_id": RID, "revision": 0, "project_id": "p-" + "a" * 12, "name": "a.b"}):
            assert client.post("/api/spawn", json=body).status_code == 422, body
        unknown = client.post("/api/spawn", json=spawn_body(current, "p-" + "b" * 12))
        assert (unknown.status_code, unknown.json()["code"]) == (404, "unknown_project")


def test_two_starts_in_one_project_give_two_sessions_in_two_worktrees(checkout, base, projects_file):
    install_launch_stub(checkout)
    repo = git_project(base / "alpha")
    with make_client(checkout) as client:
        seeded(client)
        project = client.post("/api/projects", json={"name": "alpha", "directory": str(repo)}).json()
        receipts = []
        for rid in (RID, "22222222-2222-4222-a222-222222222222"):
            current = fleet(client)
            first = client.post("/api/spawn", json={**spawn_body(current, project["id"]), "request_id": rid}).json()
            receipts.append(wait_until(lambda: (r if (r := client.get("/api/operations/" + first["operation_id"]).json())
                                                ["state"] not in ("queued", "running") else None), "the launch"))
        names = [r["components"]["launch_session"] for r in receipts]
        roots = [r["components"]["launch_root"] for r in receipts]
        assert names == ["alpha-1", "alpha-2"] and len(set(roots)) == 2
        assert all(r["state"] == "exited" and r["components"]["spawn_result"] == "spawned" for r in receipts)
        grouped = wait_until(lambda: (f if len((f := fleet(client))["projects"]["items"][0]["members"]) == 2 else None),
                             "both members")
        assert {m["location"] for m in grouped["projects"]["items"][0]["members"]} == {"worktree"}


# ── GET /api/projects/{id}/dormant-sessions (cc-start-session-picker) ─────────


def dormant_get(client, project_id: str, **kwargs):
    return client.get("/api/projects/%s/dormant-sessions" % project_id, **kwargs)


def settled_listing(client, project_id: str) -> dict:
    """The first answer that is not the pre-publish `tmux_unavailable`."""
    return wait_until(lambda: (b if (b := dormant_get(client, project_id).json()).get("state") != "tmux_unavailable"
                               else None), "a confirmed inventory")


def session_worktree(repo: Path, name: str, branch: str | None = None) -> Path:
    from launch_fixtures import git

    path = repo / ".forge-worktrees" / ("%s-%s" % (repo.name, name))
    path.parent.mkdir(parents=True, exist_ok=True)
    git("worktree", "add", "-q", "-b", branch or "forge/" + name, str(path), cwd=repo)
    return Path(os.path.realpath(path))


def test_dormant_sessions_lists_a_projects_not_running_worktrees_with_no_path(checkout, base, projects_file):
    repo = git_project(base / "alpha")
    session_worktree(repo, "s1", "feat/x")
    with make_client(checkout) as client:
        seeded(client)
        project = client.post("/api/projects", json={"name": "alpha", "directory": str(repo)}).json()
        response = dormant_get(client, project["id"])
        assert response.status_code == 200
        body = settled_listing(client, project["id"])
        assert set(body) == {"project_id", "state", "detail", "items", "inventory_revision"}
        assert (body["project_id"], body["state"], body["detail"]) == (project["id"], "ok", "")
        assert body["inventory_revision"] >= 1
        (item,) = body["items"]
        assert item["name"] == "s1" and item["branch"] == "feat/x" and item["status"] == "dormant"
        assert item["reason"] is None and item["last_activity"].endswith("Z")
        assert str(base) not in dormant_get(client, project["id"]).text, "no absolute path on the wire"


def test_dormant_sessions_unknown_and_malformed_ids_are_404(checkout, projects_file):
    with make_client(checkout) as client:
        seeded(client)
        for project_id in ("p-" + "f" * 12, "nope", "p-AAAAAAAAAAAA"):
            response = dormant_get(client, project_id)
            assert (response.status_code, response.json()["code"]) == (404, "unknown_project"), project_id


def test_dormant_sessions_is_host_guarded(checkout, projects_file):
    with make_client(checkout) as client:
        response = dormant_get(client, "p-aaaaaaaaaaaa", headers={"Host": "evil.example"})
        assert (response.status_code, response.json()["code"]) == (403, "forbidden_host")


def test_dormant_sessions_for_an_unlaunchable_project_names_the_reason_without_a_path(checkout, base, projects_file):
    repo = git_project(base / "alpha")
    with make_client(checkout) as client:
        seeded(client)
        project = client.post("/api/projects", json={"name": "alpha", "directory": str(repo)}).json()
        (repo / ".claude" / "forge-project.yml").unlink()
        response = dormant_get(client, project["id"])
        assert response.status_code == 200
        assert response.json() == {"project_id": project["id"], "state": "unlaunchable",
                                   "detail": "It has no .claude/forge-project.yml.", "items": [],
                                   "inventory_revision": 0}
        assert str(repo) not in response.text and str(base) not in response.text


def test_dormant_sessions_with_an_unreadable_store_is_409_with_a_fixed_sentence(checkout, base, projects_file):
    projects_file.write_text("{broken")
    with make_client(checkout) as client:
        wait_until(lambda: fleet(client)["revision"] >= 1, "a publish")
        response = dormant_get(client, "p-aaaaaaaaaaaa")
        assert response.status_code == 409
        assert response.json()["code"] == "project_store_unavailable"
        assert response.json()["detail"] == "The project list can't be read right now."
        assert str(base) not in response.text and "broken" not in response.text


def test_dormant_sessions_with_malformed_yaml_is_layout_unreadable_without_yaml_text(checkout, base, projects_file):
    repo = git_project(base / "alpha")
    with make_client(checkout) as client:
        seeded(client)
        project = client.post("/api/projects", json={"name": "alpha", "directory": str(repo)}).json()
        (repo / ".claude" / "forge-project.yml").write_text("forge: [unclosed-marker\n")
        body = settled_listing(client, project["id"])
        assert (body["state"], body["detail"], body["items"]) == (
            "layout_unreadable", "Its .claude/forge-project.yml could not be read.", [])
        text = dormant_get(client, project["id"]).text
        assert "unclosed-marker" not in text and str(base) not in text and "YAML" not in text


def test_dormant_sessions_an_unexpected_error_is_the_generic_sentence(checkout, base, projects_file, monkeypatch):
    from forge_web import dormant

    def boom(*_a, **_k):
        raise RuntimeError("secret /private/path detail")

    repo = git_project(base / "alpha")
    with make_client(checkout) as client:
        seeded(client)
        project = client.post("/api/projects", json={"name": "alpha", "directory": str(repo)}).json()
        settled_listing(client, project["id"])
        monkeypatch.setattr(dormant, "scan", boom)
        response = dormant_get(client, project["id"])
        assert response.status_code == 200
        assert (response.json()["state"], response.json()["detail"]) == (
            "layout_unreadable", "Something went wrong reading its worktrees.")
        assert "secret" not in response.text


def test_dormant_sessions_is_tmux_unavailable_while_the_inventory_is_unconfirmed(checkout, base, projects_file, monkeypatch):
    monkeypatch.setenv("FAKE_TMUX_RC", "3")
    checkout.env["FAKE_TMUX_RC"] = "3"
    repo = git_project(base / "alpha")
    session_worktree(repo, "s1")
    record = ProjectStore(projects_file).create("alpha", str(repo))
    with make_client(checkout) as client:
        wait_until(lambda: fleet(client)["tmux_state"] == "unavailable", "an unavailable inventory")
        assert dormant_get(client, record.id).json() == {
            "project_id": record.id, "state": "tmux_unavailable",
            "detail": "tmux could not be read, so it is not known which sessions are running.",
            "items": [], "inventory_revision": 0}


def test_dormant_sessions_an_unprojected_live_occupant_still_hides_its_worktree(checkout, base, projects_file, monkeypatch):
    """Review finding 3: liveness comes from the raw inventory, not from the projected cards."""
    from forge_web import collector as collector_module

    monkeypatch.setattr(collector_module, "REGULAR_PROJECTIONS_PER_TICK", 0)   # nothing is ever carded
    repo = git_project(base / "alpha")
    busy = session_worktree(repo, "busy")
    session_worktree(repo, "idle")
    record = ProjectStore(projects_file).create("alpha", str(repo))
    checkout.set_sessions([("busy", str(busy), "$7", "1700000000")])
    with make_client(checkout) as client:
        body = settled_listing(client, record.id)
        assert fleet(client)["sessions"] == [], "the projector deferred it"
        assert [(i["name"], i["status"]) for i in body["items"]] == [("idle", "dormant")]


def test_dormant_sessions_a_same_name_session_elsewhere_is_name_in_use(checkout, base, projects_file):
    repo = git_project(base / "alpha")
    other = git_project(base / "beta")
    session_worktree(repo, "s1", "feat/s1")
    record = ProjectStore(projects_file).create("alpha", str(repo))
    checkout.set_sessions([("s1", str(other), "$7", "1700000000")])
    with make_client(checkout) as client:
        body = wait_until(lambda: (b if (b := dormant_get(client, record.id).json())["state"] == "ok"
                                   and b["items"] and b["items"][0]["status"] == "not_resumable" else None),
                          "the live name")
        (item,) = body["items"]
        assert (item["name"], item["status"], item["reason"], item["branch"]) == (
            "s1", "not_resumable", "name_in_use", "feat/s1")
        assert item["last_activity"] is not None


def test_dormant_sessions_reads_the_store_once_per_request(checkout, base, projects_file, monkeypatch):
    import threading

    from forge_web import project_api

    repo = git_project(base / "alpha")
    record = ProjectStore(projects_file).create("alpha", str(repo))
    loads: list[int] = []
    handler_threads: list[int] = []
    original_load, original_blocker = ProjectStore.load, project_api.launch_blocker

    def counting_load(self):
        loads.append(threading.get_ident())
        return original_load(self)

    def noting_blocker(rec):
        handler_threads.append(threading.get_ident())
        return original_blocker(rec)

    def no_get(self, _project_id):
        raise AssertionError("the listing must not re-read the store with get()")

    monkeypatch.setattr(ProjectStore, "load", counting_load)
    monkeypatch.setattr(ProjectStore, "get", no_get)
    monkeypatch.setattr(project_api, "launch_blocker", noting_blocker)
    with make_client(checkout) as client:
        settled_listing(client, record.id)
        loads.clear()
        handler_threads.clear()
        assert dormant_get(client, record.id).status_code == 200
        (thread,) = handler_threads
        assert loads.count(thread) == 1


def test_dormant_sessions_answers_with_mutations_disabled(checkout, base, projects_file):
    checkout.env["FORGE_WEB_MUTATIONS_ENABLED"] = "0"
    repo = git_project(base / "alpha")
    session_worktree(repo, "s1")
    record = ProjectStore(projects_file).create("alpha", str(repo))
    with make_client(checkout) as client:
        body = settled_listing(client, record.id)
        assert body["state"] == "ok" and [i["name"] for i in body["items"]] == ["s1"]


def test_stale_resume_a_repointed_project_lists_its_new_directory(checkout, base, projects_file):
    alpha, beta = git_project(base / "alpha"), git_project(base / "beta")
    session_worktree(alpha, "a1")
    session_worktree(beta, "b1")
    with make_client(checkout) as client:
        seeded(client)
        project = client.post("/api/projects", json={"name": "alpha", "directory": str(alpha)}).json()
        assert [i["name"] for i in settled_listing(client, project["id"])["items"]] == ["a1"]
        assert client.patch("/api/projects/" + project["id"], json={"name": "alpha", "directory": str(beta)}).status_code == 200
        assert [i["name"] for i in dormant_get(client, project["id"]).json()["items"]] == ["b1"]


def test_a_listed_dormant_session_resumes_through_post_api_spawn(checkout, base, projects_file):
    """Listing <-> launch contract over HTTP: start, end, list without typing, resume by the listed name."""
    import uuid

    install_launch_stub(checkout)
    repo = git_project(base / "alpha")
    with make_client(checkout) as client:
        seeded(client)
        project = client.post("/api/projects", json={"name": "alpha", "directory": str(repo)}).json()

        def launch(**extra) -> dict:
            first = client.post("/api/spawn", json={**spawn_body(fleet(client), project["id"], **extra),
                                                    "request_id": str(uuid.uuid4())}).json()
            return wait_until(lambda: (r if (r := client.get("/api/operations/" + first["operation_id"]).json())
                                       ["state"] not in ("queued", "running") else None), "the launch")

        started = launch()
        name = started["components"]["launch_session"]
        wait_until(lambda: any(s["identity"]["name"] == name for s in fleet(client)["sessions"]), "the session")
        assert dormant_get(client, project["id"]).json()["items"] == [], "a running session is not listed"
        checkout.set_sessions([])                                          # the session ends
        body = wait_until(lambda: (b if (b := dormant_get(client, project["id"]).json())["items"] else None),
                          "the dormant row")
        assert [(i["name"], i["status"]) for i in body["items"]] == [(name, "dormant")]
        resumed = launch(name=body["items"][0]["name"])
        assert resumed["components"]["worktree_resumed"] is True
        assert resumed["summary"].startswith("Resumed existing worktree ")
        assert resumed["summary"].endswith(" for session %s." % name)
        assert resumed["components"]["launch_root"] == started["components"]["launch_root"]
