"""cc-clickable-links: candidate resolution, the read-only check route, and the open-link action.

NO TEST HERE LAUNCHES FINDER OR A BROWSER. Every app built in this file goes through `_app()`,
which replaces `runner.execute` with a `Recorder` BEFORE the TestClient starts, so the open
route's argv is asserted without `/usr/bin/open` ever running.
"""

from __future__ import annotations

import ast
import asyncio
import os
import subprocess
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from forge_web import links
from forge_web.actions import CommandTable
from forge_web.app import create_app
from forge_web.models import LinkCheckRequest, OpenLinkRequest

OPEN = "/usr/bin/open"
#: The link routes refuse a non-loopback Host (TestClient's default is "testserver").
LOCAL = "http://127.0.0.1"


def rid() -> str:
    return str(uuid.uuid4())


class Recorder:
    """Stands in for ActionRunner.execute: records (argv, cwd), never spawns."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], str]] = []
        self.rc = 0
        self.err = ""

    async def __call__(self, argv: list[str], cwd: str) -> tuple[int, str, str, bool]:
        self.calls.append((list(argv), cwd))
        return self.rc, "", self.err, True


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    (root / ".dev" / "proposals").mkdir(parents=True)
    (root / ".dev" / "attention" / "payloads").mkdir(parents=True)
    (root / "web" / "backend").mkdir(parents=True)
    (root / "web" / "backend" / "app.py").write_text("print('hi')\n")
    return root


def _app(checkout, tmp_path: Path, *, mutations: str = "1"):
    root = _project(tmp_path)
    checkout.set_sessions([("forge-x", str(root), "$4", "1700000000")])
    checkout.env["FORGE_WEB_MUTATIONS_ENABLED"] = mutations
    app = create_app(checkout.cfg())
    recorder = Recorder()
    app.state.runner.execute = recorder
    return app, root, recorder


@pytest.fixture
def lc(checkout, tmp_path):
    app, root, recorder = _app(checkout, tmp_path)
    with TestClient(app, base_url=LOCAL) as client:
        client.forge_root = root                          # type: ignore[attr-defined]
        client.recorder = recorder                        # type: ignore[attr-defined]
        yield client


def _session(client) -> tuple[str, dict]:
    for _ in range(80):
        fleet = client.get("/api/fleet").json()
        if fleet["sessions"]:
            key = fleet["sessions"][0]["identity"]["key"]
            return key, client.get("/api/sessions/%s" % key).json()
        time.sleep(0.1)
    raise AssertionError("the collector never published a session")


def _finished(client, operation_id: str) -> dict:
    for _ in range(100):
        receipt = client.get("/api/operations/%s" % operation_id).json()
        if receipt["state"] not in ("queued", "running"):
            return receipt
        time.sleep(0.05)
    raise AssertionError("operation %s never finished" % operation_id)


def _check(client, key: str, candidates: list[str]):
    return client.post("/api/sessions/%s/links/check" % key, json={"candidates": candidates})


def _open(client, key: str, detail: dict, kind: str, target: str, **extra):
    body = {"request_id": rid(), "revision": detail["revision"], "kind": kind, "target": target}
    body.update(extra)
    return client.post("/api/sessions/%s/actions/open-link" % key, json=body)


# ── links.py, pure ───────────────────────────────────────────────────────────


def test_resolve_path_absolute_home_relative_and_line_suffix(tmp_path, monkeypatch):
    root = _project(tmp_path)
    folder = tmp_path / "abs-folder"
    folder.mkdir()
    home = tmp_path / "home2"
    (home / "notes").mkdir(parents=True)
    (home / "notes" / "todo.md").write_text("x")
    monkeypatch.setenv("HOME", str(home))
    app_py = os.path.join(str(root), "web", "backend", "app.py")

    assert links.resolve_path(str(folder), str(root)) == (str(folder), "directory")
    assert links.resolve_path(str(folder) + "/", str(root)) == (str(folder), "directory")
    assert links.resolve_path("~/notes/todo.md", str(root)) == (str(home / "notes" / "todo.md"), "file")
    assert links.resolve_path("web/backend/app.py", str(root)) == (app_py, "file")
    assert links.resolve_path("web/backend/app.py:12", str(root)) == (app_py, "file")
    assert links.resolve_path("web/backend/app.py:12:4", str(root)) == (app_py, "file")
    assert links.resolve_path("./web/backend", str(root)) == (os.path.join(str(root), "web", "backend"), "directory")


def test_resolve_path_relative_is_per_session_root(tmp_path):
    """C3: the same relative text resolves in each session's own worktree, and only there."""
    a = tmp_path / "a"
    b = tmp_path / "b"
    (a / "docs").mkdir(parents=True)
    (a / "docs" / "plan.md").write_text("x")
    b.mkdir()
    assert links.resolve_path("docs/plan.md", str(a)) == (str(a / "docs" / "plan.md"), "file")
    assert links.resolve_path("docs/plan.md", str(b)) is None


