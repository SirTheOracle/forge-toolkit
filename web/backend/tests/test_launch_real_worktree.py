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


# ── cc-start-session-picker: dormant.py's layout against the REAL bin/forge (plan §8) ──────────


def ensure_at(checkout, cwd: Path, name: str, source: Path) -> str:
    """`forge worktree ensure --print-path` run the way launch runs it (cwd = the project directory)."""
    proc = subprocess.run([str(REAL_FORGE), "worktree", "ensure", "--session", name, "--from", str(source),
                           "--allow-dirty-base", "--print-path"], env=child_env(checkout.cfg()),
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120, cwd=str(cwd))
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip().splitlines()[-1]


def path_at(checkout, cwd: Path, name: str, source: Path) -> str:
    proc = subprocess.run([str(REAL_FORGE), "worktree", "path", "--session", name, "--from", str(source)],
                          env=child_env(checkout.cfg()), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=60, cwd=str(cwd))
    assert proc.returncode == 0, proc.stderr
    return proc.stdout.strip()


def dormant_rows(directory: Path):
    from forge_web import dormant

    repo_identity.clear_cache()
    ident = repo_identity.resolve(str(directory), fresh=True)
    layout = dormant.resolve_layout(str(directory), ident)
    assert isinstance(layout, dormant.Layout), layout
    return layout, dormant.scan(ident.repo_id, layout, ())


def assert_parity(checkout, directory: Path, name: str = "p1") -> None:
    printed = ensure_at(checkout, directory, name, directory)
    layout, rows = dormant_rows(directory)
    assert path_at(checkout, directory, name, directory) == os.path.join(layout.parent, "%s-%s" % (layout.prefix, name))
    assert os.path.realpath(printed) == os.path.join(layout.parent, "%s-%s" % (layout.prefix, name))
    assert [(r.name, r.status) for r in rows if r.name == name] == [(name, "dormant")], rows


