"""Command Center projects: a saved name + an existing git directory (plan §3.1-§3.3).

THE FILE IS WRITTEN ONLY BY FORGE-WEB. It lives at
`${FORGE_WEB_PROJECTS_FILE:-$HOME/.config/forge/command-center-projects.json}` and is never the
repository registry: `bin/forge` rewrites that registry's alias and path on every spawn.

    { "schema": "cc-projects/1", "seeded_at": "...",
      "projects": [ {"id", "name", "directory", "repo_id", "origin", "created_at"} ] }

MANUAL ASSIGNMENTS LIVE IN A SIBLING FILE, `<stem>.assignments.json` beside this one (a scratch
FORGE_WEB_PROJECTS_FILE therefore gets a scratch assignments file too):

    { "schema": "cc-assignments/1",
      "assignments": [ {"session_key", "project_id", "session_name", "assigned_at"} ] }

so an OLDER build, which rewrites this file with schema/seeded_at/projects only, can never drop
them, and this file's schema and bytes are unchanged. Both files are written under the same
flock (`<projects file>.lock`; the sidecar has no lock of its own). An absent assignments file is
"no overrides"; an unreadable or malformed one is ignored (repository matching applies), never
written over, and assignment writes are refused with `assignment_store_unavailable`. `delete`
replaces the projects file and then the sidecar: a crash between the two leaves overrides that
name a deleted project, which `view()` ignores and prune removes once their sessions end.

Writes follow the registry_write discipline: flock(<file>.lock) -> re-read under the lock ->
mutate -> <file>.tmp.<pid> -> fsync -> re-parse -> os.replace. Reads are cached on
(st_ino, st_size, st_mtime_ns), one stat per tick.

States: "ok"; "unseeded" (file absent); "unavailable" (malformed JSON, > 1 MiB, another
schema, or an invalid record). An unavailable file is never written, never seeded over, and
every project write is refused with `project_store_unavailable`.

MEMBERSHIP IS COMPUTED, EXCEPT FOR MANUAL OVERRIDES. `view()` maps every live session, every
tick: an operator assignment (keyed by the session's server-issued handle, which is
deterministic per incarnation and changes when a name or tmux id is reused) wins; otherwise
`assign()` picks the project whose effective repository id equals the session's
(repo_identity), so a terminal-started session in a project's repository joins it without anyone
registering it. A test session that matches nothing is tried once more through the checkout its
producer stamped (FORGE_PARENT_ROOT). Overrides are pruned only from a confirmed inventory
(collector); removing a project removes the overrides that point at it, and an override naming
a project that no longer exists is ignored.

SEEDING RUNS ONCE, AGAINST AN ABSENT FILE ONLY, so a deleted project can never reappear.
Removing the file by hand is the documented way to seed again.
"""

from __future__ import annotations

import contextlib
import datetime
import fcntl
import json
import logging
import os
import re
import secrets
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

from . import ephemeral, repo_identity

SCHEMA = "cc-projects/1"
ASSIGN_SCHEMA = "cc-assignments/1"
FILE_MAX = 1 << 20
NAME_MAX = 80
DIRECTORY_MAX = 4096
ID_RE = re.compile(r"^p-[0-9a-f]{12}$")
ORIGINS = ("seed", "user")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
#: models.HANDLE_RE restricted to session handles.
_SESSION_KEY = re.compile(r"^s-[0-9a-f]{8,64}$")

log = logging.getLogger("forge_web.projects")


def projects_path(env: dict[str, str] | None = None) -> Path:
    """Resolved from the server environment, the way discovery.registry_path is."""
    env = os.environ if env is None else env
    explicit = env.get("FORGE_WEB_PROJECTS_FILE")
    if explicit:
        return Path(explicit).expanduser()
    return Path(env.get("HOME", "~")).expanduser() / ".config" / "forge" / "command-center-projects.json"


