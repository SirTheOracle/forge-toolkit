"""Use synthetic identities to exercise both release scanners and issue guards."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
USERS = "/Users"
SLUG_PREFIX = "-Users-"


class Publication(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="forge publication ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        self.git("init", "-q")
        config = self.root / "config"
        config.mkdir()
        (config / "publication-allow.txt").write_text("# fixture\n")
        self.names = self.home / "names"
        self.names.write_text("SyntheticProject\n")
        self.payload = self.root / "staged.txt"
        self.payload.touch()
        self.git("add", self.payload.name)
        self.env = dict(os.environ, HOME=str(self.home), FORGE_PRIVATE_NAMES_FILE=str(self.names))

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

    def scan(self, installed=False, paths=None):
        flags = ["--root", str(self.root)]
        body = b""
        if installed:
            flags += ["--installed", "--home", USERS + "/smoke-user"]
            body = b"".join(os.fsencode(path) + b"\0" for path in (paths or [self.payload]))
        return subprocess.run([sys.executable, str(ROOT / "lib/forge_scrub.py"), *flags],
                              env=self.env, input=body, capture_output=True)

    def test_publication_and_installed_inventories(self):
        self.payload.write_text(USERS + "/smoke-user/forge\n")
        self.assertIn(b"user-home", self.scan().stdout)
        self.assertEqual(self.scan(installed=True, paths=[self.payload, self.names]).returncode, 0)
        self.payload.write_text(USERS + "/another-account/forge\nsyntheticproject\n")
        link = self.home / "shortcut"
        link.symlink_to(self.payload)
        for result in (self.scan(), self.scan(installed=True, paths=[link])):
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"staged.txt:1:user-home", result.stdout)
            self.assertIn(b"staged.txt:2:private-name", result.stdout)
            self.assertNotIn(b"syntheticproject", result.stdout.lower())
        # The shell installs via a symlink; reading that installed path must inspect target content.
        pristine = self.root / "untracked-file"
        pristine.write_text("syntheticproject")
        self.payload.unlink()
        self.payload.write_text("/Users/x/demo\n/Users/me/proj\n")
        self.assertIn(b"untracked-file:1:private-name", self.scan().stdout)
        self.assertEqual(self.scan(installed=True).returncode, 0)
        self.names.unlink()
        self.assertEqual(self.scan().returncode, 0)
        partial = self.scan(installed=True)
        self.assertEqual(partial.returncode, 2)
        self.assertIn(b"SKIPPED", partial.stderr)

    def test_issue_sync_explicit_inferred_and_fail_closed(self):
        stub = self.root / "gh"
        stub.write_text("""#!/bin/bash
case "$1 $2" in
  'repo view') echo '{"nameWithOwner":"tester/fixture"}' ;;
  'issue list') echo '[]' ;;
  'issue create') echo 'called' >> "$ISSUE_FIXTURE_LOG"; echo https://example.invalid/issues/1 ;;
  *) exit 99 ;;
esac
""")
        stub.chmod(0o700)
        call_log = self.root / "calls"
        self.env.update(PATH=str(self.root) + os.pathsep + self.env["PATH"], ISSUE_FIXTURE_LOG=str(call_log))
        (self.root / "MEMORY.md").write_text("- [Fixture](fixture.md)\n")
        memory = self.root / "fixture.md"
        memory.write_text("---\ntype: project\n---\n")
        draft = self.root / "drafts.json"
        row = dict(source="fixture", title="Neutral issue", kind="bug", component="install",
                   severity="low", what="a simple fixture", evidence="local note")

        def issue(*flags, **change):
            draft.write_text(json.dumps([row | change]))
            return subprocess.run([sys.executable, str(ROOT / "bin/forge-issue-sync"), "file", str(draft),
                                   "--memory-dir", str(self.root), *flags], cwd=self.root,
                                  env=self.env, capture_output=True, text=True)

        self.assertIn("repo=tester/fixture source=inferred", issue().stdout)
        self.assertIn("repo=custom/fixture source=explicit", issue("--repo", "custom/fixture").stdout)
        for banned in ("SYNTHETICPROJECT token", "/Users/x/placeholder", "token sk-fixture",
                       "project slug " + SLUG_PREFIX + "fictional"):
            result = issue("-w", what=banned)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("LEAK:", result.stderr)
            self.assertNotIn("syntheticproject", result.stderr.lower())
        self.names.unlink()
        result = issue("-w")
        self.assertIn("REFUSED private-name check unavailable", result.stderr)
        self.assertFalse(call_log.exists())
        self.assertEqual(memory.read_text(), "---\ntype: project\n---\n")
        self.assertIn("SKIPPED", issue().stderr)
        self.names.write_text("SyntheticProject\n")
        result = issue("-w")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(call_log.read_text(), "called\n")
        self.assertIn("**Tracked as**", memory.read_text())


if __name__ == "__main__":
    unittest.main()
