"""Read-only checks for the bootstrap toolchain and its installed runtime."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

TREE = Path(__file__).resolve().parent.parent
MODES = ("claude-only", "claude+codex")
PREFIX = Path("/opt/homebrew")
PATH_FIX = 'export PATH="$HOME/bin:$HOME/.local/share/forge/venv/bin:/opt/homebrew/bin:$PATH"'


def run(*argv, env=None):
    try:
        result = subprocess.run(argv, capture_output=True, text=True, env=env, timeout=20)
        return result.returncode, result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def read_record(config):
    try:
        data = json.loads((config / "install.json").read_text())
        if (data["schema"] != "forge-install/1" or data["mode"] not in MODES or
                not isinstance(data.get("checkout"), str) or not data["checkout"]):
            return {}
        return data
    except (OSError, KeyError, TypeError, ValueError):
        return {}


def normalize_mode(explicit, config, codex):
    return explicit or read_record(config).get("mode") or (
        "claude+codex" if os.access(codex, os.X_OK) else "claude-only"
    )


def python_ok(binary, *, installed=False):
    expression = "import sys; assert sys.version_info >= (3, 11)"
    if installed:
        expression += "; import yaml"
    return run(str(binary), "-I", "-c", expression)[0] == 0


def run_checks(args, *, prefix=PREFIX, tree=TREE):
    home = Path.home()
    config = Path(os.environ.get("FORGE_CONFIG_DIR", home / ".config/forge"))
    venv = home / ".local/share/forge/venv/bin"
    tools = prefix / "bin"
    codex = Path(json.loads((tree / "config/codex-forge-runtime.json").read_text())["codex"]["binary"])
    mode = normalize_mode(args.mode, config, codex)
    missing = set()
    partial = set()

    def check(name, passed, fix, detail="", *, grade="required"):
        if passed:
            state = "ok"
        elif grade == "required":
            state = "missing"
            missing.add(name)
        else:
            state = "warn"
            if grade == "full":
                partial.add(name)
        print(f"CHECK {name} {state} detail={shlex.quote(str(detail))} fix={shlex.quote(fix)}")

    platform = run("uname", "-s")[1]
    arch = run("uname", "-m")[1]
    brew = run("brew", "--prefix")[1]
    if platform != "Darwin" or arch != "arm64":
        print(f"DOCTOR_UNSUPPORTED platform={arch}")
        print("CHECK apple-silicon unsupported detail=" + shlex.quote(platform) + " fix='use Apple Silicon macOS'")
        missing.add("apple-silicon")
    else:
        check("apple-silicon", True, "use Apple Silicon macOS", arch)
    if brew and brew != str(prefix):
        print(f"DOCTOR_UNSUPPORTED prefix={brew}")
        print("CHECK homebrew unsupported detail=" + shlex.quote(brew) + " fix='install Homebrew at /opt/homebrew'")
        missing.add("homebrew")
    else:
        check("homebrew", brew == str(prefix), "install Homebrew at /opt/homebrew", brew)

    _, login_path = run("/bin/zsh", "-lc", 'printf "%s" "$PATH"')
    tmux_status, tmux_path = run("tmux", "show-environment", "-g", "PATH")
    paths = [("login", login_path)]
    if tmux_status == 0:
        paths.append(("tmux", tmux_path.removeprefix("PATH=") if tmux_path.startswith("PATH=") else ""))
    for tool in ("git", "tmux", "gh", "claude"):
        binary = shutil.which(tool, path=login_path)
        current = shutil.which(tool)
        exact = str(tools / tool)
        present = bool(binary and current)
        if tool in ("tmux", "gh"):
            present = present and binary == exact and current == exact
        fix = "install Claude Code and put it on PATH" if tool == "claude" else f"brew install {tool}"
        check(tool, present, fix, binary or "")

    gh = tools / "gh"
    check("gh-login", os.access(gh, os.X_OK) and run(str(gh), "auth", "status")[0] == 0, "gh auth login")
    billing_env = dict(os.environ, PATH=f"{tools}:{os.environ.get('PATH', '')}")
    billing_env.pop("FORGE_ALLOW_API_BILLING", None)
    check("claude-billing", run("/bin/bash", str(tree / "bin/forge"), "doctor-billing-preflight",
                                env=billing_env)[0] == 0,
          "remove Claude API and cloud billing overrides")
    check("claude-login", False, "sign in to Claude with your subscription and run reset-prove",
          "unverified-until-first-pane", grade="advisory")
    check("homebrew-python", python_ok(tools / "python3"), "brew install python")

    for consumer, path in paths:
        members = path.split(os.pathsep)
        check(f"{consumer}-home-bin", str(home / "bin") in members, PATH_FIX)
        # A clean HOME cannot resolve a Forge interpreter before it exists. Check
        # where an executable would resolve after creation without mutating the HOME.
        if args.installed:
            selected = shutil.which("python3", path=path)
            ready = selected == str(venv / "python3") and python_ok(selected, installed=True)
        else:
            selected = shutil.which("python3", path=path)
            ahead = members[:members.index(str(venv))] if str(venv) in members else members
            ready = str(venv) in members and not any(
                shutil.which("python3", path=directory or ".") for directory in ahead
            )
        check(f"{consumer}-forge-python", ready, PATH_FIX, selected or "")

    node_version = run("node", "--version")[1]
    match = re.match(r"v?(\d+)\.(\d+)", node_version)
    node = (int(match[1]), int(match[2])) if match else (0, 0)
    app_grade = "full" if args.skip_command_center else "required"
    check("node", node[0] == 20 and node[1] >= 19 or node >= (22, 12),
          "brew install node", node_version, grade=app_grade)
    check("npm", shutil.which("npm"), "brew install node", grade=app_grade)
    check("swiftc", shutil.which("swiftc"), "xcode-select --install", grade=app_grade)
    if args.skip_command_center:
        partial.add("command-center")

    if mode == "claude+codex":
        check("codex", os.access(codex, os.X_OK) and codex.is_file(), "brew install --cask codex", codex)
        check("codex-login", run(str(codex), "login", "status")[0] == 0, "codex login")
        if args.installed:
            rc, output = run("/bin/bash", str(tree / "bin/forge"), "codex-doctor", str(tree))
            check("codex-launch", rc == 0 and "launch_ready=true" in output.splitlines(),
                  "run forge codex-doctor and resolve its reported failures")

    if args.installed:
        app = home / "Applications/Forge Gate.app/Contents"
        check("command-center", os.access(app / "MacOS/Forge Gate", os.X_OK)
              and (app / "Info.plist").is_file(), "re-run install.sh", grade="full")
        for name in ("claude-statusline.sh", "claude-pane-settings.json"):
            check(name, (config / name).is_file(), "re-run install.sh")
        cap = Path(os.environ.get("FORGE_RESET_CAPABILITY_FILE", home / ".config/forge/reset-capability.yml"))
        for family, worker in (("claude", "claude-opus"), ("codex", "codex-a")):
            if family == "codex" and mode == "claude-only":
                continue
            program = ("import sys,yaml; d=yaml.safe_load(open(sys.argv[1])); "
                       "assert d['families'][sys.argv[2]].get('proven') is True")
            result = run(str(venv / "python3"), "-I", "-c", program, str(cap), family)[0]
            if result:
                print(f'CHECK reset-capability.{family} unproven fix="forge-bridge reset-prove --worker {worker} --record"')
            else:
                check(f"reset-capability.{family}", True, "")
    record = read_record(config)
    if record and not Path(record["checkout"]).is_dir():
        print('CHECK install-record stale fix="re-run install.sh"')
    swiftbar = any((base / "Applications/SwiftBar.app").is_dir() for base in (Path("/"), home))
    check("swiftbar", swiftbar, "brew install --cask swiftbar", grade="full")
    check("terminal-notifier", shutil.which("terminal-notifier"), "brew install terminal-notifier", grade="full")
    scope = "partial" if partial or missing else "full"
    print(f"DOCTOR mode={mode} scope={scope} required_missing={len(missing)}"
          + (" missing=" + ",".join(sorted(partial or missing)) if partial or missing else ""))
    return int(bool(missing))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--mode", choices=MODES)
    modes.add_argument("--claude-only", dest="mode", action="store_const", const="claude-only")
    modes.add_argument("--with-codex", dest="mode", action="store_const", const="claude+codex")
    parser.add_argument("--installed", action="store_true")
    parser.add_argument("--skip-command-center", action="store_true")
    return run_checks(parser.parse_args())


if __name__ == "__main__":
    sys.exit(main())