def assignments_path(projects_file: Path) -> Path:
    """`command-center-projects.json` -> `command-center-projects.assignments.json`, beside it."""
    projects_file = Path(projects_file)
    return projects_file.with_name(projects_file.stem + ".assignments.json")


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_assignments(raw: bytes) -> tuple[str, dict[str, dict[str, str]], str]:
    """(state, {session_key: record}, detail)."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        return "unavailable", {}, "assignments file is not valid JSON: %s" % exc
    if (not isinstance(data, dict) or data.get("schema") != ASSIGN_SCHEMA
            or not isinstance(data.get("assignments"), list)):
        return "unavailable", {}, "assignments file schema is not %s" % ASSIGN_SCHEMA
    out: dict[str, dict[str, str]] = {}
    for item in data["assignments"]:
        if (not isinstance(item, dict)
                or not isinstance(item.get("session_key"), str) or not _SESSION_KEY.match(item["session_key"])
                or not isinstance(item.get("project_id"), str) or not ID_RE.match(item["project_id"])):
            return "unavailable", {}, "assignments file has a malformed record"
        out[item["session_key"]] = {k: str(item.get(k) or "")
                                    for k in ("session_key", "project_id", "session_name", "assigned_at")}
    return "ok", out, ""


@dataclass(frozen=True)
class ProjectRecord:
    id: str
    name: str
    directory: str
    repo_id: str
    origin: str
    created_at: str


class ProjectError(Exception):
    """A refused project write. `code` is the stable Problem code."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


def check_name(name: Any) -> str:
    if not isinstance(name, str):
        raise ProjectError("invalid_name", "the project name must be text")
    trimmed = name.strip()
    if not 1 <= len(trimmed) <= NAME_MAX:
        raise ProjectError("invalid_name", "the project name must be 1..%d characters" % NAME_MAX)
    if _CONTROL.search(trimmed):
        raise ProjectError("invalid_name", "the project name may not contain control characters")
    return trimmed


def check_directory_text(directory: Any) -> str:
    if (not isinstance(directory, str) or not directory or "\x00" in directory
            or len(directory.encode("utf-8")) > DIRECTORY_MAX or not os.path.isabs(directory)):
        raise ProjectError("invalid_directory",
                           "the directory must be an absolute path of at most %d bytes" % DIRECTORY_MAX)
    return directory


def not_git_detail(path: str) -> str:
    return ("%s is not a Git repository. Create one there first (`git init`, then make a first "
            "commit), then add it as a project." % path)


def effective_repo_id(record: ProjectRecord) -> str:
    """Live resolution of the directory wins; the stored id is used only when the directory
    no longer resolves (removed, renamed, temporarily absent)."""
    return repo_identity.resolve(record.directory).repo_id or record.repo_id


