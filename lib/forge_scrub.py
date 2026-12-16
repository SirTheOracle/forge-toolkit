"""Scan the publication tree or the exact installed path inventory."""
import argparse
import fnmatch
import os
from pathlib import Path
import re
import subprocess
import sys

TREE = Path(__file__).resolve().parent.parent
PLACEHOLDERS = {"x", "me", "you", "user", "<you>"}
HOME_PATH = re.compile(r"/Users" r"/([^/\s]+)/", re.I)
STRUCTURE = (
    ("claude-home-slug", re.compile(r"-Users-[a-z]", re.I)),
    ("owner-checkout", re.compile("sirtheoracle/" + "automation", re.I)),
)
PARTIAL = "private-name check SKIPPED (no local names file)"
EXCLUDED = (".git", "web/.venv", "web/frontend/node_modules")


def private_names_path(explicit=None):
    return Path(explicit or os.environ.get("FORGE_PRIVATE_NAMES_FILE")
                or Path.home() / ".config/forge/private-names.txt").resolve()


def load_names(path):
    try:
        words = (line.strip() for line in Path(path).read_text().splitlines())
        names = [word.casefold() for word in words if word and not word.startswith("#")]
        if not names or any(any(ch.isspace() for ch in word) for word in names):
            return None
        return tuple(names)
    except (OSError, UnicodeError):
        return None


def scan_text(text, names=(), home=None):
    """Yield line number and rule id, never the matched text."""
    own = str(home).casefold().rstrip("/") + "/" if home is not None else None
    private_pattern = (re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, names))
                                  + r")(?!\w)", re.I) if names else None)
    for number, line in enumerate(text.splitlines(), 1):
        if any(match.group(1).casefold() not in PLACEHOLDERS and
               (own is None or not line[match.start():].casefold().startswith(own))
               for match in HOME_PATH.finditer(line)):
            yield number, "user-home"
        for rule, pattern in STRUCTURE:
            if pattern.search(line):
                yield number, rule
        if private_pattern and private_pattern.search(line):
            yield number, "private-name"


def checkout_paths(root, *, tracked_only=False):
    flags = ["--cached"] if tracked_only else ["--cached", "--others", "--exclude-standard"]
    result = subprocess.check_output(["git", "-C", str(root), "ls-files", "-z", *flags])
    return (root / os.fsdecode(path) for path in result.split(b"\0") if path)


def allowlist(path):
    for line in path.read_text().splitlines():
        if line and not line.startswith("#"):
            glob, regex = line.split(":", 1)
            yield glob, re.compile(regex, re.I)


def scrub(root, paths, names_file, names, home=None):
    rules = tuple(allowlist(root / "config/publication-allow.txt"))
    excluded = tuple((root / p).resolve() for p in EXCLUDED)
    found = False
    for path in sorted(set(paths)):
        try:
            resolved = path.resolve()
            if resolved == names_file or any(
                resolved == skip or skip in resolved.parents for skip in excluded
            ):
                continue
            display = str(resolved.relative_to(root)) if root in resolved.parents else str(path)
            if not resolved.is_file():
                print(f"{display}:0:inventory-unreadable")
                found = True
                continue
            content = resolved.read_text(errors="replace")
            for glob, pattern in rules:
                if fnmatch.fnmatchcase(display, glob):
                    content = pattern.sub(lambda m: " " * len(m.group()), content)
            for line, rule in scan_text(content, names or (), home):
                print(f"{display}:{line}:{rule}")
                found = True
        except (OSError, RuntimeError):
            print(f"{path}:0:inventory-unreadable")
            found = True
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--publication", action="store_true")
    mode.add_argument("--installed", action="store_true")
    parser.add_argument("--root", type=Path, default=TREE)
    parser.add_argument("--home", type=Path)
    parser.add_argument("--names-file")
    args = parser.parse_args()
    if args.installed != (args.home is not None):
        parser.error("--home is required with --installed and only used there")
    root = args.root.resolve()
    names_file = private_names_path(args.names_file)
    names = load_names(names_file)
    if names is None:
        print(PARTIAL, file=sys.stderr)
    if args.installed:
        print("Excluded dependency trees: " + ", ".join(EXCLUDED), file=sys.stderr)
        supplied = sys.stdin.buffer.read()
        if not supplied or not supplied.endswith(b"\0"):
            parser.error("expecting a NUL-delimited install inventory on stdin")
        paths = [Path(os.fsdecode(p)) for p in supplied.split(b"\0") if p]
        if any(not p.is_absolute() for p in paths):
            parser.error("install inventory paths must be absolute")
    else:
        paths = checkout_paths(root)
    if scrub(root, paths, names_file, names, args.home.resolve() if args.home else None):
        return 1
    return 2 if args.installed and names is None else 0


if __name__ == "__main__":
    sys.exit(main())
