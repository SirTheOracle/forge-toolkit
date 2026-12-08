"""repo_identity.resolve() derives the git common dir by FILE READS; real `git` is the oracle."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from forge_web import repo_identity


def git(*args: str, cwd: Path | None = None) -> str:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True,
                          text=True).stdout.strip()


def init_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    git("init", "-q", "-b", "main", cwd=path)
    git("-c", "user.email=t@e", "-c", "user.name=T", "commit", "-q", "--allow-empty", "-m", "base", cwd=path)
    return path


def oracle(path: Path) -> str:
    return os.path.realpath(git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=path))


@pytest.fixture(autouse=True)
def _fresh_memo():
    repo_identity.clear_cache()
    yield
    repo_identity.clear_cache()


@pytest.fixture
def layout(tmp_path: Path) -> dict[str, Path]:
    tmp_path = Path(os.path.realpath(tmp_path))
    main = init_repo(tmp_path / "proj")
    (main / "sub" / "deeper").mkdir(parents=True)
    git("worktree", "add", "-q", "-b", "sib", str(tmp_path / "proj-sibling"), cwd=main)
    git("worktree", "add", "-q", "-b", "nested", str(main / ".forge-worktrees" / "proj-s1"), cwd=main)
    clone = init_repo(tmp_path / "proj-clone")                       # similar name, separate repo
    bare = tmp_path / "bare.git"
    git("clone", "-q", "--bare", str(main), str(bare))
    git("worktree", "add", "-q", "-b", "frombare", str(tmp_path / "bare-wt"), cwd=bare)
    plain = tmp_path / "plain"
    plain.mkdir()
    return {"main": main, "sub": main / "sub" / "deeper", "sibling": tmp_path / "proj-sibling",
            "nested": main / ".forge-worktrees" / "proj-s1", "clone": clone, "bare_wt": tmp_path / "bare-wt",
            "plain": plain}


@pytest.mark.parametrize("which", ["main", "sub", "sibling", "nested", "clone", "bare_wt"])
def test_repo_id_matches_git_common_dir_in_every_git_layout(layout, which):
    assert repo_identity.resolve(str(layout[which])).repo_id == oracle(layout[which])


def test_worktrees_of_one_repository_share_its_identity_and_a_clone_does_not(layout):
    ids = {k: repo_identity.resolve(str(layout[k])).repo_id for k in ("main", "sibling", "nested", "clone")}
    assert ids["main"] == ids["sibling"] == ids["nested"]
    assert ids["clone"] != ids["main"]


def test_linked_is_true_only_for_linked_worktrees(layout):
    assert repo_identity.resolve(str(layout["main"])).linked is False
    assert repo_identity.resolve(str(layout["sub"])).linked is False
    for which in ("sibling", "nested", "bare_wt"):
        assert repo_identity.resolve(str(layout[which])).linked is True


def test_toplevel_and_main_worktree(layout):
    main = repo_identity.resolve(str(layout["main"]))
    assert main.toplevel == str(layout["main"]) and main.main_worktree == str(layout["main"])
    sub = repo_identity.resolve(str(layout["sub"]))
    assert sub.toplevel == str(layout["main"])
    nested = repo_identity.resolve(str(layout["nested"]))
    assert nested.toplevel == str(layout["nested"]) and nested.main_worktree == str(layout["main"])
    # A bare repository's common dir is not ".git": there is no main checkout.
    assert repo_identity.resolve(str(layout["bare_wt"])).main_worktree is None


def test_non_git_and_garbage_inputs_are_not_a_repository(layout, tmp_path):
    assert repo_identity.resolve(str(layout["plain"])) == repo_identity.NOT_GIT
    assert repo_identity.resolve(str(tmp_path / "missing")).repo_id is None
    assert repo_identity.resolve("").repo_id is None
    assert repo_identity.resolve("a\x00b").repo_id is None


def test_an_unreadable_or_oversized_gitfile_is_not_a_repository(tmp_path):
    odd = tmp_path / "odd"
    odd.mkdir()
    (odd / ".git").write_text("gitdir: " + "x" * 5000)
    assert repo_identity.resolve(str(odd)).repo_id is None
    (odd / ".git").write_text("not a pointer\n")
    repo_identity.clear_cache()
    assert repo_identity.resolve(str(odd)).repo_id is None


def test_results_are_memoised_for_ten_seconds_and_fresh_bypasses(tmp_path):
    late = tmp_path / "late"
    late.mkdir()
    assert repo_identity.resolve(str(late), now=100.0).repo_id is None
    init_dir = late / ".git"
    git("init", "-q", str(late))
    assert init_dir.is_dir()
    assert repo_identity.resolve(str(late), now=105.0).repo_id is None, "memoised"
    assert repo_identity.resolve(str(late), now=111.0).repo_id == oracle(late), "expired"
    repo_identity.clear_cache()
    assert repo_identity.resolve(str(late), now=0.0, fresh=True).repo_id == oracle(late)