def _parse(raw: bytes) -> tuple[str, list[ProjectRecord], str, str | None]:
    """(state, records, detail, seeded_at)."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        return "unavailable", [], "projects file is not valid JSON: %s" % exc, None
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        return "unavailable", [], "projects file schema is not %s" % SCHEMA, None
    items = data.get("projects")
    if not isinstance(items, list):
        return "unavailable", [], "projects file has no projects list", None
    records: list[ProjectRecord] = []
    for item in items:
        if not isinstance(item, dict):
            return "unavailable", [], "projects file has a malformed record", None
        try:
            record = ProjectRecord(**{k: item[k] for k in ("id", "name", "directory", "repo_id",
                                                           "origin", "created_at")})
        except KeyError as exc:
            return "unavailable", [], "projects file record lacks %s" % exc, None
        if (not all(isinstance(v, str) for v in asdict(record).values())
                or not ID_RE.match(record.id) or record.origin not in ORIGINS):
            return "unavailable", [], "projects file has a malformed record", None
        records.append(record)
    seeded = data.get("seeded_at")
    return "ok", records, "", seeded if isinstance(seeded, str) else None


class ProjectStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.assign_path = assignments_path(self.path)
        self._key: tuple[int, int, int] | None = None
        self._cached: tuple[str, list[ProjectRecord], str] = ("unseeded", [], "")
        self._akey: tuple[int, int, int] | None = None
        self._acached: tuple[str, dict[str, dict[str, str]], str] = ("ok", {}, "")

    # -- reads ---------------------------------------------------------------

    def load(self) -> tuple[str, list[ProjectRecord], str]:
        """(state, records, detail). One stat when nothing changed."""
        try:
            st = os.stat(self.path)
        except FileNotFoundError:
            self._key = None
            self._cached = ("unseeded", [], "")
            return self._cached
        except OSError as exc:
            self._key = None
            self._cached = ("unavailable", [], "projects file unreadable: %s" % exc)
            return self._cached
        key = (st.st_ino, st.st_size, st.st_mtime_ns)
        if key == self._key:
            return self._cached
        state, records, detail = self._read_unlocked()
        self._key = key
        self._cached = (state, records, detail)
        return self._cached

    def _read_unlocked(self) -> tuple[str, list[ProjectRecord], str]:
        try:
            with open(self.path, "rb") as handle:
                raw = handle.read(FILE_MAX + 1)
        except FileNotFoundError:
            return "unseeded", [], ""
        except OSError as exc:
            return "unavailable", [], "projects file unreadable: %s" % exc
        if len(raw) > FILE_MAX:
            return "unavailable", [], "projects file above %d bytes; not parsed" % FILE_MAX
        state, records, detail, _seeded = _parse(raw)
        return state, records, detail

    def get(self, project_id: str) -> ProjectRecord | None:
        state, records, _detail = self.load()
        if state != "ok":
            return None
        return next((r for r in records if r.id == project_id), None)

    def load_assignments(self) -> tuple[str, dict[str, dict[str, str]], str]:
        """(state, {session_key: record}, detail). An absent file is "ok" and empty: a store
        written before assignments existed reads exactly as it did. One stat when unchanged."""
        try:
            st = os.stat(self.assign_path)
        except FileNotFoundError:
            self._akey = None
            self._acached = ("ok", {}, "")
            return self._acached
        except OSError as exc:
            self._akey = None
            self._acached = ("unavailable", {}, "assignments file unreadable: %s" % exc)
            return self._acached
        key = (st.st_ino, st.st_size, st.st_mtime_ns)
        if key == self._akey:
            return self._acached
        self._acached = self._reread_assignments()
        self._akey = key
        return self._acached

    def assignments(self) -> dict[str, str]:
        """Manual overrides, session handle -> project id. Empty unless BOTH files are ok: an
        unavailable assignments file means "no overrides" (repository matching applies), never a
        broken fleet."""
        state, _records, _detail = self.load()
        astate, entries, detail = self.load_assignments()
        if state != "ok":
            return {}
        if astate != "ok":
            log.warning("command-center assignments ignored: %s", detail)
            return {}
        return {k: v["project_id"] for k, v in entries.items()}

    def _reread_assignments(self) -> tuple[str, dict[str, dict[str, str]], str]:
        try:
            with open(self.assign_path, "rb") as handle:
                raw = handle.read(FILE_MAX + 1)
        except FileNotFoundError:
            return "ok", {}, ""
        except OSError as exc:
            return "unavailable", {}, "assignments file unreadable: %s" % exc
        if len(raw) > FILE_MAX:
            return "unavailable", {}, "assignments file above %d bytes; not parsed" % FILE_MAX
        return _parse_assignments(raw)

    # -- writes --------------------------------------------------------------

    @contextlib.contextmanager
    def _locked(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = str(self.path) + ".lock"
        with open(lock_path, "a") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

    def _reread(self) -> tuple[str, list[ProjectRecord], str, str | None, bool]:
        """Under the lock: (state, records, detail, seeded_at, exists)."""
        try:
            with open(self.path, "rb") as handle:
                raw = handle.read(FILE_MAX + 1)
        except FileNotFoundError:
            return "unseeded", [], "", None, False
        except OSError as exc:
            return "unavailable", [], "projects file unreadable: %s" % exc, None, True
        if len(raw) > FILE_MAX:
            return "unavailable", [], "projects file above %d bytes; not parsed" % FILE_MAX, None, True
        state, records, detail, seeded = _parse(raw)
        return state, records, detail, seeded, True

    def _write(self, records: list[ProjectRecord], seeded_at: str | None) -> None:
        body: dict[str, Any] = {"schema": SCHEMA}
        if seeded_at:
            body["seeded_at"] = seeded_at
        body["projects"] = [asdict(r) for r in records]
        payload = (json.dumps(body, indent=2) + "\n").encode("utf-8")
        tmp = "%s.tmp.%d" % (self.path, os.getpid())
        try:
            with open(tmp, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            with open(tmp, "rb") as handle:
                if _parse(handle.read())[0] != "ok":
                    raise ProjectError("project_store_unavailable", "re-parse of the new projects file failed")
            os.replace(tmp, self.path)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp)
        self._key = None

    def _write_assignments(self, entries: dict[str, dict[str, str]]) -> None:
        """Same discipline as _write; called under self._locked() only."""
        body = {"schema": ASSIGN_SCHEMA, "assignments": [entries[k] for k in sorted(entries)]}
        payload = (json.dumps(body, indent=2) + "\n").encode("utf-8")
        tmp = "%s.tmp.%d" % (self.assign_path, os.getpid())
        try:
            with open(tmp, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            with open(tmp, "rb") as handle:
                if _parse_assignments(handle.read())[0] != "ok":
                    raise ProjectError("project_store_unavailable", "re-parse of the new assignments file failed")
            os.replace(tmp, self.assign_path)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp)
        self._akey = None

    @staticmethod
    def _check_folder(directory: Any) -> tuple[str, str]:
        """(realpath, repo id) of a nominated folder, or ProjectError (plan §3.6 order)."""
        text = check_directory_text(directory)
        real = os.path.realpath(text)
        if not os.path.exists(real):
            raise ProjectError("directory_not_found", "%s does not exist" % text)
        if not os.path.isdir(real):
            raise ProjectError("not_a_directory", "%s is not a directory" % text)
        ident = repo_identity.resolve(real, fresh=True)
        if ident.repo_id is None:
            raise ProjectError("not_a_git_repository", not_git_detail(real))
        return real, ident.repo_id

    @staticmethod
    def _refuse_duplicates(others: list[ProjectRecord], clean_name: str, repo_id: str | None) -> None:
        if any(r.name.casefold() == clean_name.casefold() for r in others):
            raise ProjectError("name_taken", "a project named %s already exists" % clean_name)
        if repo_id is None:                                   # folder unchanged: nothing new to collide
            return
        holder = next((r for r in others if effective_repo_id(r) == repo_id), None)
        if holder is not None:
            raise ProjectError("project_exists", "project %s already covers this repository (%s)"
                               % (holder.name, holder.directory))

    def create(self, name: Any, directory: Any, *, origin: str = "user") -> ProjectRecord:
        """Validate (in the order of plan §3.6) and save. Raises ProjectError."""
        clean_name = check_name(name)
        real, repo_id = self._check_folder(directory)
        with self._locked():
            state, records, detail, seeded, _exists = self._reread()
            if state == "unavailable":
                raise ProjectError("project_store_unavailable", detail)
            self._refuse_duplicates(records, clean_name, repo_id)
            taken = {r.id for r in records}
            new_id = "p-" + secrets.token_hex(6)
            while new_id in taken:
                new_id = "p-" + secrets.token_hex(6)
            record = ProjectRecord(id=new_id, name=clean_name, directory=real, repo_id=repo_id,
                                   origin=origin, created_at=_now_iso())
            self._write([*records, record], seeded)
            return record

    def update(self, project_id: str, name: Any, directory: Any) -> ProjectRecord:
        """Rename and/or re-point a project, under the lock. `id`, `origin` and `created_at` are
        kept (and the file's `seeded_at`); create's checks run with this project excluded from
        the duplicate checks. Only a CHANGED folder is re-validated, so a project whose folder is
        missing (listed with a launch blocker) can still be renamed. A folder change may change
        the repository (launch.py re-checks)."""
        clean_name = check_name(name)
        text = check_directory_text(directory)
        with self._locked():
            state, records, detail, seeded, _exists = self._reread()
            if state == "unavailable":
                raise ProjectError("project_store_unavailable", detail)
            prior = next((r for r in records if r.id == project_id), None)
            if prior is None:
                raise ProjectError("unknown_project", "no project %s" % project_id)
            others = [r for r in records if r.id != project_id]
            if text == prior.directory:
                real, repo_id = prior.directory, prior.repo_id
                self._refuse_duplicates(others, clean_name, None)
            else:
                real, repo_id = self._check_folder(text)
                self._refuse_duplicates(others, clean_name, repo_id)
            record = ProjectRecord(id=prior.id, name=clean_name, directory=real, repo_id=repo_id,
                                   origin=prior.origin, created_at=prior.created_at)
            self._write([record if r.id == project_id else r for r in records], seeded)
            return record

    def delete(self, project_id: str) -> ProjectRecord:
        """Remove the saved entry, and the manual assignments that point at it, and NOTHING
        else: no child process, and no filesystem change outside the two files, their lock and
        their temp files. A failed assignments write is logged, not raised: view() ignores an
        override naming a project that no longer exists."""
        with self._locked():
            state, records, detail, seeded, _exists = self._reread()
            if state == "unavailable":
                raise ProjectError("project_store_unavailable", detail)
            victim = next((r for r in records if r.id == project_id), None)
            if victim is None:
                raise ProjectError("unknown_project", "no project %s" % project_id)
            self._write([r for r in records if r.id != project_id], seeded)
            astate, entries, _adetail = self._reread_assignments()
            if astate == "ok":
                keep = {k: v for k, v in entries.items() if v["project_id"] != project_id}
                if len(keep) != len(entries):
                    try:
                        self._write_assignments(keep)
                    except (OSError, ProjectError) as exc:
                        log.warning("assignments to deleted project %s not pruned: %s", project_id, exc)
            return victim

    def set_assignment(self, session_key: str, project_id: str, *, session_name: str = "") -> None:
        """Manual membership for one live session incarnation (the caller validates the handle
        against the confirmed inventory)."""
        if not _SESSION_KEY.match(session_key or ""):
            raise ProjectError("unknown_session", "no live session for handle %s" % session_key)
        with self._locked():
            state, records, detail, _seeded, _exists = self._reread()
            if state == "unavailable":
                raise ProjectError("project_store_unavailable", detail)
            if not any(r.id == project_id for r in records):
                raise ProjectError("unknown_project", "no project %s" % project_id)
            astate, entries, adetail = self._reread_assignments()
            if astate == "unavailable":
                raise ProjectError("assignment_store_unavailable", adetail)
            entries[session_key] = {"session_key": session_key, "project_id": project_id,
                                    "session_name": session_name, "assigned_at": _now_iso()}
            self._write_assignments(entries)

    def clear_assignment(self, session_key: str) -> bool:
        """Back to repository matching. False (and no write) when there was no override."""
        with self._locked():
            astate, entries, adetail = self._reread_assignments()
            if astate == "unavailable":
                raise ProjectError("assignment_store_unavailable", adetail)
            if session_key not in entries:
                return False
            del entries[session_key]
            self._write_assignments(entries)
            return True

    def prune_assignments(self, live_keys: Iterable[str]) -> int:
        """Drop overrides whose session is absent from a CONFIRMED inventory (the caller's
        guarantee). Never writes over an unavailable file, and writes nothing when nothing is
        stale."""
        live = set(live_keys)
        astate, entries, _detail = self.load_assignments()      # stat-cached, no lock: usually a no-op
        if astate != "ok" or all(k in live for k in entries):
            return 0
        with self._locked():
            astate, entries, _detail = self._reread_assignments()
            if astate != "ok":
                return 0
            keep = {k: v for k, v in entries.items() if k in live}
            dropped = len(entries) - len(keep)
            if dropped:
                self._write_assignments(keep)
            return dropped

    def seed_once(self, sessions: Iterable[Any]) -> int | None:
        """One-time migration from live sessions (fleet order). Returns the number of projects
        written, or None when the file already exists (nothing is ever seeded over)."""
        with self._locked():
            if os.path.lexists(self.path):
                return None
            groups: dict[str, list[repo_identity.RepoIdentity]] = {}
            skipped = 0
            for session in sessions:
                if ephemeral.is_ephemeral_root(session.root):
                    continue                              # a test fixture never becomes a project
                ident = repo_identity.resolve(session.root, fresh=True)
                if ident.repo_id is None:
                    skipped += 1
                    continue
                groups.setdefault(ident.repo_id, []).append(ident)
            records: list[ProjectRecord] = []
            used: set[str] = set()
            stamp = _now_iso()
            for repo_id, idents in groups.items():
                first = idents[0]
                directory = (first.main_worktree if first.main_worktree and os.path.isdir(first.main_worktree)
                             else first.toplevel)
                base = os.path.basename(directory.rstrip("/")) or "project"
                name, n = base, 1
                while name.casefold() in used:
                    n += 1
                    name = "%s-%d" % (base, n)
                used.add(name.casefold())
                records.append(ProjectRecord(id="p-" + secrets.token_hex(6), name=name[:NAME_MAX],
                                             directory=directory, repo_id=repo_id, origin="seed",
                                             created_at=stamp))
            self._write(records, stamp)
        log.info("command-center projects seeded: file=%s projects=%d skipped_non_git=%d",
                 self.path, len(records), skipped)
        return len(records)


# ── membership ───────────────────────────────────────────────────────────────


def assign(session_root: str, records: list[ProjectRecord]) -> str | None:
    """The project a live session belongs to, or None (shown under "No project")."""
    rid = repo_identity.resolve(session_root).repo_id
    if rid is None:
        return None
    matches = [r for r in records if effective_repo_id(r) == rid]
    if not matches:
        return None
    return min(matches, key=lambda r: r.created_at).id


def location(session_root: str) -> str | None:
    """"root" (the main checkout), "worktree" (a linked worktree's top level), "other" (a
    subdirectory), or None when not in a git repository."""
    ident = repo_identity.resolve(session_root)
    if ident.repo_id is None:
        return None
    if os.path.realpath(session_root) == ident.toplevel:
        return "worktree" if ident.linked else "root"
    return "other"


def launch_blocker(record: ProjectRecord) -> str:
    """A HINT for the UI; `forge worktree ensure` is the authority."""
    if not os.path.isdir(record.directory):
        return "directory missing"
    ident = repo_identity.resolve(record.directory)
    if ident.repo_id is None or ident.toplevel is None:
        return "no longer a Git repository"
    if not os.path.isfile(os.path.join(ident.toplevel, ".claude", "forge-project.yml")):
        return "no .claude/forge-project.yml in %s" % ident.toplevel
    return ""


def suggestion(session_root: str) -> tuple[str | None, str | None]:
    """(suggested_name, suggested_directory) for a session under "No project": its MAIN
    checkout when that exists, else its toplevel; (None, None) when not in git."""
    ident = repo_identity.resolve(session_root)
    if ident.repo_id is None or ident.toplevel is None:
        return None, None
    directory = ident.main_worktree if ident.main_worktree and os.path.isdir(ident.main_worktree) else ident.toplevel
    return os.path.basename(directory.rstrip("/")) or directory, directory


def view(state: str, detail: str, records: list[ProjectRecord],
         sessions: list[tuple[str, str]], *, assignments: dict[str, str] | None = None,
         parents: dict[str, str] | None = None) -> dict[str, Any]:
    """The ProjectsView wire shape as a plain dict. `sessions` is [(session handle, root)] in
    fleet order; `assignments` the store's manual overrides; `parents` the stamped parent
    checkout of test sessions (handle -> FORGE_PARENT_ROOT). Pure apart from stat/.git reads."""
    items = []
    by_id: dict[str, dict[str, Any]] = {}
    for record in (records if state == "ok" else []):
        blocker = launch_blocker(record)
        entry = {"id": record.id, "name": record.name, "directory": record.directory,
                 "origin": record.origin, "members": [], "launchable": not blocker,
                 "launch_blocker": blocker}
        items.append(entry)
        by_id[record.id] = entry
    unassigned = []
    unassigned_tests = []
    live_records = records if state == "ok" else []
    manual = assignments or {}
    parent_roots = parents or {}
    for key, root in sessions:
        test = ephemeral.is_ephemeral_root(root)
        source = "manual"
        owner = manual.get(key)
        if owner not in by_id:
            source = "repo"
            owner = assign(root, live_records)
            if owner is None and test and parent_roots.get(key):
                owner = assign(parent_roots[key], live_records)
        if owner is not None and owner in by_id:
            by_id[owner]["members"].append({"session_key": key, "location": location(root) or "other",
                                            "source": source})
            continue
        if test:
            unassigned_tests.append(key)                  # never offered as "save as project"
            continue
        name, directory = suggestion(root)
        unassigned.append({"session_key": key, "in_git": directory is not None,
                           "suggested_name": name, "suggested_directory": directory})
    return {"state": state, "detail": detail, "items": items, "unassigned": unassigned,
            "unassigned_tests": unassigned_tests}
