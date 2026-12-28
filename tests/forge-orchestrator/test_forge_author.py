import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLKIT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(TOOLKIT / "lib"))
from forge_author import Refused, Series, git, oid


class AuthorSeriesTest(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.TemporaryDirectory()
        self.addCleanup(self.base.cleanup)
        self.root = Path(self.base.name).resolve()
        git(self.root, "init", "-q")
        git(self.root, "config", "user.email", "test@example.invalid")
        git(self.root, "config", "user.name", "Test")
        (self.root / ".gitignore").write_text(".dev/\n")
        (self.root / ".claude").mkdir()
        (self.root / ".claude/forge-project.yml").write_text("{}")
        (self.root / "change").write_bytes(b"initial")
        (self.root / "delete").write_bytes(b"old")
        (self.root / "mode").write_bytes(b"a\n")
        git(self.root, "add", "--all")
        git(self.root, "commit", "-qm", "fixture")
        self.series = Series(self.root)
        self.author = "delivery-" + "a" * 32
        self.integrator = "delivery-" + "b" * 32

    def prepare(self, mode):
        self.root.joinpath(".claude/forge-project.yml").write_text("routing:\n  author_mode: " + mode + "\n")
        git(self.root, "add", ".claude/forge-project.yml")
        git(self.root, "commit", "-qm", mode)
        self.series.prepare("forge", "12", "slug", "coding-author", "codex-b", self.author)
        return self.root if mode == "in-place" else self.series.work / self.author / "tree"

    def roundtrip(self, mode):
        tree = self.prepare(mode)
        (tree / "change").write_bytes(b"rewritten")
        (tree / "delete").unlink()
        (tree / "mode").chmod(0o755)
        (tree / "binary").write_bytes(bytes(range(255)))
        self.series.checkpoint(1)
        (tree / "change").write_bytes(b"initial")
        (tree / "third").write_bytes(b"new")
        self.series.checkpoint(2)
        self.series.materialize("slug", "coding-author", self.author, "DONE")
        self.series.materialize("slug", "coding-author", self.author, "DONE")
        series = json.loads(self.series.artifact("slug", "author-series.yml").read_text())
        self.assertFalse(list(self.series.work.iterdir()))
        self.assertEqual(series["files"], ["binary", "delete", "mode", "third"])
        self.series.attach_integrator("slug", self.integrator, "claude-sonnet")
        self.series.landing("slug", self.integrator, "apply")
        self.series.landing("slug", self.integrator, "apply")
        if mode != "in-place":
            self.series.landing("slug", self.integrator, "restore")
            self.assertFalse((self.root / "binary").exists())
            self.series.landing("slug", self.integrator, "apply")
        staged = subprocess.run(["git", "-C", str(self.root), "diff", "--cached", "--name-only"],
                                check=True, capture_output=True)
        self.assertEqual(staged.stdout, b"")
        git(self.root, "add", "--all")
        git(self.root, "commit", "-qm", "integrate\n\nForge-Authored-By: codex-b\n"
            f"Forge-Author-Delivery: {self.author}\nForge-Author-Tree: {series['tree']}\nForge-Author-Groups: 1..2")
        self.assertEqual(oid(self.root, "HEAD^{tree}"), series["tree"])
        self.series.finish_integration("slug", "coding", self.integrator, "claude-sonnet", "DONE",
                                       oid(self.root, "HEAD"), "")
        contributors = json.loads(self.series.artifact("slug", "contributors.yml").read_text())
        self.assertEqual(contributors["workers"], ["codex-b"])
        self.assertFalse(self.series.claim.exists())

    def test_scratch(self):
        self.roundtrip("scratch")

    def test_archive(self):
        self.roundtrip("archive")

    def test_in_place(self):
        self.roundtrip("in-place")

    def test_scratch_per_group_with_same_path(self):
        tree = self.prepare("scratch")
        slug = "slug"
        for number in (1, 2):
            (tree / "change").write_bytes(bytes([number]))
            self.series.checkpoint(number)
        self.series.materialize(slug, "coding-author", self.author, "DONE")
        series = json.loads(self.series.artifact(slug, "author-series.yml").read_text())
        for group in series["groups"]:
            number = group["group"]
            integrator = "delivery-" + str(number) * 32
            self.series.attach_integrator(slug, integrator, "claude-sonnet")
            self.series.landing(slug, integrator, "apply", str(number))
            git(self.root, "add", "--", "change")
            git(self.root, "commit", "-qm", "integrate\n\nForge-Authored-By: codex-b\n"
                f"Forge-Author-Delivery: {self.author}\nForge-Author-Tree: {group['tree']}\nForge-Author-Groups: {number}")
            self.assertEqual(oid(self.root, "HEAD^{tree}"), group["tree"])
            self.series.finish_integration(slug, "coding", integrator, "claude-sonnet", "DONE",
                                           oid(self.root, "HEAD"), "")
            self.assertEqual(self.series.claim.exists(), number == 1)

    def test_in_place_serial_overlapping_file_and_paths(self):
        slug = "slug"
        plan = self.series.artifact(slug, "implementation.md")
        plan.parent.mkdir(parents=True)
        plan.write_text("**Landing**: per-group\n\n#### Commit 1: change\n#### Commit 2: remove")
        previous = None
        for number in (1, 2):
            author = "delivery-" + str(number) * 32
            integrator = "delivery-" + str(number + 5) * 32
            self.author = author
            if number == 1:
                tree = self.prepare("in-place")
            else:
                state = self.series.state(slug, "coding-author")
                self.assertEqual(state["next_group"], number)
                self.assertEqual(state["status"], "serial-next")
                self.assertEqual(oid(self.root, "HEAD^{tree}"), previous)
                self.assertEqual((self.root / "change").read_bytes(), bytes([1]))
                self.series.prepare("forge", "12", slug, "coding-author", "codex-b", author)
            (self.root / "change").write_bytes(bytes([number]))
            if number == 1:
                (self.root / "new").write_bytes(b"new")
            else:
                (self.root / "delete").unlink()
            self.series.checkpoint(number)
            with self.assertRaisesRegex(Refused, "AUTHOR_SERIAL_GROUP_LIMIT"):
                self.series.checkpoint(number + 1)
            self.series.materialize(slug, "coding-author", author, "DONE")
            record = json.loads(self.series.artifact(slug, "author-series.yml").read_text())
            group = record["groups"][number - 1]
            self.assertEqual(group["group"], number)
            self.series.attach_integrator(slug, integrator, "claude-sonnet")
            self.series.landing(slug, integrator, "apply", str(number))
            self.assertEqual((self.root / "change").read_bytes(), bytes([number]))
            git(self.root, "add", "--", *group["files"])
            git(self.root, "commit", "-qm", "integrate\n\nForge-Authored-By: codex-b\n"
                f"Forge-Author-Delivery: {author}\nForge-Author-Tree: {group['tree']}\nForge-Author-Groups: {number}")
            previous = oid(self.root, "HEAD^{tree}")
            self.assertEqual(previous, group["tree"])
            self.series.finish_integration(slug, "coding", integrator, "claude-sonnet", "DONE",
                                           oid(self.root, "HEAD"), "")
            self.assertEqual(self.series.claim.exists(), number == 1)
        self.assertEqual((self.root / "new").read_bytes(), b"new")
        self.assertFalse((self.root / "delete").exists())

    def test_in_place_serial_fallback_is_decided_before_claim(self):
        plan = self.series.artifact("slug", "implementation.md")
        plan.parent.mkdir(parents=True)
        plan.write_text("**Landing**: per-group\n\n#### Commit 2: missing first")
        self.root.joinpath(".claude/forge-project.yml").write_text("routing:\n  author_mode: in-place\n")
        state = self.series.state("slug", "coding-author")
        self.assertEqual(state["reason"], "author-fallback:in-place-serial-infeasible")
        self.assertFalse(self.series.claim.exists())
        self.assertEqual((self.root / "change").read_bytes(), b"initial")

    def test_existing_pending_writer_and_broker_writer_refused(self):
        log = self.series.artifact("slug", "forge-log.yml")
        log.parent.mkdir(parents=True)
        log.write_text("entries:\n  - stage: coding\n    response: null\n")
        with self.assertRaisesRegex(Refused, "TREE_BUSY"):
            self.series.gate("forge", "12", "slug", "coding-author", "workspace", {"coding": "commit"}, [])
        log.write_text("entries: []\n")
        with self.assertRaisesRegex(Refused, "TREE_BUSY"):
            self.series.gate("forge", "12", "slug", "coding-author", "workspace", {}, [self.integrator])
        self.assertFalse(self.series.claim.exists())

    def test_tree_claim_guards_foreign_writer_and_quarantines_stale_incarnation(self):
        self.prepare("scratch")
        invoke = "forge_author.subprocess.run"
        with patch(invoke, return_value=subprocess.CompletedProcess(["tmux"], 0, "12\n", "")) as run:
            with self.assertRaisesRegex(Refused, "TREE_CLAIMED"):
                self.series.gate("other", "9", "other-slug", "qa", "live-qa", {}, [])
        call_args = run.call_args[0][0]
        self.assertEqual(call_args[call_args.index("-t") + 1], "=forge:")
        with patch(invoke, return_value=subprocess.CompletedProcess(["tmux"], 0, "13\n", "")):
            with self.assertRaisesRegex(Refused, "TREE_CLAIM_STALE"):
                self.series.gate("other", "9", "other-slug", "coding", "commit", {}, [])
        self.assertTrue(self.series.stale.exists())
        self.assertFalse(self.series.claim.exists())
        with self.assertRaisesRegex(Refused, "TREE_CLAIM_STALE"):
            self.series.gate("other", "9", "other-slug", "coding-author", "workspace", {}, [])

    def prepare_landing(self, mode):
        tree = self.prepare(mode)
        (tree / "change").write_bytes(b"authored")
        self.series.checkpoint(1)
        self.series.materialize("slug", "coding-author", self.author, "DONE")
        self.series.attach_integrator("slug", self.integrator, "claude-sonnet")
        return json.loads(self.series.artifact("slug", "author-series.yml").read_text())

    def run_landing(self, action):
        return subprocess.run(
            [sys.executable, "-B", str(TOOLKIT / "lib/forge_author.py"), str(self.root),
             "landing-worker", "slug", self.integrator, action, "all", "claude-sonnet", "forge", "12"],
            capture_output=True, text=True, timeout=10,
        )

    def assert_restore_preserves_edited_tree(self, mode):
        record = self.prepare_landing(mode)
        applied = self.run_landing("apply")
        self.assertEqual(applied.returncode, 0, applied.stderr)
        (self.root / "change").write_bytes(b"late edit")
        refused = self.run_landing("restore")
        self.assertEqual(refused.returncode, 1)
        self.assertIn("RESTORE_REFUSED", refused.stderr)
        self.assertEqual((self.root / "change").read_bytes(), b"late edit")
        self.assertEqual(oid(self.root, "HEAD"), record["base_head"])
        self.assertEqual(git(self.root, "diff", "--cached"), b"")
        self.assertTrue(self.series.claim.exists())
        (self.root / "change").write_bytes(b"authored")
        restored = self.run_landing("restore")
        self.assertEqual(restored.returncode, 0, restored.stderr)
        self.assertEqual((self.root / "change").read_bytes(), b"initial")

    def test_scratch_restore_refused_preserves_edited_tree(self):
        self.assert_restore_preserves_edited_tree("scratch")

    def test_archive_restore_refused_preserves_edited_tree(self):
        self.assert_restore_preserves_edited_tree("archive")

    def test_crash_after_apply_resumes_the_exact_worktree(self):
        record = self.prepare_landing("scratch")

        def interrupt_after_apply(root, *args, **kwargs):
            result = git(root, *args, **kwargs)
            if args[:2] == ("apply", "--binary"):
                raise InterruptedError("simulated interruption after git apply")
            return result

        with patch("forge_author.git", side_effect=interrupt_after_apply):
            with self.assertRaises(InterruptedError):
                self.series.landing("slug", self.integrator, "apply")
        self.assertEqual(oid(self.root, "HEAD"), record["base_head"])
        self.assertEqual((self.root / "change").read_bytes(), b"authored")
        self.assertEqual(git(self.root, "diff", "--cached"), b"")
        resumed = self.run_landing("apply")
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        self.assertEqual((self.root / "change").read_bytes(), b"authored")
        self.assertEqual(git(self.root, "diff", "--cached"), b"")
        self.assertTrue(self.series.claim.exists())
        (self.root / "change").write_bytes(b"external edit")
        refused = self.run_landing("apply")
        self.assertEqual(refused.returncode, 1)
        self.assertIn("AUTHOR_BASE_MOVED", refused.stderr)
        self.assertEqual((self.root / "change").read_bytes(), b"external edit")

    def test_crash_after_commit_resumes_only_with_protected_result(self):
        record = self.prepare_landing("scratch")
        applied = self.run_landing("apply")
        self.assertEqual(applied.returncode, 0, applied.stderr)
        git(self.root, "add", "--", "change")
        git(self.root, "commit", "-qm", "integrate\n\nForge-Authored-By: codex-b\n"
            f"Forge-Author-Delivery: {self.author}\nForge-Author-Tree: {record['tree']}\n"
            "Forge-Author-Groups: 1..1")
        commit = oid(self.root, "HEAD")
        self.assertEqual(oid(self.root, "HEAD^{tree}"), record["tree"])
        self.assertEqual(oid(self.root, "HEAD^"), record["base_head"])
        self.assertFalse(self.series.artifact("slug", "contributors.yml").exists())

        bridge = (TOOLKIT / "bin/forge-bridge").read_text()
        definitions = []
        for name in ("_author", "_tree_writer_lock", "_ev_probe_author_series",
                     "_author_host_finish", "_author_commit"):
            function = re.search(rf"(?ms)^{name}\(\) [{{(]\n.*?^[}})]$", bridge)
            self.assertIsNotNone(function, name)
            definitions.append(function.group())
        harness = "\n".join(definitions) + r"""
_forge_sibling_bin() { printf '%s\n' "$toolkit_bin"; }
toolkit_bin="$1"
root="$2"
delivery="$3"
fixture_operation="$4"
receipt="$5"
claim="$6"
FORGE_BROKER_BIN=broker_fixture
broker_fixture() {
    python3 -c '
import json, sys
delivery, operation, receipt = sys.argv[1:]
request = json.load(sys.stdin)
if request == {"action": "delivery-result", "delivery_id": delivery}:
    if not receipt:
        sys.exit(3)
    data = {"status": "ok", "operation_count": 1, "operation_ids": [operation]}
else:
    assert request == {"action": "query-result", "operation_id": operation}
    data = {"status": "ok", "delivery_id": delivery, "detail": {"commit": receipt}}
print(json.dumps(data))
' "$delivery" "$fixture_operation" "$receipt"
}
if [ -d "$claim" ] && \
        [ "$(_ev_probe_author_series "$root" slug "$delivery")" != PASS:author-tree-equal ]; then
    exit 7
fi
_author_host_finish "$root" slug coding "$delivery" claude-sonnet DONE /dev/null
"""

        def finish(receipt):
            return subprocess.run(
                ["bash", "-c", harness, "s13", str(TOOLKIT / "bin/forge-bridge"), str(self.root),
                 self.integrator, "op-" + "c" * 32, receipt, str(self.series.claim)],
                capture_output=True, text=True, timeout=15,
            )

        for receipt, expected_status in (("", 3), (record["base_head"], 1)):
            with self.subTest(receipt=receipt or "missing"):
                refused = finish(receipt)
                self.assertEqual(refused.returncode, expected_status, refused.stderr)
                self.assertTrue(self.series.claim.exists())
                self.assertFalse(self.series.artifact("slug", "contributors.yml").exists())
                self.assertEqual(oid(self.root, "HEAD"), commit)
        resumed = finish(commit)
        self.assertEqual(resumed.returncode, 0, resumed.stderr)
        contributor_path = self.series.artifact("slug", "contributors.yml")
        contributors = json.loads(contributor_path.read_text())
        self.assertEqual(contributors["workers"], ["codex-b"])
        self.assertEqual(list(contributors["landings"]), [self.integrator])
        self.assertEqual(contributors["landings"][self.integrator]["commit"], commit)
        self.assertEqual(contributors["landings"][self.integrator]["tree"], record["tree"])
        self.assertFalse(self.series.claim.exists())
        replay = finish(commit)
        self.assertEqual(replay.returncode, 0, replay.stderr)
        self.assertEqual(json.loads(contributor_path.read_text()), contributors)
        self.assertEqual(oid(self.root, "HEAD"), commit)
        self.assertEqual(oid(self.root, "HEAD^"), record["base_head"])

    def test_scratch_reject_retry_and_delta_attribution(self):
        tree = self.prepare("scratch")
        (tree / "change").write_bytes(b"first")
        self.series.checkpoint(1)
        self.series.materialize("slug", "coding-author", self.author, "DONE")
        self.series.attach_integrator("slug", self.integrator, "claude-sonnet")
        self.series.landing("slug", self.integrator, "apply")
        (self.root / "change").write_bytes(b"unexpected")
        with self.assertRaisesRegex(Refused, "RESTORE_REFUSED"):
            self.series.landing("slug", self.integrator, "restore")
        (self.root / "change").write_bytes(b"first")
        self.series.landing("slug", self.integrator, "restore")
        self.series.finish_integration("slug", "coding", self.integrator, "claude-sonnet", "ERROR", "",
                                       "AUTHOR_REJECTED")
        revision = "delivery-" + "d" * 32
        self.series.prepare("forge", "12", "slug", "coding-author", "codex-b", revision)
        tree = self.series.work / revision / "tree"
        self.assertEqual((tree / "change").read_bytes(), b"first")
        self.assertEqual(self.series.state("slug", "coding-author")["next_group"], 2)
        (tree / "change").write_bytes(b"second")
        self.series.checkpoint(2)
        self.series.materialize("slug", "coding-author", revision, "DONE")
        repair = "delivery-" + "e" * 32
        self.series.attach_integrator("slug", repair, "claude-sonnet")
        self.series.landing("slug", repair, "apply")
        (self.root / "change").write_bytes(b"integration delta")
        record = json.loads(self.series.artifact("slug", "author-series.yml").read_text())
        git(self.root, "add", "--", "change")
        git(self.root, "commit", "-qm", "integrate\n\nForge-Authored-By: codex-b\n"
            f"Forge-Author-Delivery: {revision}\nForge-Author-Tree: {record['tree']}\n"
            "Forge-Author-Groups: 1..2\nForge-Integration-Delta: second validation failure")
        self.series.finish_integration("slug", "coding", repair, "claude-sonnet", "DONE", oid(self.root, "HEAD"), "")
        contributors = json.loads(self.series.artifact("slug", "contributors.yml").read_text())
        self.assertEqual(contributors["workers"], ["claude-sonnet", "codex-b"])
        self.assertNotEqual(contributors["landings"][repair]["tree"], record["tree"])
        self.assertFalse(self.series.claim.exists())

    def test_dirty_content_change_is_detected(self):
        (self.root / "change").write_bytes(b"before")
        tree = self.prepare("scratch")
        (tree / "mode").write_bytes(b"author")
        self.series.checkpoint(1)
        (self.root / "change").write_bytes(b"after")
        with self.assertRaisesRegex(Refused, "AUTHOR_TREE_TOUCHED"):
            self.series.materialize("slug", "coding-author", self.author, "DONE")

    def test_uncheckpointed_changes_are_detected(self):
        tree = self.prepare("scratch")
        (tree / "mode").write_bytes(b"author")
        self.series.checkpoint(1)
        (tree / "mode").write_bytes(b"later")
        with self.assertRaisesRegex(Refused, "AUTHOR_UNCHECKPOINTED_CHANGES"):
            self.series.materialize("slug", "coding-author", self.author, "DONE")


    def test_author_gate_accepts_the_real_runtime_config_path(self):
        # C8 (cc-thread-from-session-transcript): _author_gate passed ".../bin/../config/..." and
        # secure_bytes refused the unnormalized parent (AUTHOR_PATH_SYMLINK) on every author stage.
        bridge = (TOOLKIT / os.environ.get("FORGE_AUTHOR_GATE_BRIDGE", "bin/forge-bridge")).read_text()
        definitions = []
        for name in ("_author", "_author_gate"):
            function = re.search(rf"(?ms)^{name}\(\) [{{(]\n.*?^[}})]$", bridge)
            self.assertIsNotNone(function, name)
            definitions.append(function.group())
        harness = "\n".join(definitions) + r"""
_forge_sibling_bin() { printf '%s\n' "$toolkit_bin"; }
toolkit_bin="$1"
root="$2"
broker_fixture() { cat >/dev/null; printf '[]\n'; }
FORGE_BROKER_BIN=broker_fixture
ID_target_session=forge
ID_target_incarnation=12
_author_gate "$root" slug fix-code-author workspace
"""
        result = subprocess.run(
            ["bash", "-c", harness, "gate", str(TOOLKIT / "bin/forge"), str(self.root)],
            capture_output=True, text=True, timeout=15,
        )
        self.assertNotIn("AUTHOR_PATH_SYMLINK", result.stderr)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()