def git_env() -> dict[str, str]:
    return {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def test_layout_parity_default(checkout, source):
    assert_parity(checkout, source)


def test_layout_parity_custom_prefix_and_absolute_parent(checkout, source, tmp_path):
    parent = Path(os.path.realpath(tmp_path)) / "abs-parent"
    (source / ".claude" / "forge-project.yml").write_text(
        "forge:\n  worktree: {fetch: false, prefix: px, parent: %s}\n" % parent)
    assert_parity(checkout, source)


def test_layout_parity_relative_parent(checkout, source):
    (source / ".claude" / "forge-project.yml").write_text(
        "forge:\n  worktree: {fetch: false, parent: ../rel-parent}\n")
    assert_parity(checkout, source)
    assert (source.parent / "rel-parent" / "src-p1").is_dir()


def test_layout_parity_env_override_with_an_invalid_configured_parent(checkout, source, tmp_path, monkeypatch):
    override = Path(os.path.realpath(tmp_path)) / "override"
    monkeypatch.setenv("FORGE_WORKTREE_PARENT", str(override))
    (source / ".claude" / "forge-project.yml").write_text("forge:\n  worktree: {fetch: false, parent: ''}\n")
    assert_parity(checkout, source)
    assert (override / "src-p1").is_dir()


def test_layout_parity_null_config_values(checkout, source):
    (source / ".claude" / "forge-project.yml").write_text(
        "forge:\n  worktree: {fetch: false, parent: null, prefix: null}\n")
    assert_parity(checkout, source)


def test_layout_parity_from_a_linked_worktree(checkout, source):
    linked = source.parent / "linked"
    subprocess.run(["git", "worktree", "add", "-q", "-b", "side", str(linked)], cwd=source, env=git_env(),
                   check=True, capture_output=True)
    (linked / ".claude").mkdir(exist_ok=True)
    (linked / ".claude" / "forge-project.yml").write_text("forge:\n  worktree: {fetch: false}\n")
    assert_parity(checkout, linked)
    assert (source / ".forge-worktrees" / "src-p1").is_dir(), "anchored at the main working tree"


def test_layout_parity_separate_git_dir_source(checkout, tmp_path):
    base = Path(os.path.realpath(tmp_path))
    work, gitdir = base / "work", base / "sep.git"
    env = git_env()
    subprocess.run(["git", "init", "-q", "-b", "main", "--separate-git-dir", str(gitdir), str(work)], env=env,
                   check=True, capture_output=True)
    (work / ".gitignore").write_text(".dev/\n.claude/\n")
    for args in (("add", ".gitignore"), ("-c", "user.email=t@e", "-c", "user.name=T", "commit", "-q", "-m", "base")):
        subprocess.run(["git", *args], cwd=work, env=env, check=True, capture_output=True)
    (work / ".claude").mkdir()
    (work / ".claude" / "forge-project.yml").write_text("forge:\n  worktree: {fetch: false}\n")
    assert_parity(checkout, work)


def symlinked(source: Path) -> Path:
    """The project saved through a symlink at a DIFFERENT depth, so a logical join of a relative
    parent would land elsewhere than bin/forge's (physical) os.getcwd() join."""
    link = source.parent / "links" / "proj"
    link.parent.mkdir()
    link.symlink_to(source, target_is_directory=True)
    return link


def test_layout_parity_relative_parent_under_a_symlinked_project_path(checkout, source):
    (source / ".claude" / "forge-project.yml").write_text(
        "forge:\n  worktree: {fetch: false, parent: ../rel-parent}\n")
    assert_parity(checkout, symlinked(source))
    assert (source.parent / "rel-parent" / "src-p1").is_dir(), "joined onto the PHYSICAL project path"
    assert not (source.parent / "links" / "rel-parent").exists()


def test_layout_parity_relative_override_under_a_symlinked_project_path(checkout, source, monkeypatch):
    monkeypatch.setenv("FORGE_WORKTREE_PARENT", "../ovr")
    assert_parity(checkout, symlinked(source))
    assert (source.parent / "ovr" / "src-p1").is_dir()


def test_layout_parity_trailing_newline_prefix(checkout, source):
    (source / ".claude" / "forge-project.yml").write_text(
        'forge:\n  worktree: {fetch: false, prefix: "px\\n"}\n')
    assert_parity(checkout, source)
    assert (source / ".forge-worktrees" / "px-p1").is_dir()


def test_layout_parity_nul_byte_in_the_configured_parent(checkout, source):
    (source / ".claude" / "forge-project.yml").write_text(
        'forge:\n  worktree: {fetch: false, parent: "a\\0b"}\n')
    assert_parity(checkout, source)
    assert (source / "ab" / "src-p1").is_dir(), "bash's $(...) drops the NUL"


# ── listing <-> launch contract and the stale-Resume cases (plan §8, review finding 4) ──────────


class RealWorktreeRunner:
    """launch.launch()'s runner with the REAL `forge worktree` and `git`; only `forge spawn` is
    faked (no tmux here)."""

    def __init__(self, cfg) -> None:
        from launch_fixtures import FakeCommands

        self.cfg = cfg
        self.commands = FakeCommands()

    async def execute(self, argv: list[str], cwd: str):
        if argv[:2] == ["forge", "spawn"]:
            root, name = argv[argv.index("--root") + 1], argv[argv.index("--name") + 1]
            return 0, "SPAWNED @%s root=%s\n" % (name, root), "", True
        real = [str(REAL_FORGE), *argv[1:]] if argv[0] == "forge" else argv
        proc = subprocess.run(real, env=child_env(self.cfg), stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=120, cwd=cwd)
        return proc.returncode, proc.stdout, proc.stderr, True


@pytest.fixture
def project(source, tmp_path, checkout, monkeypatch):
    from forge_web.projects import ProjectStore

    monkeypatch.setattr(launch_module, "_inventory", lambda _cfg: ([], "ok", ""))
    store = ProjectStore(Path(os.path.realpath(tmp_path)) / "projects.json")
    record = store.create("src", str(source))
    runner = RealWorktreeRunner(checkout.cfg())

    async def go(name: str):
        repo_identity.clear_cache()
        return await launch_module.launch(runner, launch_module.LaunchSpec(record.id, name, store))

    return {"go": go, "record": record}


async def test_a_listed_dormant_name_resumes_its_worktree_through_launch(checkout, source, project):
    printed = ensure_at(checkout, source, "c1", source)
    _layout, rows = dormant_rows(source)
    assert [(r.name, r.status) for r in rows] == [("c1", "dormant")]
    result = await project["go"](rows[0].name)
    assert result.state == "exited" and result.components["worktree_resumed"] is True
    assert result.summary.startswith("Resumed existing worktree %s for session c1." % printed)


async def test_stale_resume_a_removed_folder_with_its_registration_kept_is_refused(checkout, source, project):
    import shutil

    printed = ensure_at(checkout, source, "c1", source)
    shutil.rmtree(printed)
    assert dormant_rows(source)[1] == [], "the listing no longer offers it"
    result = await project["go"]("c1")
    assert result.state == "refused"
    assert "the worktree record for c1 exists but its folder is gone" in result.summary


async def test_stale_resume_a_removed_and_pruned_worktree_is_started_fresh_by_name(checkout, source, project):
    """Pins today's behaviour of the unchanged name-only POST (the disclosed residual race)."""
    import shutil

    printed = ensure_at(checkout, source, "c1", source)
    shutil.rmtree(printed)
    subprocess.run(["git", "worktree", "prune"], cwd=source, env=git_env(), check=True, capture_output=True)
    assert dormant_rows(source)[1] == []
    result = await project["go"]("c1")
    assert result.state == "exited" and result.components["worktree_resumed"] is False
    assert os.path.isdir(printed)
