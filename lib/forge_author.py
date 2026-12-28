"""Worktree claim, author checkpoints, and exact integration evidence."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time

import yaml


AUTHOR = {"coding-author": "coding", "qa-fix-author": "qa-fix", "fix-code-author": "fix-code"}
INTEGRATOR = frozenset(AUTHOR.values())
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")
DELIVERY = re.compile(r"delivery-[0-9a-f]{32}\Z")
OID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
MISSING = object()


class Refused(ValueError):
    pass


def require(allowed, reason):
    if not allowed:
        raise Refused(reason)


def token(value, pattern=TOKEN):
    require(isinstance(value, str) and pattern.fullmatch(value), "AUTHOR_ID_INVALID")
    return value


def git(root, *args, data=None, index=None):
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_LITERAL_PATHSPECS="1")
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        env.pop(key, None)
    if index is not None:
        env["GIT_INDEX_FILE"] = os.fspath(index)
    return subprocess.run(
        ["git", "-C", os.fspath(root), "-c", "core.hooksPath=/dev/null", *args],
        env=env, input=data, capture_output=True, check=True,
    ).stdout


def oid(root, rev):
    return token(git(root, "rev-parse", "--verify", rev).decode().strip(), OID)


def child(base, name):
    path = PurePosixPath(name)
    require(path.parts and not path.is_absolute() and path.as_posix() == name and
            all(part not in {".", ".."} and part.casefold() != ".git" for part in path.parts) and
            "\0" not in name, "AUTHOR_PATH_INVALID")
    result = base / path
    require(result.parent.resolve() == result.parent, "AUTHOR_PATH_SYMLINK")
    return result


def tracked(base, name):
    require(not name.startswith(":") and "\\" not in name and
            PurePosixPath(name).parts[0] != ".dev", "AUTHOR_PATH_INVALID")
    return child(base, name)


def secure_bytes(path):
    require(path.parent.resolve() == path.parent, "AUTHOR_PATH_SYMLINK")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "AUTHOR_ARTIFACT_INVALID")
        return source.read()


def load(path, default=MISSING):
    try:
        data = yaml.safe_load(secure_bytes(path))
    except FileNotFoundError:
        if default is MISSING:
            raise
        return default
    require(isinstance(data, dict), "AUTHOR_ARTIFACT_INVALID")
    return data


def write(path, data, immutable=False):
    require(path.parent.resolve() == path.parent, "AUTHOR_PATH_SYMLINK")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".author-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        if immutable:
            try:
                os.link(temporary, path)
            except FileExistsError:
                require(secure_bytes(path) == data, "AUTHOR_PATCH_CHANGED")
        else:
            os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def dump(path, data):
    write(path, (json.dumps(data, sort_keys=True, indent=2) + "\n").encode())


def _file(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode):
        mode, body = "120000", os.fsencode(os.readlink(path))
    else:
        require(stat.S_ISREG(info.st_mode), "AUTHOR_FILE_TYPE")
        mode, body = ("100755" if info.st_mode & stat.S_IXUSR else "100644"), secure_bytes(path)
    return {"mode": mode, "sha256": sha256(body).hexdigest()}, body


def paths(root, base):
    # Disable rename compression so both former and new names are represented.
    status = git(root, "status", "--porcelain=v2", "-z", "-uall", "--no-renames")
    diff = git(root, "diff", "--name-only", "--no-renames", "-z", base, "--")
    names = set(os.fsdecode(p) for p in diff.split(b"\0") if p)
    for row in status.split(b"\0"):
        if row.startswith(b"? "):
            names.add(os.fsdecode(row[2:]))
        elif row.startswith(b"1 "):
            names.add(os.fsdecode(row.split(b" ", 8)[8]))
        elif row:
            raise Refused("AUTHOR_STATUS_UNSUPPORTED")
    return {name for name in names if name != ".dev" and not name.startswith(".dev/")}


def directory_files(root, ignored=()):
    names = set()
    for directory, directories, files in os.walk(root, followlinks=False):
        folder = Path(directory)
        for name in directories + files:
            path = folder / name
            relative = path.relative_to(root).as_posix()
            if relative in ignored:
                if name in directories:
                    directories.remove(name)
            elif path.is_symlink() or name in files:
                names.add(relative)
                if name in directories:
                    directories.remove(name)
    return names


def snapshots(root, names):
    result = {}
    for name in sorted(names):
        item = _file(tracked(root, name))
        if item is None:
            result[name] = {"mode": None, "sha256": None}
        else:
            info, body = item
            result[name] = {**info, "blob": body}
    return result


def base_metadata(root, base, name):
    entry = git(root, "ls-tree", "-z", base, "--", name)
    if not entry:
        return {"mode": None, "sha256": None}
    meta, _ = entry.rstrip(b"\0").split(b"\t", 1)
    mode, kind, blob = meta.decode().split()
    require(kind == "blob" and mode in {"100644", "100755", "120000"}, "AUTHOR_FILE_TYPE")
    return {"mode": mode, "sha256": sha256(git(root, "cat-file", "blob", blob)).hexdigest()}


def worktree_manifest(root, base):
    result = {}
    for name, item in snapshots(root, paths(root, base)).items():
        state = {key: item[key] for key in ("mode", "sha256")}
        if state != base_metadata(root, base, name):
            result[name] = state
    return result


def changed_against_archive(tree, base, deps):
    before = snapshots(base, directory_files(base))
    after = snapshots(tree, directory_files(tree, ignored=deps) | set(before))
    return {name: state for name, state in after.items() if before.get(name) != state}


def extract(root, base, target):
    target.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(git(root, "archive", base))) as archive:
        for entry in archive:
            path = child(target, entry.name)
            require(entry.isdir() or entry.isfile() or entry.issym(), "AUTHOR_ARCHIVE_TYPE")
            if entry.isdir():
                path.mkdir(parents=True, exist_ok=True)
            elif entry.isfile():
                payload = archive.extractfile(entry)
                write(path, payload.read())
                path.chmod(0o755 if entry.mode & 0o100 else 0o644)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.symlink_to(entry.linkname)


class Series:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.dev = child(self.root, ".dev")
        self.work = child(self.dev, "forge-author")
        self.claims = child(self.dev, "forge-tmp/tree-claim")
        common = git(self.root, "rev-parse", "--path-format=absolute", "--git-common-dir")
        digest = sha256(os.fsencode(self.root) + b"\0" + os.fsencode(Path(os.fsdecode(common).strip()).resolve())).hexdigest()
        self.claim = child(self.claims, digest)
        self.stale = child(self.claims, digest + ".stale")

    def artifact(self, slug, name):
        return child(self.dev, f"proposals/{token(slug)}/{name}")

    def owner(self, default=MISSING):
        return load(child(self.claim, "owner.json"), default)

    def config(self):
        modern = self.root / ".claude/forge-project.yml"
        legacy = self.root / "forge-project.yml"
        return load(modern if modern.exists() else legacy, {}).get("routing") or {}

    def serial_plan(self, slug, stage):
        config = self.config()
        mode = config.get("author_mode", "scratch")
        require(mode in {"scratch", "archive", "in-place"}, "AUTHOR_MODE_INVALID")
        if stage != "coding-author":
            return mode, None, ""
        try:
            plan = secure_bytes(self.artifact(slug, "implementation.md")).decode()
        except FileNotFoundError:
            return mode, None, ""
        if not re.search(r"^\*\*Landing\*\*:[ \t]+per-group[ \t]*$", plan, re.M):
            return mode, None, ""
        groups = [int(n) for n in re.findall(r"^#### Commit ([1-9][0-9]*):", plan, re.M)]
        if mode == "in-place" and (config.get("author_serial_feasible") is False or
                                   not groups or groups != list(range(1, len(groups) + 1))):
            return mode, None, "author-fallback:in-place-serial-infeasible"
        return mode, len(groups) or None, ""

    def state(self, slug, stage):
        mode, per_group, reason = self.serial_plan(slug, stage)
        series = load(self.artifact(slug, "author-series.yml"), {})
        owner = self.owner(None)
        if owner and owner["slug"] == slug and owner["stage"] == stage:
            mode = owner["mode"]
            per_group = owner.get("group_count")
            status = series.get("status")
            next_group = series.get("next_group") if series.get("delivery") == owner["delivery"] else None
            if next_group is None and status != "landed":
                next_group = owner.get("first_group", 1)
            if status == "serial-next":
                next_group = series["next_group"]
            reason = ""
        else:
            status = series.get("status") if series.get("status") == "landed" else None
            next_group = None if status == "landed" else 1
        remaining = per_group - next_group + 1 if per_group and next_group else 0
        return {"mode": mode, "group_count": per_group, "serial": mode == "in-place" and bool(per_group),
                "status": status, "next_group": next_group, "remaining": remaining, "reason": reason}

    def list_pending_writers(self, runtime):
        for path in (self.dev / "proposals").glob("*/forge-log.yml"):
            try:
                log = load(path)
            except yaml.YAMLError:
                # Historical log writers left files:- lines without an intervening newline.
                corrected = re.sub(rb"(?m)^( +)files:([ \t]*)(?=- )", rb"\1files:\n\1  ", secure_bytes(path))
                log = yaml.safe_load(corrected)
            for row in (log or {}).get("entries") or ():
                if row.get("response") is not None:
                    continue
                stage = row.get("stage")
                capability = row.get("capability_class") or runtime.get(stage)
                if stage in AUTHOR or capability in {"commit", "live-qa"}:
                    yield {**row, "slug": path.parent.name}

    def gate(self, session, incarnation, slug, stage, capability, runtime, broker_writers):
        require(not self.stale.exists(), "TREE_CLAIM_STALE")
        owner = self.owner(None)
        if owner is not None:
            alive = subprocess.run(
                ["tmux", "display-message", "-p", "-t", "=" + owner["session"] + ":", "#{session_created}"],
                capture_output=True, text=True,
            )
            if alive.returncode or alive.stdout.strip() != owner["incarnation"]:
                quarantine = child(self.dev, f"forge-tmp/tree-claim-quarantine/{time.time_ns()}")
                quarantine.parent.mkdir(parents=True, exist_ok=True)
                write(self.stale, os.fsencode(quarantine))
                self.claim.rename(quarantine)
                raise Refused("TREE_CLAIM_STALE")
            same = (session, incarnation, slug) == (owner["session"], owner["incarnation"], owner["slug"])
            series = load(self.artifact(slug, "author-series.yml"), {})
            if same and series.get("status") == "rejected" and stage != owner["stage"]:
                raise Refused("AUTHOR_REJECTED")
            if stage in AUTHOR or capability in {"commit", "live-qa"}:
                require(same and stage in {owner["stage"], AUTHOR[owner["stage"]]}, "TREE_CLAIMED")
                if stage in INTEGRATOR:
                    require(series.get("status") in {"ready", "partial"} and not any(self.work.iterdir()),
                            "AUTHOR_SCRATCH_PRESENT")
                else:
                    require(series.get("status") in {"rejected", "partial", "handed-off", "serial-next"},
                            "TREE_CLAIMED")
                open_chain = any(row.get("slug", slug) == slug and row.get("session") == session and
                                 row.get("stage") in {owner["stage"], AUTHOR[owner["stage"]]}
                                 for row in self.list_pending_writers(runtime))
                require(not open_chain, "TREE_BUSY")
            return
        require(not self.claim.exists(), "TREE_CLAIM_STALE")
        if stage in AUTHOR:
            _, _, fallback = self.serial_plan(slug, stage)
            require(not fallback, fallback)
            require(not any(self.list_pending_writers(runtime)) and not broker_writers, "TREE_BUSY")

    def prepare(self, session, incarnation, slug, stage, worker, delivery):
        token(delivery, DELIVERY)
        require(stage in AUTHOR, "AUTHOR_STAGE_INVALID")
        previous_owner = self.owner(None)
        previous_series = load(self.artifact(slug, "author-series.yml"), {}) if previous_owner else {}
        config = self.config()
        mode, per_group, fallback = self.serial_plan(slug, stage)
        require(not fallback, fallback)
        require(not self.stale.exists(), "TREE_CLAIM_STALE")
        if previous_owner:
            require(previous_owner["mode"] == mode and previous_owner.get("group_count") == per_group,
                    "AUTHOR_MODE_CHANGED")
        base_head, base_tree = oid(self.root, "HEAD"), oid(self.root, "HEAD^{tree}")
        baseline = worktree_manifest(self.root, base_tree)
        serial = mode == "in-place" and bool(per_group)
        prefix = previous_series.get("groups") or []
        first_group = len(prefix) + 1
        if previous_owner:
            landed = previous_series["landed"]
            expected_head = landed[-1]["commit"] if landed else previous_series["base_head"]
            require(base_head == expected_head, "AUTHOR_BASE_MOVED")
            if previous_series.get("status") == "rejected" and serial:
                # Replace the rejected unit. Preserve every already-landed unit.
                first_group = previous_series["next_group"]
                prefix = [row for row in prefix if row["group"] < first_group]
            if not serial:
                base_tree = previous_series["base_tree"]
        if mode == "in-place" and (not previous_owner or previous_series["status"] == "serial-next"):
            require(not baseline, "AUTHOR_DIRTY_TREE")
        slot = child(self.work, delivery)
        self.claim.parent.mkdir(parents=True, exist_ok=True)
        if not previous_owner:
            self.claim.mkdir()
        owner = {
            "session": session, "incarnation": incarnation, "slug": slug, "stage": stage,
            "worker": worker, "delivery": delivery, "mode": mode, "acquired_at": datetime.now(timezone.utc).isoformat(),
            "base_head": base_head, "base_tree": base_tree, "baseline": baseline, "deps": [],
            "revision": (0 if previous_series.get("status") == "serial-next" else
                         previous_series.get("revision", 0) + int(previous_series.get("status") == "rejected")),
            "previous": previous_series, "prefix": prefix,
            "serial": serial, "group_count": per_group, "first_group": first_group,
        }
        dump(child(self.claim, "owner.json"), owner)
        slot.mkdir(parents=True, exist_ok=False)
        tree = child(slot, "tree")
        previous_tree = previous_series.get("tree", base_tree)
        if mode == "scratch":
            git(self.root, "worktree", "add", "--detach", os.fspath(tree), base_head)
            if previous_tree != base_tree:
                data = git(self.root, "diff", "--binary", "--no-ext-diff", "HEAD^{tree}", previous_tree, "--")
                if data:
                    git(tree, "apply", "--binary", "-", data=data)
        elif mode == "archive":
            extract(self.root, base_tree, child(slot, "base"))
            extract(self.root, previous_tree, tree)
        if mode != "in-place":
            for dep in config.get("author_deps") or ():
                origin, link = tracked(self.root, dep), tracked(tree, dep)
                require(origin.is_dir() and origin.resolve() == origin and not link.exists(), "AUTHOR_DEP_INVALID")
                link.parent.mkdir(parents=True, exist_ok=True)
                link.symlink_to(origin, target_is_directory=True)
                owner["deps"].append(dep)
        dump(child(self.claim, "owner.json"), owner)
        dump(child(slot, "owner.json"), owner)

    def validate_author(self, slug, stage, delivery):
        owner = self.owner()
        require((slug, stage, delivery) == (owner["slug"], owner["stage"], owner["delivery"]),
                "AUTHOR_DELIVERY_MISMATCH")
        if owner["mode"] != "in-place":
            require(oid(self.root, "HEAD") == owner["base_head"] and
                    worktree_manifest(self.root, owner["base_tree"]) == owner["baseline"], "AUTHOR_TREE_TOUCHED")
        return owner

    def groups(self, slot, first):
        entries = sorted((int(p.name[1:]), p) for p in slot.glob("g*")
                         if re.fullmatch(r"g[1-9][0-9]*", p.name))
        require([i for i, _ in entries] == list(range(first, first + len(entries))), "AUTHOR_GROUP_GAP")
        return [p for _, p in entries]

    def checkpoint(self, n):
        owner = self.owner()
        slot = child(self.work, token(owner["delivery"], DELIVERY))
        require(load(child(slot, "owner.json")) == owner, "AUTHOR_DELIVERY_MISMATCH")
        first = owner["first_group"]
        groups = self.groups(slot, first)
        require(n == first + len(groups), "AUTHOR_GROUP_ORDER")
        require(not owner["serial"] or n == first, "AUTHOR_SERIAL_GROUP_LIMIT")
        mode = owner["mode"]
        tree = self.root if mode == "in-place" else child(slot, "tree")
        if mode == "archive":
            current = changed_against_archive(tree, child(slot, "base"), owner["deps"])
        else:
            candidate = paths(tree, owner["base_tree"])
            current = snapshots(tree, {name for name in candidate if not any(
                name == dep or name.startswith(dep + "/") for dep in owner["deps"])})
        original, previous = {}, {}
        previous_records = {}
        if groups:
            group = load(child(groups[-1], "manifest.json"))
            previous = group["snapshot"]
            original = group["original"]
        if not groups and owner["previous"] and not owner["serial"]:
            # Revisions inherit the earlier group's tree; compare against the base for
            # materialization, and against the previous tree for attribution.
            previous_records = owner["previous"].get("snapshot") or {}
        for name in (set(previous) | set(previous_records)) - set(current):
            restored = _file(tracked(tree, name))
            current[name] = ({**restored[0], "blob": restored[1]} if restored else
                             {"mode": None, "sha256": None})
        data = {name: {key: item[key] for key in ("mode", "sha256")} for name, item in current.items()}
        for name in data.keys() - original.keys():
            if mode == "archive":
                base_file = _file(tracked(child(slot, "base"), name))
                original[name] = base_file[0] if base_file else {"mode": None, "sha256": None}
            else:
                original[name] = base_metadata(tree, owner["base_tree"], name)
        old = previous or previous_records or original
        group = child(slot, f"g{n}")
        temporary = Path(tempfile.mkdtemp(prefix=".checkpoint-", dir=slot))
        try:
            delta = []
            for name, item in sorted(data.items()):
                prior = old.get(name, original[name])
                if prior == item:
                    continue
                mode = item["mode"]
                kind = "deleted" if mode is None else "modified" if prior["mode"] else "added"
                delta.append({"path": name, "kind": kind, **item})
                if mode:
                    write(child(temporary, item["sha256"]), current[name]["blob"])
            dump(child(temporary, "manifest.json"),
                 {"group": n, "original": original, "snapshot": data, "changes": delta})
            temporary.rename(group)
        finally:
            if temporary.exists():
                shutil.rmtree(temporary)

    def materialize(self, slug, stage, delivery, status):
        output = self.artifact(slug, "author-series.yml")
        existing = load(output, {})
        if existing.get("delivery") == delivery:
            self.cleanup(existing)
            return
        owner = self.validate_author(slug, stage, delivery)
        slot = child(self.work, delivery)
        groups = self.groups(slot, owner["first_group"])
        require(groups, "AUTHOR_CHECKPOINT_MISSING")
        previous = owner["previous"]
        prefix = owner["prefix"]
        trees, snapshot = list(prefix), {}
        latest = owner["base_tree"] if owner["serial"] else previous.get("tree", owner["base_tree"])
        with tempfile.TemporaryDirectory(prefix="forge-author-index-") as scratch:
            index = Path(scratch) / "index"
            git(self.root, "read-tree", token(latest, OID), index=index)
            for group in groups:
                record = load(child(group, "manifest.json"))
                changes = record["changes"]
                index_rows = []
                for item in changes:
                    path = item["path"]
                    tracked(self.root, path)
                    mode = item["mode"]
                    if mode is None:
                        require(item["kind"] == "deleted", "AUTHOR_MANIFEST_INVALID")
                        row = b"0 " + b"0" * len(latest)
                    else:
                        require(mode in {"100644", "100755", "120000"} and
                                item["kind"] in {"added", "modified"}, "AUTHOR_MANIFEST_INVALID")
                        expected = token(item["sha256"], re.compile(r"[0-9a-f]{64}\Z"))
                        data = secure_bytes(child(group, expected))
                        require(sha256(data).hexdigest() == expected, "AUTHOR_BLOB_CHANGED")
                        blob = git(self.root, "hash-object", "-w", "--stdin", data=data).strip()
                        row = mode.encode() + b" " + blob
                    index_rows.append(row + b"\t" + os.fsencode(path) + b"\0")
                git(self.root, "update-index", "-z", "--index-info", data=b"".join(index_rows), index=index)
                nxt = token(git(self.root, "write-tree", index=index).decode().strip(), OID)
                ordinal = len(trees) + 1
                git(self.root, "update-ref", f"refs/forge/author/{delivery}/g{ordinal}", nxt)
                patch = self.save_patch(slug, delivery, str(ordinal), latest, nxt)
                files = sorted(os.fsdecode(path) for path in git(self.root, "diff", "--name-only",
                               "--no-renames", "-z", latest, nxt, "--").split(b"\0") if path)
                trees.append({"group": ordinal, "tree": nxt, "patch": patch, "files": files,
                              "worker": owner["worker"], "delivery": delivery})
                latest = nxt
                snapshot = record["snapshot"]
        if status == "DONE":
            tree = self.root if owner["mode"] == "in-place" else child(slot, "tree")
            if owner["mode"] == "archive":
                current = changed_against_archive(tree, child(slot, "base"), owner["deps"])
                current = {name: {key: item[key] for key in ("mode", "sha256")} for name, item in current.items()}
            else:
                names = paths(tree, owner["base_tree"])
                names -= set(owner["deps"])
                current = {name: {key: item[key] for key in ("mode", "sha256")}
                           for name, item in snapshots(tree, names).items()}
            for name in set(snapshot) | set(current):
                item = _file(tracked(tree, name))
                actual = item[0] if item else {"mode": None, "sha256": None}
                require(actual == snapshot.get(name), "AUTHOR_UNCHECKPOINTED_CHANGES")
        report = self.artifact(slug, "author-report.md")
        evidence = None
        if report.exists():
            report_bytes = secure_bytes(report)
            report_name = f"author-series/{delivery}/author-report.md"
            write(self.artifact(slug, report_name), report_bytes, immutable=True)
            evidence = {"file": report_name, "sha256": sha256(report_bytes).hexdigest()}
        publication = {**{k: owner[k] for k in ("delivery", "worker", "mode", "base_head", "base_tree",
                                                "baseline", "revision")},
                       "tree": latest, "groups": trees, "patch": self.save_patch(
                           slug, delivery, "all", owner["base_tree"], latest),
                       "snapshot": snapshot, "status": {"DONE": "ready", "HANDOFF": "handed-off"}.get(status, "partial"),
                       "serial": owner["serial"], "group_count": owner["group_count"],
                       "next_group": owner["first_group"],
                       "landed": list(previous.get("landed") or ()),
                       "files": sorted(os.fsdecode(path) for path in git(self.root, "diff", "--name-only",
                                       "--no-renames", "-z", owner["base_tree"], latest, "--").split(b"\0") if path),
                       "test_report": evidence}
        dump(output, publication)
        self.cleanup(publication)

    def save_patch(self, slug, delivery, name, left, right):
        content = git(self.root, "diff", "--binary", "--no-ext-diff", "--no-renames", left, right, "--")
        filename = f"author-series/{delivery}/g{name}.patch"
        write(self.artifact(slug, filename), content, immutable=True)
        return {"file": filename, "sha256": sha256(content).hexdigest()}

    def patch(self, series, slug, group):
        if group == "all":
            claim = series["patch"]
        else:
            require(group.isdecimal() and 1 <= int(group) <= len(series["groups"]), "AUTHOR_GROUP_ORDER")
            claim = series["groups"][int(group) - 1]["patch"]
        data = secure_bytes(self.artifact(slug, claim["file"]))
        require(sha256(data).hexdigest() == claim["sha256"], "AUTHOR_PATCH_CHANGED")
        return data

    def cleanup(self, series):
        slot = child(self.work, token(series["delivery"], DELIVERY))
        require(not slot.is_symlink(), "AUTHOR_PATH_SYMLINK")
        tree = child(slot, "tree")
        if series["mode"] == "scratch" and tree.exists():
            # Run only from the original trusted git root, never from the child worktree.
            git(self.root, "worktree", "remove", "--force", os.fspath(tree))
        if slot.exists():
            shutil.rmtree(slot)

    def landing_worker(self, slug, delivery, action, group, worker, session, incarnation):
        owner = self.owner()
        require((worker, session, incarnation) == (owner.get("integrator"), owner["session"],
                                                   owner["incarnation"]), "AUTHOR_DELIVERY_MISMATCH")
        self.landing(slug, delivery, action, group)

    def landing(self, slug, delivery, action, group="all"):
        owner = self.owner()
        require(owner["slug"] == slug and owner.get("integrator_delivery") == delivery, "AUTHOR_DELIVERY_MISMATCH")
        series = load(self.artifact(slug, "author-series.yml"))
        patch = self.patch(series, slug, group)
        done = {n for item in series["landed"] for n in item["groups"]}
        require((group == "all" and not done and not series.get("serial")) or
                (group != "all" and int(group) == len(done) + 1), "AUTHOR_GROUP_ORDER")
        if series.get("serial"):
            require(int(group) == series["next_group"], "AUTHOR_GROUP_ORDER")
        tree = series["tree"] if group == "all" else series["groups"][int(group) - 1]["tree"]
        head = series["landed"][-1]["commit"] if series["landed"] else series["base_head"]
        if action == "apply":
            require(oid(self.root, "HEAD") == head, "AUTHOR_BASE_MOVED")
            if self.matches(tree, series["files"], series["baseline"]):
                return
            require(series["mode"] != "in-place" and worktree_manifest(self.root, head) == series["baseline"],
                    "AUTHOR_BASE_MOVED")
            if patch:
                git(self.root, "apply", "--check", "--binary", "-", data=patch)
                git(self.root, "apply", "--binary", "-", data=patch)
            require(self.matches(tree, series["files"], series["baseline"]), "AUTHOR_TREE_MISMATCH")
        elif series["mode"] != "in-place":
            require(oid(self.root, "HEAD") == head and self.matches(tree, series["files"], series["baseline"]),
                    "RESTORE_REFUSED")
            if patch:
                git(self.root, "apply", "--check", "-R", "--binary", "-", data=patch)
                git(self.root, "apply", "-R", "--binary", "-", data=patch)

    def matches(self, tree, files, baseline):
        require(OID.fullmatch(tree), "AUTHOR_TREE_INVALID")
        actual = worktree_manifest(self.root, tree)
        expected = {name: item for name, item in baseline.items() if name not in files}
        # Neither a user's pre-existing dirty path nor any unrelated late edit belongs to this series.
        return actual == expected

    def attach_integrator(self, slug, delivery, worker):
        owner = self.owner(None)
        if owner is not None and owner["slug"] == slug:
            owner.update(integrator_delivery=token(delivery, DELIVERY), integrator=worker)
            dump(child(self.claim, "owner.json"), owner)

    def evidence(self, slug, delivery, commit):
        owner = self.owner(None)
        if owner is None or owner.get("integrator_delivery") != delivery or owner["slug"] != slug:
            return None
        series = load(self.artifact(slug, "author-series.yml"))
        commit = token(commit, OID)
        actual = oid(self.root, commit + "^{tree}")
        trailers = git(self.root, "show", "-s", "--format=%(trailers:only,unfold)", commit).decode().splitlines()
        fields = dict(line.split(": ", 1) for line in trailers if ": " in line)
        groups = fields.get("Forge-Author-Groups", "")
        if not series.get("serial") and groups == f"1..{len(series['groups'])}":
            target = series["tree"]
            numbers = list(range(1, len(series["groups"]) + 1))
        else:
            require(groups.isdecimal() and 1 <= int(groups) <= len(series["groups"]), "AUTHOR_GROUP_EVIDENCE")
            target = series["groups"][int(groups) - 1]["tree"]
            numbers = [int(groups)]
        require(fields.get("Forge-Author-Tree") == target and
                fields.get("Forge-Author-Delivery") == series["delivery"] and
                fields.get("Forge-Authored-By") == series["worker"], "AUTHOR_TRAILER_MISMATCH")
        delta = fields.get("Forge-Integration-Delta", "")
        require(actual == target or (series["revision"] > 0 and delta), "AUTHOR_TREE_MISMATCH")
        require(actual != target or not delta, "AUTHOR_EMPTY_DELTA")
        final_group = series["groups"][numbers[-1] - 1]
        author_delivery = token(final_group["delivery"], DELIVERY)
        ref = f"refs/forge/author/{author_delivery}/g{numbers[-1]}"
        require(oid(self.root, ref) == target, "AUTHOR_TREE_ANCHOR_MISMATCH")
        recorded = [item for item in series["landed"] if item["delivery"] != delivery]
        earlier = {n for item in recorded for n in item["groups"]}
        require(numbers[0] == len(earlier) + 1, "AUTHOR_GROUP_ORDER")
        expected_parent = recorded[-1]["commit"] if recorded else series["base_head"]
        require(oid(self.root, commit + "^") == expected_parent, "AUTHOR_BASE_MOVED")
        return {"delivery": delivery, "commit": commit, "tree": actual, "expected": target, "groups": numbers,
                "delta": delta}

    def finish_integration(self, slug, stage, delivery, worker, status, commit, message):
        owner = self.owner(None)
        series_path = self.artifact(slug, "author-series.yml")
        if status == "ERROR" and owner and "AUTHOR_REJECTED" in message:
            require(owner and owner.get("integrator_delivery") == delivery, "AUTHOR_DELIVERY_MISMATCH")
            series = load(series_path)
            series.update(status="rejected", rejected=delivery)
            dump(series_path, series)
            return
        if status != "DONE":
            return
        contributor_path = self.artifact(slug, "contributors.yml")
        report = load(contributor_path, {})
        workers = set(report.get("workers") or ())
        landings = report.get("landings") or {}
        if delivery in landings and (not owner or owner.get("integrator_delivery") != delivery):
            return
        landing = self.evidence(slug, delivery, commit)
        if landing is None:
            workers.add(worker)
            landing = {"delivery": delivery, "commit": commit, "worker": worker, "collapsed": True}
        else:
            series = load(series_path)
            for number in landing["groups"]:
                workers.add(series["groups"][number - 1]["worker"])
            if landing["delta"]:
                workers.add(worker)
                landing["delta_stat"] = git(self.root, "diff", "--stat", landing["expected"], landing["tree"]).decode()
            if not any(item["delivery"] == delivery for item in series["landed"]):
                series["landed"].append(landing)
                dump(series_path, series)
        landings[delivery] = landing
        dump(contributor_path, {"workers": sorted(workers), "landings": landings})
        if owner and landing.get("groups"):
            landed = {n for item in series["landed"] for n in item["groups"]}
            if series.get("serial") and len(landed) < series["group_count"]:
                series.update(status="serial-next", next_group=len(landed) + 1)
                dump(series_path, series)
            elif len(landed) == len(series["groups"]):
                series.update(status="landed", next_group=None)
                dump(series_path, series)
                self.release_owner()

    def release_owner(self):
        child(self.claim, "owner.json").unlink()
        self.claim.rmdir()

    def abort(self, slug, session, incarnation, broker_writers="[]"):
        owner = self.owner()
        require((slug, session, incarnation) == (owner["slug"], owner["session"], owner["incarnation"]),
                "AUTHOR_DELIVERY_MISMATCH")
        open_chain = any(row.get("slug") == slug and row.get("session") == session
                         for row in self.list_pending_writers({name: "commit" for name in INTEGRATOR}))
        require(not open_chain and owner.get("integrator_delivery") not in json.loads(broker_writers), "TREE_BUSY")
        series = load(self.artifact(slug, "author-series.yml"), {})
        self.cleanup(owner)
        if series:
            series["status"] = "abandoned"
            dump(self.artifact(slug, "author-series.yml"), series)
        self.release_owner()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root")
    parser.add_argument("action")
    parser.add_argument("arguments", nargs="*")
    args = parser.parse_args()
    operations = {
        "prepare": Series.prepare, "validate": Series.validate_author, "materialize": Series.materialize,
        "attach": Series.attach_integrator, "finish": Series.finish_integration, "landing-worker": Series.landing_worker,
        "abort": Series.abort, "checkpoint": lambda self, group: self.checkpoint(int(group)),
        "state": lambda self, slug, stage: print(json.dumps(self.state(slug, stage))),
        "evidence": lambda self, *info: print(json.dumps(self.evidence(*info))),
    }
    try:
        series = Series(args.root)
        if args.action == "gate":
            session, incarnation, slug, stage, capability, runtime, broker = args.arguments
            stages = json.loads(secure_bytes(Path(runtime)))["stage_capabilities"]
            series.gate(session, incarnation, slug, stage, capability, stages, json.loads(broker))
        else:
            require(args.action in operations, "AUTHOR_COMMAND_INVALID")
            operations[args.action](series, *args.arguments)
    except (OSError, Refused, KeyError, TypeError, ValueError, yaml.YAMLError, subprocess.CalledProcessError) as exc:
        print(f"AUTHOR: {exc}", file=__import__("sys").stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())