"""dormant.py: a project's not-running session worktrees, from file reads only
(cc-start-session-picker plan §4, §5 item 2, §8). Real temporary git repositories throughout."""

from __future__ import annotations

import ast
import os
import re
import shutil
from pathlib import Path

import pytest

from forge_web import dormant, models, repo_identity
from launch_fixtures import git, make_repo


@pytest.fixture(autouse=True)
def _fresh_memo():
    repo_identity.clear_cache()
    yield
    repo_identity.clear_cache()


@pytest.fixture
def base(tmp_path: Path) -> Path:
    return Path(os.path.realpath(tmp_path))


def config(repo: Path, text: str) -> None:
    (repo / ".claude" / "forge-project.yml").write_text(text)


def add_worktree(repo: Path, path: Path, branch: str | None = None, *, detach: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if detach:
        git("worktree", "add", "-q", "--detach", str(path), cwd=repo)
    else:
        git("worktree", "add", "-q", "-b", branch or "forge/" + path.name, str(path), cwd=repo)
    return Path(os.path.realpath(path))


def session_path(repo: Path, name: str) -> Path:
    return repo / ".forge-worktrees" / ("%s-%s" % (repo.name, name))


def layout_of(directory: Path, env: dict[str, str] | None = None):
    ident = repo_identity.resolve(str(directory), fresh=True)
    return dormant.resolve_layout(str(directory), ident, env or {})


def listing(directory: Path, live=(), env: dict[str, str] | None = None):
    ident = repo_identity.resolve(str(directory), fresh=True)
    layout = dormant.resolve_layout(str(directory), ident, env or {})
    assert isinstance(layout, dormant.Layout), layout
    return dormant.scan(ident.repo_id, layout, live)


def rows(result) -> list[tuple[str, str, str | None]]:
    return [(r.name, r.status, r.reason) for r in result]


# ── default layout, branch, detached HEAD ─────────────────────────────────────


def test_the_default_layout_lists_a_session_worktree_as_dormant_with_its_branch(base):
    repo = make_repo(base / "fixture")
    add_worktree(repo, session_path(repo, "fixture-1"), "forge/fixture-1")
    (row,) = listing(repo)
    assert (row.name, row.branch, row.status, row.reason) == ("fixture-1", "forge/fixture-1", "dormant", None)


def test_a_worktree_whose_branch_moved_lists_under_its_leaf_name_with_the_current_branch(base):
    repo = make_repo(base / "fixture")
    wt = add_worktree(repo, session_path(repo, "s1"), "forge/s1")
    git("checkout", "-q", "-b", "feat/x", cwd=wt)
    (row,) = listing(repo)
    assert (row.name, row.branch, row.status) == ("s1", "feat/x", "dormant")


def test_a_detached_head_reads_as_detached_at_its_short_sha(base):
    repo = make_repo(base / "fixture")
    add_worktree(repo, session_path(repo, "s1"), detach=True)
    sha = git("rev-parse", "HEAD", cwd=repo).strip()
    (row,) = listing(repo)
    assert row.branch == "detached at %s" % sha[:7] and row.status == "dormant"


@pytest.mark.parametrize("head,expected", [
    ("ref: refs/heads/feat/x\n", "feat/x"),
    ("ref: refs/remotes/origin/main\n", "remotes/origin/main"),
    ("ref: refs/heads/.invalid\n", None),
    ("a41c9e2" + "0" * 33 + "\n", "detached at a41c9e2"),
    ("b" * 64 + "\n", "detached at bbbbbbb"),
    ("garbage\n", None),
    ("", None),
])
def test_branch_of_reads_the_admin_head(base, head, expected):
    admin = base / "admin"
    admin.mkdir()
    (admin / "HEAD").write_text(head)
    assert dormant.branch_of(str(admin)) == expected


def test_branch_of_an_unreadable_head_is_none(base):
    assert dormant.branch_of(str(base / "missing")) is None


# ── configured layout (mirror of bin/forge _worktree_cfg + cmd_worktree) ─────


def test_a_custom_prefix_is_honoured(base):
    repo = make_repo(base / "fixture")
    config(repo, "forge:\n  worktree:\n    prefix: px\n")
    add_worktree(repo, repo / ".forge-worktrees" / "px-s1")
    add_worktree(repo, session_path(repo, "old"))                 # the default stem no longer fits
    assert rows(listing(repo)) == [("s1", "dormant", None), ("fixture-old", "not_resumable", "outside_layout")]


@pytest.mark.parametrize("text,parent,prefix", [
    ('forge:\n  worktree:\n    prefix: "px\\n"\n', ".forge-worktrees", "px"),
    ('forge:\n  worktree:\n    prefix: "\\n"\n', ".forge-worktrees", "fixture"),
    ('forge:\n  worktree:\n    parent: "\\n"\n', ".forge-worktrees", "fixture"),
    ('forge:\n  worktree:\n    parent: "a\\0b"\n', "ab", "fixture"),
])
def test_trailing_newlines_and_nul_bytes_drop_like_bin_forge_command_substitution(base, text, parent, prefix):
    repo = make_repo(base / "fixture")
    config(repo, text)
    assert layout_of(repo) == dormant.Layout(parent=str(repo / parent), prefix=prefix, main_root=str(repo))


def test_only_trailing_newlines_drop_from_a_setting(base):
    repo = make_repo(base / "fixture")
    config(repo, 'forge:\n  worktree:\n    prefix: "px\\t"\n')
    assert layout_of(repo).prefix == "px\t"


def test_the_override_is_used_as_given(base):
    repo = make_repo(base / "fixture")
    assert layout_of(repo, {"FORGE_WORKTREE_PARENT": str(base / "ovr\n")}).parent == str(base / "ovr\n")


def test_an_absolute_configured_parent_is_honoured(base):
    repo = make_repo(base / "fixture")
    config(repo, "forge:\n  worktree:\n    parent: %s\n" % (base / "elsewhere"))
    add_worktree(repo, base / "elsewhere" / "fixture-s1")
    assert rows(listing(repo)) == [("s1", "dormant", None)]


def test_a_relative_configured_parent_resolves_against_the_project_directory(base):
    repo = make_repo(base / "fixture")
    config(repo, "forge:\n  worktree:\n    parent: ../siblings\n")
    layout = layout_of(repo)
    assert layout.parent == str(base / "siblings")
    add_worktree(repo, base / "siblings" / "fixture-s1")
    assert rows(listing(repo)) == [("s1", "dormant", None)]


def test_forge_worktree_parent_overrides_the_configured_parent(base):
    repo = make_repo(base / "fixture")
    config(repo, "forge:\n  worktree:\n    parent: %s\n" % (base / "configured"))
    env = {"FORGE_WORKTREE_PARENT": str(base / "override")}
    assert layout_of(repo, env).parent == str(base / "override")
    add_worktree(repo, base / "override" / "fixture-s1")
    assert rows(listing(repo, env=env)) == [("s1", "dormant", None)]


@pytest.mark.parametrize("parent", ['""', "5", "[a]", "true"])
def test_an_invalid_configured_parent_does_not_error_under_the_override(base, parent):
    repo = make_repo(base / "fixture")
    config(repo, "forge:\n  worktree:\n    parent: %s\n" % parent)
    assert isinstance(layout_of(repo), dormant.LayoutError)               # without the override: refused
    env = {"FORGE_WORKTREE_PARENT": str(base / "override")}
    assert layout_of(repo, env) == dormant.Layout(parent=str(base / "override"), prefix="fixture",
                                                  main_root=str(repo))


def test_an_empty_override_is_the_same_as_none(base):
    repo = make_repo(base / "fixture")
    assert layout_of(repo, {"FORGE_WORKTREE_PARENT": ""}).parent == str(repo / ".forge-worktrees")


@pytest.mark.parametrize("text", [
    "", "project:\n  name: x\n", "forge:\n", "forge: null\n", "forge:\n  worktree: null\n",
    "forge:\n  worktree:\n    parent: null\n    prefix: null\n", "forge:\n  worktree: {}\n",
])
def test_null_or_absent_values_take_the_defaults(base, text):
    repo = make_repo(base / "fixture")
    config(repo, text)
    assert layout_of(repo) == dormant.Layout(parent=str(repo / ".forge-worktrees"), prefix="fixture",
                                             main_root=str(repo))


@pytest.mark.parametrize("prefix", ['""', '"."', '".."', '"a/b"', '"a\\\\b"', '"a\\0b"', "5", '"~"'])
def test_an_unsafe_explicit_prefix_is_layout_unreadable(base, prefix):
    repo = make_repo(base / "fixture")
    config(repo, "forge:\n  worktree:\n    prefix: %s\n" % prefix)
    result = layout_of(repo)
    assert result == dormant.LayoutError("config_invalid")
    assert result.detail == "Its forge.worktree settings are not valid."


def test_an_explicitly_empty_parent_without_the_override_is_layout_unreadable(base):
    repo = make_repo(base / "fixture")
    config(repo, 'forge:\n  worktree:\n    parent: ""\n')
    assert layout_of(repo) == dormant.LayoutError("config_invalid")


@pytest.mark.parametrize("text,code", [
    ("forge: [unclosed\n", "config_unreadable"),
    ("- a\n- b\n", "config_unreadable"),
    ("forge: 5\n", "config_invalid"),
    ("forge:\n  worktree: [a]\n", "config_invalid"),
])
def test_a_malformed_config_is_layout_unreadable_with_a_fixed_sentence(base, text, code):
    repo = make_repo(base / "fixture")
    config(repo, text)
    result = layout_of(repo)
    assert result == dormant.LayoutError(code)
    assert "/" not in result.detail.replace(".claude/forge-project.yml", "")


def test_a_missing_config_is_layout_unreadable(base):
    repo = make_repo(base / "fixture")
    (repo / ".claude" / "forge-project.yml").unlink()
    assert layout_of(repo) == dormant.LayoutError("config_unreadable")


def test_a_symlinked_parent_resolves_to_its_physical_spelling(base):
    repo = make_repo(base / "fixture")
    (base / "real").mkdir()
    os.symlink(base / "real", base / "link")
    config(repo, "forge:\n  worktree:\n    parent: %s\n" % (base / "link" / "not-yet"))
    assert layout_of(repo).parent == str(base / "real" / "not-yet")
    add_worktree(repo, base / "link" / "not-yet" / "fixture-s1")
    assert rows(listing(repo)) == [("s1", "dormant", None)]


def test_a_linked_worktree_source_anchors_the_layout_at_the_main_working_tree(base):
    repo = make_repo(base / "fixture")
    linked = add_worktree(repo, base / "linked", "side")
    (linked / ".claude").mkdir(exist_ok=True)
    (linked / ".claude" / "forge-project.yml").write_text("project:\n  name: x\n")
    layout = layout_of(linked)
    assert layout == dormant.Layout(parent=str(repo / ".forge-worktrees"), prefix="fixture", main_root=str(repo))
    add_worktree(repo, session_path(repo, "s1"))
    assert ("s1", "dormant", None) in rows(listing(linked))
    assert ("linked", "not_resumable", "outside_layout") in rows(listing(linked))


def test_a_separate_git_dir_source_anchors_the_layout_at_the_git_dir(base):
    work, gitdir = base / "work", base / "sep.git"
    git("init", "-q", "-b", "main", "--separate-git-dir", str(gitdir), str(work))
    git("-c", "user.email=t@e", "-c", "user.name=T", "commit", "-q", "--allow-empty", "-m", "base", cwd=work)
    (work / ".claude").mkdir()
    (work / ".claude" / "forge-project.yml").write_text("project:\n  name: x\n")
    # `git worktree list --porcelain` reports the git dir itself as the main working tree here,
    # so bin/forge's default parent and prefix are anchored there (pinned against the real CLI
    # in test_launch_real_worktree.py).
    assert layout_of(work) == dormant.Layout(parent=str(gitdir / ".forge-worktrees"), prefix="sep.git",
                                             main_root=str(gitdir))


# ── the scan ──────────────────────────────────────────────────────────────────


def test_no_worktrees_directory_is_an_empty_ok_listing(base):
    repo = make_repo(base / "fixture")
    assert not (repo / ".git" / "worktrees").exists()
    assert listing(repo) == []


def test_an_unreadable_worktrees_directory_is_a_scan_error(base):
    if os.geteuid() == 0:
        pytest.skip("root reads a mode-000 directory")
    repo = make_repo(base / "fixture")
    add_worktree(repo, session_path(repo, "s1"))
    admin = repo / ".git" / "worktrees"
    admin.chmod(0)
    try:
        result = listing(repo)
    finally:
        admin.chmod(0o755)
    assert result == dormant.ScanError("worktrees_unreadable")
    assert result.detail == "Its worktree list could not be read."


def test_an_admin_dir_removed_between_listdir_and_read_is_skipped(base, monkeypatch):
    repo = make_repo(base / "fixture")
    add_worktree(repo, session_path(repo, "s1"))
    real_listdir = os.listdir
    monkeypatch.setattr(dormant.os, "listdir", lambda path: [*real_listdir(path), "vanished"])
    assert rows(listing(repo)) == [("s1", "dormant", None)]


def test_a_registered_record_whose_folder_is_gone_is_skipped(base):
    repo = make_repo(base / "fixture")
    gone = add_worktree(repo, session_path(repo, "gone"))
    add_worktree(repo, session_path(repo, "kept"))
    shutil.rmtree(gone)
    assert rows(listing(repo)) == [("kept", "dormant", None)]


def test_display_predicate_a_live_root_equal_to_the_worktree_hides_it(base):
    repo = make_repo(base / "fixture")
    running = add_worktree(repo, session_path(repo, "running"))
    add_worktree(repo, session_path(repo, "idle"))
    assert rows(listing(repo, live=[("running", str(running))])) == [("idle", "dormant", None)]


def test_display_predicate_not_launch_guard_a_live_root_inside_the_worktree_hides_it(base):
    """Launch's occupancy guard compares exact realpaths only; the DISPLAY is stricter on purpose."""
    repo = make_repo(base / "fixture")
    wt = add_worktree(repo, session_path(repo, "s1"))
    (wt / "sub").mkdir()
    assert listing(repo, live=[("other-name", str(wt / "sub"))]) == []
    # A sibling whose path merely shares the prefix is NOT inside it.
    assert rows(listing(repo, live=[("x", str(wt) + "-sibling")])) == [("s1", "dormant", None)]


def test_a_live_name_elsewhere_is_name_in_use_with_branch_and_activity_still_shown(base):
    repo = make_repo(base / "fixture")
    add_worktree(repo, session_path(repo, "spike"), "forge/spike")
    (row,) = listing(repo, live=[("spike", str(base / "some-other-root"))])
    assert (row.name, row.status, row.reason) == ("spike", "not_resumable", "name_in_use")
    assert row.branch == "forge/spike" and row.last_activity is not None


def test_a_worktree_outside_the_current_layout_is_listed_under_its_leaf(base):
    repo = make_repo(base / "fixture")
    add_worktree(repo, base / "hand-made", "hand")
    (row,) = listing(repo)
    assert (row.name, row.status, row.reason, row.branch) == ("hand-made", "not_resumable", "outside_layout", "hand")


def test_a_stem_only_leaf_is_outside_the_layout(base):
    repo = make_repo(base / "fixture")
    add_worktree(repo, repo / ".forge-worktrees" / "fixture-", "odd")
    assert rows(listing(repo)) == [("fixture-", "not_resumable", "outside_layout")]


def test_a_dotted_name_inside_the_layout_is_unsupported(base):
    repo = make_repo(base / "fixture")
    add_worktree(repo, session_path(repo, "v1.2"), "forge/v1.2")
    assert rows(listing(repo)) == [("v1.2", "not_resumable", "unsupported_name")]


def test_a_valid_worktree_after_600_irrelevant_or_running_entries_is_listed(base):
    """Complete scan, no cap (review finding 2)."""
    repo = make_repo(base / "fixture")
    admin = repo / ".git" / "worktrees"
    running = add_worktree(repo, session_path(repo, "running"))
    for n in range(600):
        entry = admin / ("aaa-%03d" % n)
        entry.mkdir(parents=True)
        (entry / "gitdir").write_text(str(base / "gone" / str(n) / ".git") + "\n")
    add_worktree(repo, session_path(repo, "zzz-last"))
    assert rows(listing(repo, live=[("running", str(running))])) == [("zzz-last", "dormant", None)]


def test_rows_sort_dormant_first_then_newest_activity_then_name_with_unknown_last(base, monkeypatch):
    repo = make_repo(base / "fixture")
    for name in ("b-old", "a-new", "c-unknown", "d-same", "e-same"):
        add_worktree(repo, session_path(repo, name))
    add_worktree(repo, session_path(repo, "busy"))
    stamps = {"b-old": 1000.0, "a-new": 3000.0, "c-unknown": None, "d-same": 2000.0, "e-same": 2000.0,
              "busy": 9000.0}
    monkeypatch.setattr(dormant, "_activity_ts",
                        lambda admin, wt: stamps[os.path.basename(wt).removeprefix("fixture-")])
    result = listing(repo, live=[("busy", str(base / "elsewhere"))])
    assert [r.name for r in result] == ["a-new", "d-same", "e-same", "b-old", "c-unknown", "busy"]
    assert result[-1].status == "not_resumable"
    assert result[4].last_activity is None


def test_last_activity_is_iso_utc_z_from_the_newest_of_four_file_times(base):
    repo = make_repo(base / "fixture")
    wt = add_worktree(repo, session_path(repo, "s1"))
    admin = repo / ".git" / "worktrees" / "fixture-s1"
    for path in (admin / "logs" / "HEAD", admin / "index", admin / "HEAD"):
        if path.exists():
            os.utime(path, (1_700_000_000, 1_700_000_000))
    (wt / ".dev").mkdir()
    os.utime(wt / ".dev", (1_765_897_331, 1_765_897_331))
    (row,) = listing(repo)
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", row.last_activity)
    assert row.last_activity == "2025-12-16T15:02:11Z"
    assert dormant.last_activity(str(base / "none"), str(base / "none")) is None


# ── public sentences, parity, purity ─────────────────────────────────────────


@pytest.mark.parametrize("blocker,sentence", [
    ("directory missing", "Its folder is missing."),
    ("no longer a Git repository", "It is no longer a Git repository."),
    ("no .claude/forge-project.yml in /Users/me/project", "It has no .claude/forge-project.yml."),
    ("something new", "It can't be started right now."),
])
def test_public_blocker_never_carries_a_path(blocker, sentence):
    assert dormant.public_blocker(blocker) == sentence


def test_every_public_detail_is_a_fixed_sentence_without_a_path():
    sentences = [*dormant.BLOCKER_DETAIL.values(), dormant.BLOCKER_FALLBACK, dormant.TMUX_UNAVAILABLE_DETAIL,
                 *dormant.LAYOUT_DETAIL.values()]
    assert len(sentences) == 10, "the plan's fixed set (3 + 1 + 5) plus the unknown-blocker fallback"
    for sentence in sentences:
        assert sentence.endswith(".") and "/" not in sentence.replace(".claude/forge-project.yml", "")


def test_the_name_rule_is_the_one_post_api_spawn_accepts():
    # dormant uses the rule POST /api/spawn's model validates with; models == launch is pinned by
    # tests/test_actions.py::test_the_session_name_pattern_is_the_launch_pattern.
    assert dormant.NAME_RE.pattern == models.SESSION_NAME_RE


def test_the_module_never_imports_subprocess():
    tree = ast.parse(Path(dormant.__file__).read_text())
    imported = {alias.name.split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.Import)
                for alias in node.names}
    imported |= {(node.module or "").split(".")[0] for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert not imported & {"subprocess", "asyncio", "multiprocessing", "pty"}
    assert "os.system" not in Path(dormant.__file__).read_text() and "popen" not in Path(dormant.__file__).read_text().lower()