def test_resolve_path_leaves_non_paths_and_missing_paths_unconfirmed(tmp_path):
    root = _project(tmp_path)
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)
    for text in ("and/or", "web/backend/nope.py", "/", "//", "-R/x", "README.md", "web",
                 "https://example.com/a", "web/\x00backend", "web/\nbackend", "~user/x",
                 "w/" + "x" * 1030, str(fifo), "", "~/", "~//", "-x/y"):
        assert links.resolve_path(text, str(root)) is None, text
    # A relative candidate never resolves against a non-absolute root.
    assert links.resolve_path("web/backend/app.py", "relative-root") is None


def test_package_like_directories_are_files_so_they_are_only_ever_revealed(tmp_path):
    """C2: `open Tool.app` would LAUNCH it and `open Notes.rtfd` would open TextEdit. A directory
    whose real name has an extension resolves as a file, so a click only reveals it."""
    root = _project(tmp_path)
    for name in ("Tool.app", "Foo.APP", "Notes.rtfd"):
        (root / name).mkdir()
        assert links.resolve_path(name + "/", str(root)) == (str(root / name), "file"), name
    os.symlink(root / "Tool.app", root / "tool")
    assert links.resolve_path("./tool", str(root)) == (str(root / "tool"), "file")
    (root / "Bundle" / "Contents").mkdir(parents=True)
    (root / "Bundle" / "Contents" / "Info.plist").write_text("<plist/>")
    assert links.resolve_path("./Bundle", str(root)) == (str(root / "Bundle"), "file")
    # Ordinary folders stay folders: numeric "extensions" and leading-dot names.
    for name in ("v1.2", "python3.14", "release-2.0"):
        (root / name).mkdir()
        assert links.resolve_path("./" + name, str(root)) == (str(root / name), "directory"), name
    (root / ".dev" / "x").mkdir(parents=True, exist_ok=True)
    assert links.resolve_path(".dev/x", str(root)) == (str(root / ".dev" / "x"), "directory")
    assert links.resolve_path("./.dev", str(root)) == (str(root / ".dev"), "directory")


def test_the_check_module_never_spawns(tmp_path, monkeypatch):
    """T-B8 at module level: with every spawn primitive booby-trapped, links.check still answers."""
    def boom(*_a, **_k):
        raise AssertionError("links.check spawned a subprocess")

    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", boom)
    monkeypatch.setattr(os, "system", boom)
    (tmp_path / "a").mkdir()
    assert links.check(["a/", "b/c"], str(tmp_path)) == {"a/": "directory", "b/c": None}


def test_check_maps_every_candidate(tmp_path):
    root = _project(tmp_path)
    assert links.check(["web/backend", "web/backend/app.py", "and/or"], str(root)) == {
        "web/backend": "directory", "web/backend/app.py": "file", "and/or": None}


def test_require_path_refuses_in_plain_english(tmp_path):
    root = _project(tmp_path)
    with pytest.raises(links.LinkRefused, match="starts with"):
        links.require_path("-R", str(root))
    with pytest.raises(links.LinkRefused, match="No file or folder named web/nope.py"):
        links.require_path("web/nope.py", str(root))


def test_validate_url_allows_only_http_and_https():
    for good in ("http://example.com", "https://example.com/a?b=1#c", "https://127.0.0.1:8080/x"):
        assert links.validate_url(good) == good
    for bad in ("file:///etc/passwd", "javascript:alert(1)", "ftp://example.com", "vscode://file/x",
                "x-forge://open", "HTTPS://EXAMPLE.COM", "-https://example.com", "https://ex ample.com",
                "https://example.com\n", "https://example.com/\x07", "https://", "https:///etc/passwd",
                "https://?q", "example.com/path", "https://e.com/" + "a" * 2100):
        with pytest.raises(links.LinkRefused):
            links.validate_url(bad)


