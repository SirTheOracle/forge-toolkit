"""ProjectStore, one-time seeding, membership and the projects view (plan §3.1-§3.3)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from forge_web import projects as projects_module
from forge_web import repo_identity
from forge_web.discovery import LiveSession
from forge_web.projects import (
    ProjectError,
    ProjectStore,
    assign,
    effective_repo_id,
    launch_blocker,
    location,
    projects_path,
    view,
)


def git(*args: str, cwd: Path | None = None) -> None:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True)


def repo(path: Path, *, forge_yml: bool = False) -> Path:
    path.mkdir(parents=True)
    git("init", "-q", "-b", "main", cwd=path)
    git("-c", "user.email=t@e", "-c", "user.name=T", "commit", "-q", "--allow-empty", "-m", "base", cwd=path)
    if forge_yml:
        (path / ".claude").mkdir()
        (path / ".claude" / "forge-project.yml").write_text("project:\n  name: x\n")
    return path


def worktree(main: Path, path: Path, branch: str) -> Path:
    git("worktree", "add", "-q", "-b", branch, str(path), cwd=main)
    return path


def live(name: str, root: Path) -> LiveSession:
    return LiveSession(name=name, root=os.path.realpath(root), session_id="$1", created="1700000000", has_dev=False)


@pytest.fixture(autouse=True)
def _fresh_memo():
    repo_identity.clear_cache()
    yield
    repo_identity.clear_cache()


@pytest.fixture
def base(tmp_path: Path) -> Path:
    return Path(os.path.realpath(tmp_path))


@pytest.fixture
def store(base: Path) -> ProjectStore:
    return ProjectStore(base / "cfg" / "command-center-projects.json")


# ── path ─────────────────────────────────────────────────────────────────────


def test_projects_path_honours_the_override_then_home():
    assert projects_path({"FORGE_WEB_PROJECTS_FILE": "/x/p.json", "HOME": "/h"}) == Path("/x/p.json")
    assert projects_path({"HOME": "/h"}) == Path("/h/.config/forge/command-center-projects.json")


# ── store ────────────────────────────────────────────────────────────────────


def test_a_created_project_survives_a_fresh_store_and_no_temp_file_is_left(store, base):
    proj = repo(base / "alpha")
    record = store.create("  Alpha  ", str(proj))
    assert record.name == "Alpha" and record.origin == "user" and record.id.startswith("p-")
    again = ProjectStore(store.path)                           # C1: a restart, zero sessions
    assert again.load()[0] == "ok"
    assert again.get(record.id) == record
    leftovers = [p.name for p in store.path.parent.iterdir() if ".tmp." in p.name]
    assert leftovers == []


def test_the_stored_directory_is_the_realpath_and_repo_id_is_the_common_dir(store, base):
    proj = repo(base / "alpha")
    link = base / "link-to-alpha"
    link.symlink_to(proj, target_is_directory=True)
    record = store.create("alpha", str(link) + "/.")
    assert record.directory == str(proj)
    assert record.repo_id == str(proj / ".git")


def test_a_subdirectory_of_a_repository_is_accepted(store, base):
    proj = repo(base / "alpha")
    (proj / "pkg").mkdir()
    assert store.create("pkg", str(proj / "pkg")).directory == str(proj / "pkg")


@pytest.mark.parametrize("bad", ["", "   ", "x" * 81, "tab\there", "nul\x00"])
def test_invalid_names_are_refused(store, base, bad):
    proj = repo(base / "alpha")
    with pytest.raises(ProjectError) as excinfo:
        store.create(bad, str(proj))
    assert excinfo.value.code == "invalid_name"


@pytest.mark.parametrize("bad", ["relative/path", "~/x", "/a\x00b", "/" + "a" * 4096])
def test_invalid_directories_are_refused(store, bad):
    with pytest.raises(ProjectError) as excinfo:
        store.create("x", bad)
    assert excinfo.value.code == "invalid_directory"


def test_missing_and_non_directory_paths_are_distinct(store, base):
    with pytest.raises(ProjectError) as missing:
        store.create("x", str(base / "nope"))
    assert missing.value.code == "directory_not_found"
    (base / "file.txt").write_text("x")
    with pytest.raises(ProjectError) as not_dir:
        store.create("x", str(base / "file.txt"))
    assert not_dir.value.code == "not_a_directory"


def test_a_non_git_directory_is_refused_with_the_create_one_first_message(store, base):
    plain = base / "plain"
    plain.mkdir()
    with pytest.raises(ProjectError) as excinfo:
        store.create("plain", str(plain))
    assert excinfo.value.code == "not_a_git_repository"
    assert "is not a Git repository. Create one there first (`git init`, then make a first commit)" in excinfo.value.detail
    assert not store.path.exists(), "a refused create writes nothing"


def test_names_are_unique_case_insensitively(store, base):
    store.create("Alpha", str(repo(base / "a1")))
    with pytest.raises(ProjectError) as excinfo:
        store.create("alpha", str(repo(base / "a2")))
    assert excinfo.value.code == "name_taken"


def test_one_project_per_repository_even_from_a_worktree(store, base):
    main = repo(base / "alpha")
    store.create("alpha", str(main))
    wt = worktree(main, base / "alpha-wt", "b1")
    with pytest.raises(ProjectError) as excinfo:
        store.create("other name", str(wt))
    assert excinfo.value.code == "project_exists" and "alpha" in excinfo.value.detail


@pytest.mark.parametrize("content", [
    b"{not json",
    json.dumps({"schema": "cc-projects/2", "projects": []}).encode(),
    json.dumps({"schema": "cc-projects/1", "projects": [{"id": "bad"}]}).encode(),
    b"{" + b" " * (1 << 20) + b"}",
], ids=["malformed-json", "other-schema", "bad-record", "oversized"])
def test_an_unavailable_file_is_never_written_or_seeded_over(store, base, content):
    store.path.parent.mkdir(parents=True)
    store.path.write_bytes(content)
    state, records, detail = store.load()
    assert state == "unavailable" and records == [] and detail
    proj = repo(base / "alpha")
    with pytest.raises(ProjectError) as excinfo:
        store.create("alpha", str(proj))
    assert excinfo.value.code == "project_store_unavailable"
    with pytest.raises(ProjectError):
        store.delete("p-000000000000")
    assert store.seed_once([live("s", proj)]) is None
    assert store.path.read_bytes() == content


def test_reads_are_cached_on_the_stat_key(store, base):
    store.create("alpha", str(repo(base / "alpha")))
    first = store.load()
    assert store.load() is first
    store.create("beta", str(repo(base / "beta")))
    assert [r.name for r in store.load()[1]] == ["alpha", "beta"]


def test_delete_removes_only_the_entry(store, base):
    proj = repo(base / "alpha")
    record = store.create("alpha", str(proj))
    before = sorted(str(p) for p in proj.rglob("*"))
    assert store.delete(record.id) == record
    assert store.get(record.id) is None and store.load()[0] == "ok"
    assert sorted(str(p) for p in proj.rglob("*")) == before
    with pytest.raises(ProjectError) as excinfo:
        store.delete(record.id)
    assert excinfo.value.code == "unknown_project"


# ── seeding ──────────────────────────────────────────────────────────────────


def test_seed_groups_worktrees_under_the_main_checkout_and_keeps_clones_apart(store, base):
    main = repo(base / "forge-toolkit")
    a = worktree(main, main / ".forge-worktrees" / "forge-toolkit-forgeB", "forge/forgeB")
    b = worktree(main, main / ".forge-worktrees" / "forge-toolkit-forgetoolkit", "forge/forgetoolkit")
    clone = repo(base / "forge-toolkit-codex-live")
    assert store.seed_once([live("forgeB", a), live("forgetoolkit", b), live("forge-1", clone)]) == 2
    state, records, _ = store.load()
    assert state == "ok"
    assert {(r.name, r.directory, r.origin) for r in records} == {
        ("forge-toolkit", str(main), "seed"), ("forge-toolkit-codex-live", str(clone), "seed")}
    data = json.loads(store.path.read_text())
    assert data["schema"] == "cc-projects/1" and data["seeded_at"]
    assert assign(str(a), records) == assign(str(b), records) != assign(str(clone), records)


def test_seed_skips_non_git_sessions_and_writes_nothing_for_them(store, base, caplog):
    plain = base / "scratch"
    plain.mkdir()
    proj = repo(base / "alpha")
    with caplog.at_level("INFO", logger="forge_web.projects"):
        assert store.seed_once([live("scratch", plain), live("alpha", proj)]) == 1
    assert [r.directory for r in store.load()[1]] == [str(proj)]
    assert "skipped_non_git=1" in caplog.text and str(store.path) in caplog.text


def test_seed_with_zero_sessions_still_writes_seeded_at(store):
    assert store.seed_once([]) == 0
    data = json.loads(store.path.read_text())
    assert data["projects"] == [] and data["seeded_at"]


def test_seed_runs_once_and_never_over_an_existing_file(store, base):
    proj = repo(base / "alpha")
    assert store.seed_once([live("a", proj)]) == 1
    assert store.seed_once([live("a", proj)]) is None
    assert len(store.load()[1]) == 1


def test_seed_names_are_deduplicated(store, base):
    one = repo(base / "x" / "app")
    two = repo(base / "y" / "app")
    store.seed_once([live("a", one), live("b", two)])
    assert sorted(r.name for r in store.load()[1]) == ["app", "app-2"]


def test_racing_seeders_produce_one_file(store, base):
    proj = repo(base / "alpha")
    results: list[int | None] = []
    barrier = threading.Barrier(4)

    def worker():
        barrier.wait()
        results.append(ProjectStore(store.path).seed_once([live("a", proj)]))

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(results, key=lambda v: (v is None, v)) == [1, None, None, None]
    assert len(json.loads(store.path.read_text())["projects"]) == 1


def test_a_deleted_project_never_reappears_while_its_session_runs(store, base):
    proj = repo(base / "alpha")
    session = live("alpha", proj)
    store.seed_once([session])
    record = store.load()[1][0]
    store.delete(record.id)
    assert store.seed_once([session]) is None                     # the next tick
    fresh = ProjectStore(store.path)                              # a restart
    state, records, _ = fresh.load()
    assert state == "ok" and records == []
    assert view(state, "", records, [("s-1", str(proj))])["unassigned"][0]["session_key"] == "s-1"


def test_seed_falls_back_to_the_worktree_toplevel_when_the_main_checkout_is_gone(store, base):
    main = repo(base / "proj")
    wt = worktree(main, base / "proj-wt", "w1")
    # The main checkout's FILES are removed but its .git (the common dir) survives, which is
    # exactly what a deleted-then-restored or moved checkout looks like to the worktree.
    for child in main.iterdir():
        if child.name != ".git":
            shutil.rmtree(child) if child.is_dir() else child.unlink()
    shutil.move(str(main / ".git"), str(base / "common.git"))
    shutil.rmtree(main)
    gitfile = (wt / ".git").read_text().replace(str(main / ".git"), str(base / "common.git"))
    (wt / ".git").write_text(gitfile)
    assert not main.exists()
    store.seed_once([live("w", wt)])
    (record,) = store.load()[1]
    assert record.directory == str(wt) and os.path.isdir(record.directory)


def test_seed_never_writes_a_main_checkout_path_that_does_not_exist(store, base, monkeypatch):
    wt = repo(base / "wt-like")
    real = repo_identity.resolve(str(wt), fresh=True)
    ghost = repo_identity.RepoIdentity(repo_id=real.repo_id, toplevel=real.toplevel,
                                       main_worktree=str(base / "deleted-main"), linked=True)
    monkeypatch.setattr(projects_module.repo_identity, "resolve", lambda path, **_kw: ghost)
    store.seed_once([live("w", wt)])
    (record,) = store.load()[1]
    assert record.directory == str(wt), "falls back to the live session's toplevel"


# ── membership ───────────────────────────────────────────────────────────────


def test_a_terminal_started_session_joins_its_project(store, base):
    main = repo(base / "alpha")
    record = store.create("alpha", str(main))
    later = worktree(main, main / ".forge-worktrees" / "alpha-t1", "forge/t1")
    assert assign(str(later), store.load()[1]) == record.id


def test_locations_root_worktree_other_and_non_git(base):
    main = repo(base / "alpha")
    wt = worktree(main, base / "alpha-wt", "b")
    (main / "pkg").mkdir()
    plain = base / "plain"
    plain.mkdir()
    assert location(str(main)) == "root"
    assert location(str(wt)) == "worktree"
    assert location(str(main / "pkg")) == "other"
    assert location(str(plain)) is None


def test_a_non_git_session_is_unassigned_with_no_suggestion(store, base):
    plain = base / "plain"
    plain.mkdir()
    out = view("ok", "", [], [("s-1", str(plain))])
    assert out["unassigned"] == [{"session_key": "s-1", "in_git": False, "suggested_name": None,
                                  "suggested_directory": None}]


def test_an_unassigned_git_session_suggests_its_main_checkout(store, base):
    main = repo(base / "alpha")
    wt = worktree(main, base / "alpha-wt", "b")
    out = view("ok", "", [], [("s-1", str(wt))])
    assert out["unassigned"][0]["suggested_directory"] == str(main)
    assert out["unassigned"][0]["suggested_name"] == "alpha"


def test_a_removed_project_directory_still_groups_siblings_through_the_stored_repo_id(store, base):
    main = repo(base / "alpha")
    (main / "pkg").mkdir()
    record = store.create("alpha", str(main / "pkg"))
    wt = worktree(main, base / "alpha-wt", "b")
    shutil.rmtree(main / "pkg")
    repo_identity.clear_cache()
    assert effective_repo_id(record) == record.repo_id
    assert assign(str(wt), store.load()[1]) == record.id


def test_live_resolution_wins_over_a_stale_stored_repo_id(store, base):
    one = repo(base / "one")
    two = repo(base / "two")
    record = store.create("p", str(one))
    data = json.loads(store.path.read_text())
    data["projects"][0]["repo_id"] = str(two / ".git")            # stale / hand-edited
    store.path.write_text(json.dumps(data))
    records = ProjectStore(store.path).load()[1]
    assert assign(str(one), records) == record.id
    assert assign(str(two), records) is None


def test_two_records_for_one_repository_resolve_to_the_earliest(store, base):
    one = repo(base / "one")
    store.path.parent.mkdir(parents=True)
    store.path.write_text(json.dumps({"schema": "cc-projects/1", "projects": [
        {"id": "p-bbbbbbbbbbbb", "name": "late", "directory": str(one), "repo_id": "x", "origin": "user",
         "created_at": "2026-12-09T00:00:00Z"},
        {"id": "p-aaaaaaaaaaaa", "name": "early", "directory": str(one), "repo_id": "x", "origin": "user",
         "created_at": "2026-12-08T00:00:00Z"}]}))
    assert assign(str(one), ProjectStore(store.path).load()[1]) == "p-aaaaaaaaaaaa"


# ── view ─────────────────────────────────────────────────────────────────────


def test_view_lists_members_in_fleet_order_with_locations(store, base):
    main = repo(base / "alpha", forge_yml=True)
    wt = worktree(main, base / "alpha-wt", "b")
    record = store.create("alpha", str(main))
    out = view("ok", "", store.load()[1], [("s-2", str(wt)), ("s-1", str(main))])
    (item,) = out["items"]
    assert item["id"] == record.id and item["launchable"] is True and item["launch_blocker"] == ""
    assert item["members"] == [{"session_key": "s-2", "location": "worktree"},
                               {"session_key": "s-1", "location": "root"}]
    assert out["unassigned"] == []


def test_a_zero_session_project_is_listed(store, base):
    record = store.create("alpha", str(repo(base / "alpha", forge_yml=True)))
    out = view("ok", "", store.load()[1], [])
    assert [i["id"] for i in out["items"]] == [record.id] and out["items"][0]["members"] == []


def test_launch_blocker_is_checked_at_the_toplevel_for_a_subdirectory_project(store, base):
    main = repo(base / "alpha")
    (main / "pkg").mkdir()
    record = store.create("pkg", str(main / "pkg"))
    assert launch_blocker(record) == "no .claude/forge-project.yml in %s" % main
    (main / "pkg" / ".claude").mkdir()
    (main / "pkg" / ".claude" / "forge-project.yml").write_text("x: 1\n")
    assert launch_blocker(record).startswith("no .claude/forge-project.yml"), "the subdirectory file is not where ensure looks"
    (main / ".claude").mkdir()
    (main / ".claude" / "forge-project.yml").write_text("x: 1\n")
    assert launch_blocker(record) == ""


def test_launch_blocker_reports_a_missing_directory_and_a_lost_repository(store, base):
    main = repo(base / "alpha")
    record = store.create("alpha", str(main))
    shutil.rmtree(main / ".git")
    repo_identity.clear_cache()
    assert launch_blocker(record) == "no longer a Git repository"
    shutil.rmtree(main)
    assert launch_blocker(record) == "directory missing"


def test_an_unavailable_store_lists_nothing_and_every_session_unassigned(base):
    main = repo(base / "alpha")
    out = view("unavailable", "bad file", [], [("s-1", str(main))])
    assert out["state"] == "unavailable" and out["detail"] == "bad file" and out["items"] == []
    assert out["unassigned"][0]["in_git"] is True


def test_the_module_never_imports_subprocess():
    import ast

    tree = ast.parse(Path(projects_module.__file__).read_text())
    imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
                for alias in node.names}
    assert "subprocess" not in imported and "asyncio" not in imported
