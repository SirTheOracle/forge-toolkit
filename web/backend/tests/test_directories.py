"""The folder browser lists directory NAMES only (plan §3.5, C8)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from forge_web import repo_identity
from forge_web.directories import LIST_MAX, DirectoryError, list_directory, shortcut_roots
from forge_web.projects import ProjectStore


@pytest.fixture(autouse=True)
def _fresh_memo():
    repo_identity.clear_cache()
    yield
    repo_identity.clear_cache()


@pytest.fixture
def base(tmp_path: Path) -> Path:
    return Path(os.path.realpath(tmp_path))


def git_init(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True, capture_output=True)
    return path


def ls(path, base: Path, *, hidden=False, records=None, shortcuts=()):
    return list_directory(path, hidden=hidden, records=records or [], shortcuts=shortcuts,
                          home=str(base / "home"))


def test_the_default_is_home(base):
    (base / "home" / "projects").mkdir(parents=True)
    out = ls(None, base)
    assert out["path"] == str(base / "home")
    assert [e["name"] for e in out["entries"]] == ["projects"]
    assert out["shortcuts"][0] == {"name": "Home", "directory": str(base / "home")}


@pytest.mark.parametrize("bad", ["relative", "~", "~/x", "/a\x00b", "/" + "a" * 4097, ""])
def test_relative_nul_and_overlong_paths_are_422(base, bad):
    with pytest.raises(DirectoryError) as excinfo:
        ls(bad, base)
    assert (excinfo.value.status, excinfo.value.code) == (422, "invalid_directory")


def test_missing_is_404_and_a_file_is_422(base):
    with pytest.raises(DirectoryError) as missing:
        ls(str(base / "nope"), base)
    assert (missing.value.status, missing.value.code) == (404, "directory_not_found")
    (base / "f.txt").write_text("secret contents")
    with pytest.raises(DirectoryError) as afile:
        ls(str(base / "f.txt"), base)
    assert (afile.value.status, afile.value.code) == (422, "not_a_directory")


def test_files_are_never_listed_and_nothing_carries_file_facts(base):
    (base / "dir").mkdir()
    (base / "file.txt").write_text("secret contents")
    out = ls(str(base), base)
    assert [e["name"] for e in out["entries"]] == ["dir"]
    assert set(out) == {"path", "parent", "in_git", "repo_toplevel", "project", "entries", "truncated",
                        "skipped", "shortcuts"}
    assert set(out["entries"][0]) == {"name", "path", "is_git", "is_symlink"}
    assert "secret" not in repr(out) and "file.txt" not in repr(out)


def test_dot_directories_only_with_hidden(base):
    (base / ".hidden").mkdir()
    (base / "shown").mkdir()
    assert [e["name"] for e in ls(str(base), base)["entries"]] == ["shown"]
    assert [e["name"] for e in ls(str(base), base, hidden=True)["entries"]] == [".hidden", "shown"]


def test_a_symlink_to_a_directory_is_listed_and_opens_at_its_realpath(base):
    (base / "real").mkdir()
    (base / "alias").symlink_to(base / "real", target_is_directory=True)
    entries = {e["name"]: e for e in ls(str(base), base)["entries"]}
    assert entries["alias"]["is_symlink"] is True and entries["real"]["is_symlink"] is False
    assert ls(entries["alias"]["path"], base)["path"] == str(base / "real")


def test_a_broken_symlink_is_skipped_and_counted(base):
    (base / "dangling").symlink_to(base / "gone")
    out = ls(str(base), base)
    assert out["entries"] == [] and out["skipped"] == 1


def test_dot_dot_is_normalised_away(base):
    (base / "a" / "b").mkdir(parents=True)
    out = ls(str(base / "a" / "b" / ".." / "." / "b"), base)
    assert out["path"] == str(base / "a" / "b") and ".." not in out["path"]
    assert out["parent"] == str(base / "a")
    assert ls("/", base)["parent"] is None


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads mode-000 directories")
def test_an_unreadable_directory_is_403_with_no_traceback(base):
    locked = base / "locked"
    locked.mkdir()
    locked.chmod(0)
    try:
        with pytest.raises(DirectoryError) as excinfo:
            ls(str(locked), base)
        assert (excinfo.value.status, excinfo.value.code) == (403, "directory_unreadable")
        assert "Traceback" not in excinfo.value.detail
    finally:
        locked.chmod(0o755)


def test_more_than_500_folders_is_truncated(base):
    for n in range(LIST_MAX + 1):
        (base / ("d%04d" % n)).mkdir()
    out = ls(str(base), base)
    assert len(out["entries"]) == LIST_MAX and out["truncated"] is True
    assert out["entries"][0]["name"] == "d0000"


def test_order_is_case_insensitive(base):
    for name in ("beta", "Alpha", "gamma"):
        (base / name).mkdir()
    assert [e["name"] for e in ls(str(base), base)["entries"]] == ["Alpha", "beta", "gamma"]


def test_git_facts_for_entries_and_for_the_listed_directory(base):
    repo = git_init(base / "repo")
    (repo / "sub").mkdir()
    (base / "plain").mkdir()
    entries = {e["name"]: e for e in ls(str(base), base)["entries"]}
    assert entries["repo"]["is_git"] is True and entries["plain"]["is_git"] is False
    inside = ls(str(repo / "sub"), base)
    assert inside["in_git"] is True and inside["repo_toplevel"] == str(repo)
    outside = ls(str(base / "plain"), base)
    assert outside["in_git"] is False and outside["repo_toplevel"] is None and outside["project"] is None


def test_project_is_set_when_the_repository_is_already_saved(base):
    repo = git_init(base / "repo")
    subprocess.run(["git", "-C", str(repo), "-c", "user.email=t@e", "-c", "user.name=T", "commit", "-q",
                    "--allow-empty", "-m", "x"], check=True, capture_output=True)
    store = ProjectStore(base / "p.json")
    record = store.create("mine", str(repo))
    out = ls(str(repo), base, records=store.load()[1])
    assert out["project"] == {"id": record.id, "name": "mine"}


def test_shortcuts_map_to_main_checkouts_and_drop_saved_repositories(base):
    one = git_init(base / "one")
    two = git_init(base / "two")
    plain = base / "plain"
    plain.mkdir()
    subprocess.run(["git", "-C", str(one), "-c", "user.email=t@e", "-c", "user.name=T", "commit", "-q",
                    "--allow-empty", "-m", "x"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(one), "worktree", "add", "-q", "-b", "w", str(base / "one-wt")],
                   check=True, capture_output=True)
    roots = shortcut_roots([str(base / "one-wt"), str(one), str(two), str(plain)])
    assert [(name, directory) for name, directory, _rid in roots] == [("one", str(one)), ("two", str(two))]
    store = ProjectStore(base / "p.json")
    store.create("one", str(one))
    out = ls(str(base), base, records=store.load()[1], shortcuts=roots)
    assert out["shortcuts"] == [{"name": "Home", "directory": str(base / "home")},
                                {"name": "two", "directory": str(two)}]


def test_the_module_never_runs_a_subprocess():
    import ast

    import forge_web.directories as module
    tree = ast.parse(Path(module.__file__).read_text())
    imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
                for alias in node.names}
    imported |= {(node.module or "").split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert not imported & {"subprocess", "asyncio", "shutil"}