def test_links_module_cannot_start_a_process():
    """D4: the check route is read-only — os.stat only. Pin that the module it calls imports
    nothing that can spawn."""
    tree = ast.parse(Path(links.__file__).read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert imported <= {"__future__", "os", "re", "stat", "typing"}, imported
    source = Path(links.__file__).read_text()
    for forbidden in ("os.system", "os.popen", "os.exec", "os.spawn", "os.fork", "posix_spawn"):
        assert forbidden not in source, forbidden


def test_command_table_link_argv_is_open_only_and_never_an_editor(checkout):
    table = CommandTable(checkout.cfg())
    assert table.open_url("https://example.com/a") == [OPEN, "-u", "https://example.com/a"]
    assert table.open_folder("/p/a") == [OPEN, "--", "/p/a"]
    assert table.reveal_file("/p/a/x.py") == [OPEN, "-R", "--", "/p/a/x.py"]
    # C2: no editor, no named app, no default-app open of a file.
    for argv in (table.open_url("https://e.test"), table.open_folder("/p"), table.reveal_file("/p/x")):
        assert not {"-a", "-b", "-e", "-t", "-f", "--args"} & set(argv)


def test_request_models_are_strict_with_4x_backstops():
    """No base directory, cwd, argv or root can ride along; `kind` is a closed set. The precise
    caps are refused by the routes as Problems (tests below); the models only stop absurd bodies."""
    LinkCheckRequest(candidates=["a/b"] * (links.CANDIDATES_MAX + 1))         # route refuses this one
    LinkCheckRequest(candidates=["a/" + "b" * links.CANDIDATE_MAX_CHARS])      # ... and this one
    for bad in ({"candidates": ["a/b"], "root": "/"},
                {"candidates": ["a/b"] * (4 * links.CANDIDATES_MAX + 1)},
                {"candidates": ["a/" + "b" * (4 * links.CANDIDATE_MAX_CHARS)]}):
        with pytest.raises(ValidationError):
            LinkCheckRequest(**bad)
    base = {"request_id": rid(), "revision": 1}
    OpenLinkRequest(**base, kind="url", target="https://e.test")
    OpenLinkRequest(**base, kind="url", target="h" * (links.TARGET_MAX_CHARS + 1))   # links.py refuses
    for bad in ({"kind": "file", "target": "/x"}, {"kind": "path"}, {"kind": "url", "target": ""},
                {"kind": "url", "target": "h" * (4 * links.TARGET_MAX_CHARS + 1)},
                {"kind": "path", "target": "/x", "cwd": "/"},
                {"kind": "path", "target": "/x", "argv": ["/bin/sh"]}):
        with pytest.raises(ValidationError):
            OpenLinkRequest(**base, **bad)


# ── the check route ──────────────────────────────────────────────────────────


def test_check_route_confirms_absolute_home_relative_and_line_suffix(lc, tmp_path):
    key, detail = _session(lc)
    root = detail["identity"]["root"]
    folder = tmp_path / "abs-folder"
    folder.mkdir()
    home = Path(os.environ["HOME"])                     # conftest pins HOME to a temp folder
    (home / "notes").mkdir(parents=True, exist_ok=True)
    (home / "notes" / "todo.md").write_text("x")
    response = _check(lc, key, [str(folder), "~/notes/todo.md", "web/backend/app.py",
                                "web/backend/app.py:12", "and/or", "web/backend/nope.py", "/clear"])
    assert response.status_code == 200
    assert response.json() == {"results": {
        str(folder): "directory", "~/notes/todo.md": "file", "web/backend/app.py": "file",
        "web/backend/app.py:12": "file", "and/or": None, "web/backend/nope.py": None, "/clear": None}}
    assert os.path.isfile(os.path.join(root, "web", "backend", "app.py"))


def test_check_route_refuses_an_unknown_session(lc):
    _session(lc)
    response = _check(lc, "s-deadbeefdeadbeef", ["web/backend/app.py"])
    assert response.status_code == 404 and response.json()["code"] == "unknown_session"


def test_check_route_refuses_over_limit_requests(lc):
    key, _ = _session(lc)
    too_many = _check(lc, key, ["a/b"] * (links.CANDIDATES_MAX + 1))
    assert (too_many.status_code, too_many.json()["code"]) == (422, "not_actionable")
    too_long = _check(lc, key, ["a/" + "b" * links.CANDIDATE_MAX_CHARS])
    assert (too_long.status_code, too_long.json()["code"]) == (422, "not_actionable")
    assert too_long.json()["detail"]
    assert lc.post("/api/sessions/%s/links/check" % key,
                   json={"candidates": ["a/b"], "root": "/"}).status_code == 422
    assert _check(lc, key, ["a/b"] * links.CANDIDATES_MAX).status_code == 200       # the boundary
    assert _check(lc, key, []).json() == {"results": {}}
    # Past the 4x model backstop: a schema 422 before the handler iterates anything.
    assert _check(lc, key, ["a/b"] * (4 * links.CANDIDATES_MAX + 1)).status_code == 422
    assert lc.recorder.calls == []


def test_check_route_resolves_relative_paths_against_the_session_root_not_the_server_cwd(lc, tmp_path, monkeypatch):
    key, _ = _session(lc)
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "only").mkdir(parents=True)
    (elsewhere / "only" / "here.py").write_text("")
    monkeypatch.chdir(elsewhere)
    assert _check(lc, key, ["only/here.py"]).json() == {"results": {"only/here.py": None}}


