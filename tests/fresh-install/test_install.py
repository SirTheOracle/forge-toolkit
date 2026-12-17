"""Exercise bootstrap gates and install ownership in isolated HOME trees."""
import argparse
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
import forge_doctor as doctor


class FreshInstall(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="forge fresh test ")
        self.addCleanup(scratch.cleanup)
        self.tmp = Path(scratch.name).resolve()
        self.home = self.tmp / "new home"
        self.home.mkdir()
        self.config = self.home / ".config/forge"
        self.record = self.config / "install.json"
        self.venv = self.home / ".local/share/forge/venv"
        self.toolchain = self.tmp / "homebrew"
        self.bin = self.toolchain / "bin"
        self.bin.mkdir(parents=True)
        for name in ("git", "bash", "cat", "basename", "dirname", "readlink",
                     "mkdir", "cmp", "diff", "sed", "touch", "mktemp", "unlink",
                     "python3", "cp", "chmod", "mv", "grep", "pwd", "xcode-select"):
            resolved = shutil.which(name)
            if resolved:
                (self.bin / name).symlink_to(resolved)
        self.arch = "arm64"
        self.pref = str(self.toolchain)
        for name in ("tmux", "gh", "claude", "node", "npm", "swiftc", "terminal-notifier", "codex"):
            executable = self.bin / name
            executable.write_text('#!/bin/sh\nexit 0\n')
            executable.chmod(0o700)
        self.env = dict(os.environ, HOME=str(self.home), ZDOTDIR=str(self.home),
                        PATH=f"{self.home}/bin:{self.venv}/bin:{self.bin}:/usr/bin:/bin:/usr/sbin:/sbin",
                        LANG="en_US.UTF-8")
        for key in ("FORGE_CONFIG_DIR", "FORGE_RESET_CAPABILITY_FILE", "CODEX_HOME", "CLAUDE_CONFIG_DIR"):
            self.env.pop(key, None)

    def doctor_fixture(self, *, installed=False, codex=False, has_yaml=True):
        args = argparse.Namespace(mode="claude+codex" if codex else "claude-only",
                                  installed=installed, skip_command_center=True)

        def run(*argv, env=None):
            if argv[:2] == ("uname", "-s"):
                return 0, "Darwin"
            if argv[:2] == ("uname", "-m"):
                return 0, self.arch
            if argv[:2] == ("brew", "--prefix"):
                return 0, self.pref
            if argv[0] == "/bin/zsh":
                return 0, self.env["PATH"]
            if argv == ("tmux", "show-environment", "-g", "PATH"):
                return 0, "PATH=" + self.env["PATH"]
            if argv == ("node", "--version"):
                return 0, "v22.12.0"
            if "codex-doctor" in argv:
                return 0, "launch_ready=true"
            if str(self.venv / "bin/python3") == argv[0] and not has_yaml:
                return 1, ""
            return 0, ""

        toolcfg = self.tmp / "config"
        toolcfg.mkdir(exist_ok=True)
        (toolcfg / "codex-forge-runtime.json").write_text(
            json.dumps({"codex": {"binary": str(self.bin / "codex")}})
        )
        buf = io.StringIO()
        with patch.dict(os.environ, self.env, clear=True), patch.object(doctor, "run", run), redirect_stdout(buf):
            rc = doctor.run_checks(args, prefix=self.toolchain, tree=self.tmp)
        return rc, buf.getvalue()

    def test_bootstrap_before_venv_and_per_consumer_installed_checks(self):
        self.assertFalse(self.venv.exists())
        rc, text = self.doctor_fixture()
        self.assertEqual(rc, 0, text)
        self.assertIn("CHECK login-forge-python ok", text)
        self.assertIn("CHECK tmux-forge-python ok", text)
        self.assertFalse(self.venv.exists())
        self.assertFalse((self.home / "bin").exists())
        self.assertNotIn("CHECK codex", text)
        self.assertEqual(self.doctor_fixture(codex=True)[0], 0)
        (self.bin / "claude").unlink()
        rc, text = self.doctor_fixture()
        self.assertEqual(rc, 1)
        self.assertIn("CHECK claude missing", text)
        self.assertFalse((self.home / "bin").exists())
        self.arch = "x86_64"
        self.pref = "/usr/local"
        self.assertIn("DOCTOR_UNSUPPORTED platform=x86_64", self.doctor_fixture()[1])
        self.assertIn("DOCTOR_UNSUPPORTED prefix=/usr/local", self.doctor_fixture()[1])

    def copy_checkout(self):
        checkout = self.tmp / "checkout with spaces"
        checkout.mkdir()
        listed = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "-z", "--cached",
                                          "--others", "--exclude-standard"])
        for source in (ROOT / os.fsdecode(p) for p in listed.split(b"\0") if p):
            if not source.is_file():
                continue
            dest = checkout / source.relative_to(ROOT)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, dest)
        subprocess.run(["git", "-C", str(checkout), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(checkout), "add", "."], check=True)
        return checkout

    def install(self, checkout, *args):
        return subprocess.run(["/bin/bash", str(checkout / "install.sh"), *args], cwd=checkout,
                              env=self.env, capture_output=True)

    def provision_offline_fixture(self):
        # The product installer downloads PyYAML. Reuse the suite's local PyYAML
        # package to exercise installed behavior independently of network access.
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(self.venv)], check=True)
        python = self.venv / "bin/python3"
        purelib = subprocess.check_output([str(python), "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
                                          text=True).strip()
        shutil.copytree(Path(yaml.__file__).parent, Path(purelib) / "yaml")
        (self.venv / ".forge-managed").touch()

    def test_watcher_first_install_creates_launch_agents(self):
        self.provision_offline_fixture()
        self.config.mkdir(parents=True)
        launchctl = self.bin / "launchctl"
        launchctl.write_text("#!/bin/sh\nexit 0\n")
        launchctl.chmod(0o700)
        plist = self.home / "Library/LaunchAgents/com.forge.watch.plist"
        sink = self.tmp / "notifications"
        env = {**self.env, "FORGE_WATCH_SINK_CAPTURE": str(sink)}
        env.pop("FORGE_WATCH_NOTIFIER_BIN", None)
        self.assertFalse(plist.parent.exists())
        command = [str(ROOT / "bin/forge-watch")]
        result = subprocess.run([*command, "install"], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(plist.is_file())
        result = subprocess.run([*command, "selftest"], env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(str(self.venv / "bin/python3"), result.stdout)
        self.assertIn("import yaml ok", result.stdout)
        self.assertIn("forge-watch selftest", sink.read_text())

    def test_install_records_drift_link_audit_and_uninstall(self):
        checkout = self.copy_checkout()
        self.provision_offline_fixture()
        installed_config = self.config
        installed_config.mkdir(parents=True)
        for name in ("claude-statusline.sh", "claude-pane-settings.json"):
            (installed_config / name).touch()
        self.assertEqual(self.doctor_fixture(installed=True)[0], 0)
        rc, text = self.doctor_fixture(installed=True, has_yaml=False)
        self.assertEqual(rc, 1)
        self.assertIn("CHECK login-forge-python missing", text)
        for name in ("claude-statusline.sh", "claude-pane-settings.json"):
            (installed_config / name).unlink()
        (checkout / "bin/x.bak").write_text("ignored fixture")
        plugin_dir = self.tmp / "SwiftBar 'Plugin' folder"
        plugin_dir.mkdir()
        stub = self.bin / "defaults"
        stub.write_text("""#!/bin/sh
printf '%s\\n' "$SWIFTBAR_FIXTURE_DIR"
""")
        stub.chmod(0o700)
        self.env["SWIFTBAR_FIXTURE_DIR"] = str(plugin_dir)
        plugin = plugin_dir / "forge-board.5s.sh"
        source = checkout / "swiftbar/forge-board.5s.sh"
        names = self.tmp / "private-names"
        names.write_text("Example" + "InternalName\n")
        self.env["FORGE_PRIVATE_NAMES_FILE"] = str(names)
        flags = ("--skip-checks", "--skip-command-center")
        for expected, mode in (("claude-only", "--claude-only"), ("claude+codex", "--with-codex")):
            if mode == "--with-codex":
                (self.home / ".codex").mkdir()
            result = self.install(checkout, mode, *flags)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            receipt = json.loads(self.record.read_text())
            self.assertEqual(receipt, dict(schema="forge-install/1", checkout=str(checkout),
                                           mode=expected, scope="partial"))
            self.assertEqual(stat.S_IMODE(self.record.stat().st_mode), 0o600)
            drift = self.install(checkout, "--check-drift")
            self.assertEqual(drift.returncode, 0, drift.stdout + drift.stderr)
            self.assertEqual((self.home / ".codex").exists(), mode == "--with-codex")
            if mode == "--claude-only":
                command = next(line for line in result.stdout.decode().splitlines() if line.startswith("ln -sfn"))
                self.assertEqual(shlex.split(command), ["ln", "-sfn", str(source), str(plugin)])
                plugin.symlink_to(source)
            else:
                self.assertIn(b"swiftbar link ok", result.stdout)

        def scrub(inventory, home):
            proc = subprocess.run([sys.executable, str(checkout / "lib/forge_scrub.py"), "--installed",
                                   "--home", str(home)], env=self.env, input=inventory, capture_output=True)
            return proc

        inventory = self.install(checkout, "--print-installed-inventory")
        self.assertEqual(inventory.returncode, 0, inventory.stderr)
        clean = scrub(inventory.stdout, self.home)
        self.assertEqual(clean.returncode, 0, clean.stdout + clean.stderr)
        planted = self.config / "planted"
        planted.write_text("/Users" + "/unrelated-user/project\n")
        inventory = self.install(checkout, "--print-installed-inventory")
        hit = scrub(inventory.stdout, self.home)
        self.assertEqual(hit.returncode, 1, hit.stdout + hit.stderr)
        self.assertIn(b"planted:1:user-home", hit.stdout)

        classifier = subprocess.run([str(self.home / "bin/forge-stall-install-regex"), "--project-root", str(checkout)],
                                    env=self.env, capture_output=True)
        self.assertEqual(classifier.returncode, 0, classifier.stdout + classifier.stderr)
        self.assertIn(os.fsencode(checkout / "config/idle-prompts.yml"), classifier.stdout)
        original_record = self.record.read_bytes()
        broken = checkout / "prompts/qa.txt"
        saved = broken.read_bytes()
        broken.unlink()
        failure = self.install(checkout, "--claude-only", *flags)
        self.assertNotEqual(failure.returncode, 0)
        self.assertEqual(self.record.read_bytes(), original_record)
        broken.write_bytes(saved)
        drop = self.install(checkout, "--uninstall")
        self.assertEqual(drop.returncode, 0, drop.stdout + drop.stderr)
        for owned in (self.record, self.config / "claude-statusline.sh",
                      self.config / "claude-pane-settings.json", self.venv):
            self.assertFalse(owned.exists(), owned)
        broken.unlink()
        self.assertNotEqual(self.install(checkout, "--claude-only", *flags).returncode, 0)
        self.assertFalse(self.record.exists())


if __name__ == "__main__":
    unittest.main()
