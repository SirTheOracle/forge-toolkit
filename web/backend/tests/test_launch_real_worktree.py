"""Pins the `PLAN ...` contract and reattach against the REAL bin/forge (no tmux, no spawn).

launch.py parses `forge worktree ensure --dry-run` and trusts `--print-path`; these tests run the
checkout's own bin/forge through child_env() in a throwaway repository, so a change to either
output breaks here before it can break a launch.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from forge_web import launch as launch_module
from forge_web import repo_identity
from forge_web.config import child_env

REAL_FORGE = Path(__file__).resolve().parents[3] / "bin" / "forge"


@pytest.fixture
def source(tmp_path: Path, checkout, monkeypatch) -> Path:
    if not REAL_FORGE.is_file():
        pytest.skip("bin/forge not found next to web/")
    base = Path(os.path.realpath(tmp_path))
    for key, value in (("FORGE_TMUX_LIST", str(base / "tmux.tsv")),
                       ("FORGE_REGISTRY_FILE", str(base / "registry.yml")),
                       ("FORGE_WATCH_ROOTS_FILE", str(base / "watch-roots"))):
        (base / Path(value).name).write_text("")
        monkeypatch.setenv(key, value)
        checkout.env[key] = value                 # cfg.inherited_overrides is read from this
    src = base / "src"
    (src / ".claude").mkdir(parents=True)
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    for args in (("init", "-q", "-b", "main"), ("-c", "user.email=t@e", "-c", "user.name=T", "commit", "-q",
                                                "--allow-empty", "-m", "base")):
        subprocess.run(["git", *args], cwd=src, env=env, check=True, capture_output=True)
    (src / ".gitignore").write_text(".dev/\n.claude/\n")
    subprocess.run(["git", "add", ".gitignore"], cwd=src, env=env, check=True, capture_output=True)
    subprocess.run(["git", "-c", "user.email=t@e", "-c", "user.name=T", "commit", "-q", "-m", "ignore"],
                   cwd=src, env=env, check=True, capture_output=True)
    (src / ".claude" / "forge-project.yml").write_text("forge:\n  worktree: {fetch: false}\n")
    repo_identity.clear_cache()
    return src


def run(checkout, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([str(REAL_FORGE), *args], env=child_env(checkout.cfg()), stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=120)


def test_the_dry_run_lines_parse_and_satisfy_the_suffix_assertion(checkout, source):
    proc = run(checkout, "worktree", "ensure", "--session", "s1", "--from", str(source),
               "--allow-dirty-base", "--dry-run")
    assert proc.returncode == 0, proc.stderr
    info = launch_module.parse_plan(proc.stdout, "s1")
    assert info is not None, proc.stdout
    assert info.path_stem == str(source / ".forge-worktrees" / "src-")
    assert info.branch_stem == "forge/"
    assert (info.tracked_dirty, info.untracked, info.ahead) == (False, 0, 0)
    assert not (source / ".forge-worktrees").exists(), "a dry run creates nothing"


def test_an_untracked_only_source_reports_tracked_dirty_no_and_untracked(checkout, source):
    (source / "notes.txt").write_text("scratch\n")
    proc = run(checkout, "worktree", "ensure", "--session", "s1", "--from", str(source),
               "--allow-dirty-base", "--dry-run")
    info = launch_module.parse_plan(proc.stdout, "s1")
    assert info is not None and info.tracked_dirty is False and info.untracked >= 1


def test_print_path_creates_the_predicted_worktree_and_a_second_run_reattaches(checkout, source):
    plan = launch_module.parse_plan(run(checkout, "worktree", "ensure", "--session", "c1", "--from", str(source),
                                        "--allow-dirty-base", "--dry-run").stdout, "c1")
    first = run(checkout, "worktree", "ensure", "--session", "c1", "--from", str(source),
                "--allow-dirty-base", "--print-path")
    assert first.returncode == 0, first.stderr
    printed = first.stdout.strip().splitlines()[-1]
    assert os.path.realpath(printed) == os.path.realpath(plan.path_stem + "c1")
    branch = subprocess.run(["git", "-C", printed, "symbolic-ref", "--short", "HEAD"], capture_output=True,
                            text=True).stdout.strip()
    assert branch == plan.branch_stem + "c1"
    common = repo_identity.resolve(str(source), fresh=True).repo_id
    assert launch_module.registered(common, printed) is True
    assert repo_identity.resolve(printed, fresh=True).repo_id == common
    listing_before = sorted(os.listdir(source / ".forge-worktrees"))
    second = run(checkout, "worktree", "ensure", "--session", "c1", "--from", str(source),
                 "--allow-dirty-base", "--print-path")
    assert second.returncode == 0, second.stderr
    assert second.stdout.strip().splitlines()[-1] == printed, "reattach prints the same path (C11)"
    assert sorted(os.listdir(source / ".forge-worktrees")) == listing_before, "nothing new was created"