def test_check_route_spawns_no_subprocess(lc, checkout, monkeypatch):
    key, _ = _session(lc)
    spawned: list[list[str]] = []
    real_exec, real_popen = asyncio.create_subprocess_exec, subprocess.Popen

    async def exec_spy(*argv, **kwargs):
        spawned.append([str(a) for a in argv])
        return await real_exec(*argv, **kwargs)

    class PopenSpy(real_popen):                            # type: ignore[misc, valid-type]
        def __init__(self, args, *a, **kw):
            spawned.append([str(x) for x in (args if isinstance(args, (list, tuple)) else [args])])
            super().__init__(args, *a, **kw)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", exec_spy)
    monkeypatch.setattr(subprocess, "Popen", PopenSpy)
    before = len(checkout.calls())
    for _ in range(3):
        assert _check(lc, key, ["web/backend/app.py", "/tmp", "and/or"]).status_code == 200
    assert lc.recorder.calls == []
    assert not [argv for argv in spawned if OPEN in argv or "web/backend/app.py" in argv]
    assert [c for c in checkout.calls()[before:] if c[:2] != ["forge", "board"]] == []


def test_check_route_is_not_mutations_gated(checkout, tmp_path):
    app, _root, recorder = _app(checkout, tmp_path, mutations="0")
    with TestClient(app, base_url=LOCAL) as client:
        key, _ = _session(client)
        response = _check(client, key, ["web/backend/app.py"])
        assert response.status_code == 200
        assert response.json() == {"results": {"web/backend/app.py": "file"}}
    assert recorder.calls == []


# ── the open-link action ─────────────────────────────────────────────────────


def test_open_url_runs_open_u_in_the_session_root(lc):
    key, detail = _session(lc)
    response = _open(lc, key, detail, "url", "https://example.com/a?b=1")
    assert response.status_code == 200
    receipt = _finished(lc, response.json()["operation_id"])
    assert receipt["state"] == "exited" and receipt["rc"] == 0
    assert receipt["action"] == "open-link"
    assert receipt["summary"] == "Opened in your default browser."
    assert lc.recorder.calls == [([OPEN, "-u", "https://example.com/a?b=1"], detail["identity"]["root"])]


def test_open_directory_runs_open_with_double_dash(lc, tmp_path):
    key, detail = _session(lc)
    folder = tmp_path / "abs-folder"
    folder.mkdir()
    receipt = _finished(lc, _open(lc, key, detail, "path", str(folder)).json()["operation_id"])
    assert receipt["summary"] == "Opened in Finder."
    assert lc.recorder.calls[-1][0] == [OPEN, "--", str(folder)]


def test_open_relative_file_reveals_it_in_finder(lc):
    key, detail = _session(lc)
    receipt = _finished(lc, _open(lc, key, detail, "path", "web/backend/app.py:12").json()["operation_id"])
    assert receipt["summary"] == "Shown in Finder."
    expected = os.path.join(detail["identity"]["root"], "web", "backend", "app.py")
    assert lc.recorder.calls[-1][0] == [OPEN, "-R", "--", expected]


def test_open_reveals_a_package_like_directory_instead_of_opening_it(lc):
    key, detail = _session(lc)
    app_dir = Path(detail["identity"]["root"]) / "web" / "Tool.app"
    (app_dir / "Contents").mkdir(parents=True)
    receipt = _finished(lc, _open(lc, key, detail, "path", "web/Tool.app").json()["operation_id"])
    assert receipt["summary"] == "Shown in Finder."
    assert lc.recorder.calls[-1][0] == [OPEN, "-R", "--", str(app_dir)]


def test_open_home_folder_path(lc):
    key, detail = _session(lc)
    home = Path(os.environ["HOME"])
    (home / "Projects").mkdir(parents=True, exist_ok=True)
    _finished(lc, _open(lc, key, detail, "path", "~/Projects").json()["operation_id"])
    assert lc.recorder.calls[-1][0] == [OPEN, "--", str(home / "Projects")]


@pytest.mark.parametrize("target", ["file:///etc/passwd", "javascript:alert(1)", "vscode://file/etc/hosts",
                                    "ftp://example.com", "HTTPS://EXAMPLE.COM", "https://ex ample.com",
                                    "https://example.com/\x1b[0m", "/etc/hosts",
                                    "https://", "http:/example.com",
                                    "https://e.com/" + "a" * (links.TARGET_MAX_CHARS + 1)])
def test_open_refuses_non_http_urls(lc, target):
    key, detail = _session(lc)
    response = _open(lc, key, detail, "url", target)
    assert response.status_code == 422 and response.json()["code"] == "link_refused"
    assert response.json()["detail"]
    assert lc.recorder.calls == []


def test_open_refuses_a_missing_path_and_url_text_as_a_path(lc):
    key, detail = _session(lc)
    for target in ("web/backend/nope.py", "and/or", "https://example.com/a", "README.md",
                   "web/" + "x" * links.CANDIDATE_MAX_CHARS):
        response = _open(lc, key, detail, "path", target)
        assert response.status_code == 422 and response.json()["code"] == "link_refused", target
    assert "No file or folder named web/backend/nope.py" in _open(
        lc, key, detail, "path", "web/backend/nope.py").json()["detail"]
    assert _open(lc, key, detail, "path", "web/" + "x" * links.CANDIDATE_MAX_CHARS).json()["detail"] == (
        "That path is too long to open.")
    assert lc.recorder.calls == []


def test_open_refuses_leading_dash_targets(lc, tmp_path):
    key, detail = _session(lc)
    (Path(detail["identity"]["root"]) / "-R").mkdir()       # exists, still refused
    for kind, target in (("path", "-R"), ("path", "-a/x"), ("url", "-https://example.com"),
                         ("url", "--args")):
        response = _open(lc, key, detail, kind, target)
        assert response.status_code == 422 and response.json()["code"] == "link_refused", target
    assert lc.recorder.calls == []


@pytest.mark.parametrize("kind,target", [
    ("url", "-a https://example.com"), ("url", "--help"), ("path", "-R"), ("path", "--"),
    ("url", "https://example.com/a b"), ("url", "https://example.com/\n"),
    ("path", "web/backend/app.py\x00"), ("path", "web/backend/app.py\n"),
])
def test_open_refuses_option_like_and_control_character_targets(lc, kind, target):
    key, detail = _session(lc)
    response = _open(lc, key, detail, kind, target)
    assert (response.status_code, response.json()["code"]) == (422, "link_refused")
    assert lc.recorder.calls == []


def test_open_re_resolves_at_click_time(lc):
    """D3: a confirmation from the check route is not a licence; the click re-resolves."""
    key, detail = _session(lc)
    assert _check(lc, key, ["web/backend/app.py"]).json()["results"]["web/backend/app.py"] == "file"
    (Path(detail["identity"]["root"]) / "web" / "backend" / "app.py").unlink()
    response = _open(lc, key, detail, "path", "web/backend/app.py")
    assert response.status_code == 422 and response.json()["code"] == "link_refused"
    assert lc.recorder.calls == []


def test_open_is_refused_when_mutations_are_disabled(checkout, tmp_path):
    app, _root, recorder = _app(checkout, tmp_path, mutations="0")
    with TestClient(app, base_url=LOCAL) as client:
        key, detail = _session(client)
        response = _open(client, key, detail, "url", "https://example.com")
        assert (response.status_code, response.json()["code"]) == (409, "mutations_disabled")
    assert recorder.calls == []


def test_open_refuses_another_server_instance(lc):
    key, detail = _session(lc)
    response = _open(lc, key, detail, "url", "https://example.com", expected_server_instance="not-this-one")
    assert response.status_code == 409 and response.json()["code"] == "request_id_conflict"
    assert lc.recorder.calls == []


def test_open_accepts_the_current_server_instance(lc):
    """The frontend sends the instance it last saw on /api/fleet, like every other action."""
    key, detail = _session(lc)
    instance = lc.get("/api/fleet").json()["server_instance"]
    response = _open(lc, key, detail, "url", "https://example.com", expected_server_instance=instance)
    assert response.status_code == 200
    _finished(lc, response.json()["operation_id"])
    assert lc.recorder.calls == [([OPEN, "-u", "https://example.com"], detail["identity"]["root"])]


def test_both_link_routes_refuse_a_non_loopback_host_before_reconcile(lc):
    """403, never the reconcile middleware's 409 or a stored receipt: the guard runs first."""
    key, detail = _session(lc)
    evil = {"host": "evil.example"}
    check = lc.post("/api/sessions/%s/links/check" % key, headers=evil, json={"candidates": ["web/backend/app.py"]})
    assert (check.status_code, check.json()["code"]) == (403, "forbidden_host")
    url = "/api/sessions/%s/actions/open-link" % key
    body = {"request_id": rid(), "revision": detail["revision"], "kind": "url", "target": "https://example.com"}
    first = lc.post(url, json=body)                                    # loopback: accepted
    _finished(lc, first.json()["operation_id"])
    replay = lc.post(url, headers=evil, json=body)                     # would be a stored receipt
    mismatch = lc.post(url, headers=evil, json={**body, "request_id": rid(),
                                                "expected_server_instance": "another-server"})  # would be 409
    assert (replay.status_code, replay.json()["code"]) == (403, "forbidden_host")
    assert (mismatch.status_code, mismatch.json()["code"]) == (403, "forbidden_host")
    assert len(lc.recorder.calls) == 1


def test_open_duplicate_request_id_opens_once(lc):
    key, detail = _session(lc)
    body = {"request_id": rid(), "revision": detail["revision"], "kind": "url", "target": "https://example.com"}
    first = lc.post("/api/sessions/%s/actions/open-link" % key, json=body)
    second = lc.post("/api/sessions/%s/actions/open-link" % key, json=body)
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["operation_id"] == second.json()["operation_id"] and second.json()["duplicate"] is True
    _finished(lc, first.json()["operation_id"])
    assert len(lc.recorder.calls) == 1


def test_open_refuses_unknown_session_future_revision_and_extra_fields(lc):
    key, detail = _session(lc)
    unknown = _open(lc, "s-deadbeefdeadbeef", detail, "url", "https://example.com")
    assert unknown.status_code == 404 and unknown.json()["code"] == "unknown_session"
    future = _open(lc, key, {"revision": detail["revision"] + 10_000}, "url", "https://example.com")
    assert future.status_code == 409 and future.json()["code"] == "stale_revision"
    for extra in ({"cwd": "/"}, {"argv": ["/bin/sh"]}, {"root": "/"}):
        assert _open(lc, key, detail, "path", "web/backend/app.py", **extra).status_code == 422
    assert _open(lc, key, detail, "file", "/etc/hosts").status_code == 422
    assert lc.recorder.calls == []


def test_open_failure_is_reported_in_plain_english(lc):
    key, detail = _session(lc)
    lc.recorder.rc, lc.recorder.err = 1, "LSOpenURLsWithRole() failed with error -10814.\n"
    receipt = _finished(lc, _open(lc, key, detail, "url", "https://example.com").json()["operation_id"])
    assert receipt["state"] == "exited" and receipt["rc"] == 1
    assert receipt["summary"] == "It could not be opened (rc 1): LSOpenURLsWithRole() failed with error -10814."
    assert receipt["components"]["delivered"] is False
