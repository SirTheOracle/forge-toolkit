"""Routes, containment, static mounting, and the no-subprocess-on-read invariant."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from forge_web.app import create_app

RID = "11111111-1111-4111-a111-111111111111"


@pytest.fixture
def client(checkout, tmp_path):
    root = tmp_path / "proj"
    (root / ".dev" / "proposals").mkdir(parents=True)
    (root / ".dev" / "attention" / "payloads").mkdir(parents=True)
    (root / ".dev" / "forge-context.forge-x.yml").write_text(
        "active_pipeline: slug\nlast_stage_completed: coding\nlast_stage_status: done\n"
        "next_stage: qa\nupdated_at: \"2026-09-14T10:00:00Z\"\nnotes: []\n"
    )
    (root / ".dev" / "forge-status.forge-x.md").write_text("# status\n")
    checkout.set_sessions([("forge-x", str(root), "$4", "1700000000")])
    with TestClient(create_app(checkout.cfg())) as test_client:
        test_client.forge_root = root                        # type: ignore[attr-defined]
        yield test_client


def wait_for_session(client):
    for _ in range(80):
        fleet = client.get("/api/fleet").json()
        if fleet["sessions"]:
            return fleet
        import time

        time.sleep(0.1)
    raise AssertionError("the collector never published a session")


def test_fleet_renders_the_session_with_its_physical_identity(client):
    fleet = wait_for_session(client)
    identity = fleet["sessions"][0]["identity"]
    assert identity["name"] == "forge-x"
    assert identity["session_id"] == "$4"
    assert fleet["revision"] >= 1
    assert fleet["server_instance"]


# T-WEB-DISMISS-API
def test_web_dismiss_api_subprocess_archives_and_refresh_drops_card(client, checkout):
    import time
    root = client.forge_root
    ask = {"schema":"cc-attention/1","event":"ask","ask_id":"ask-readonly","session":None,
           "root":str(root),"emitted_at":"2026-09-14T10:00:00Z","mode":"session-scope",
           "question_sha256":"a"*64,"question_text":"settled","question_snippet":"settled"}
    (root/".dev/attention/ask-readonly.json").write_text(json.dumps(ask))
    client.post("/api/refresh")
    fleet = wait_for_session(client); key=fleet["sessions"][0]["identity"]["key"]
    import time
    for _ in range(40):
        detail=client.get("/api/sessions/%s"%key).json()
        if detail["asks"]: break
        time.sleep(.05)
    import shutil
    from pathlib import Path
    repository=Path(__file__).resolve().parents[3]
    forge=checkout.root/"bin/forge"; shutil.copyfile(repository/"bin/forge",forge); forge.chmod(0o755)
    (checkout.root/"lib").mkdir(exist_ok=True)
    shutil.copyfile(repository/"lib/forge_ask.py",checkout.root/"lib/forge_ask.py")
    response=client.post("/api/sessions/%s/actions/dismiss"%key,json={
        "revision":detail["revision"],"request_id":RID,"ask_key":detail["asks"][0]["object_key"]})
    assert response.status_code==200
    for _ in range(40):
        receipt=client.get("/api/operations/%s"%response.json()["operation_id"]).json()
        if receipt["state"]=="exited": break
        time.sleep(.05)
    archived=json.loads((root/".dev/attention/archive/ask-readonly.json").read_text())
    assert archived["closed"]["via"]=="app_dismiss" and archived["closed"]["request_id"]==RID
    assert archived["closed"]["ask_session"] is None and archived["closed"]["actor"]["session"]=="forge-x"
    client.post("/api/refresh")
    for _ in range(40):
        refreshed=client.get("/api/sessions/%s"%key).json()
        if not any(row["ask_id"]=="ask-readonly" for row in refreshed["asks"]): break
        time.sleep(.05)
    assert not any(row["ask_id"]=="ask-readonly" for row in refreshed["asks"])


# T-WEB-DISMISS-RACE
def test_web_dismiss_race_refuses_a_moved_ask_before_launch(client, checkout):
    import time
    root=client.forge_root; attention=root/".dev/attention"
    ask={"schema":"cc-attention/1","event":"ask","ask_id":"ask-race","session":"forge-x",
         "root":str(root),"emitted_at":"2026-09-14T10:00:00Z","mode":"session-scope",
         "question_sha256":"b"*64,"question_text":"race","question_snippet":"race"}
    path=attention/"ask-race.json"; path.write_text(json.dumps(ask)); client.post("/api/refresh")
    fleet=wait_for_session(client); key=fleet["sessions"][0]["identity"]["key"]
    for _ in range(40):
        detail=client.get("/api/sessions/%s"%key).json()
        rows=[row for row in detail["asks"] if row["ask_id"]=="ask-race"]
        if rows: break
        time.sleep(.05)
    archive=attention/"archive"/path.name; archive.parent.mkdir(exist_ok=True); path.replace(archive)
    before=len(checkout.calls())
    response=client.post("/api/sessions/%s/actions/dismiss"%key,json={
      "revision":detail["revision"],"request_id":RID,"ask_key":rows[0]["object_key"]})
    assert response.status_code==200; operation=response.json()["operation_id"]
    for _ in range(40):
        receipt=client.get("/api/operations/%s"%operation).json()
        if receipt["state"]=="refused": break
        time.sleep(.05)
    assert receipt["state"]=="refused" and "changed between display and launch" in receipt["summary"]
    assert not any(call[1:3]==["asks","dismiss"] for call in checkout.calls()[before:])


def test_the_session_detail_route_resolves_by_handle_only(client):
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    assert client.get("/api/sessions/%s" % key).status_code == 200
    # A path, a name, or a guessed key are all simply unknown.
    for bogus in ("forge-x", "s-deadbeef", "%2e%2e%2f"):
        assert client.get("/api/sessions/%s" % bogus).status_code in (404, 422)


def test_read_handlers_never_spawn_a_subprocess(client, checkout):
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    before = len(checkout.calls())
    for _ in range(5):
        client.get("/api/fleet")
        client.get("/api/sessions/%s" % key)
    assert len(checkout.calls()) == before, (
        "a GET must return the cached projection; only the COLLECTOR runs `forge board --json`"
    )


def test_the_dormant_sessions_read_never_spawns_a_subprocess(checkout, tmp_path, monkeypatch):
    """cc-start-session-picker: a POSITIVE case. The default TestClient Host is refused by the
    project routes' loopback guard, which would make a zero-call assertion pass vacuously, so this
    uses an allowed Host and proves the listing answered with the real row FIRST. Two guards: no
    stubbed CLI call, and no subprocess.Popen whose stack passes through project_api.py or
    dormant.py (stack-scoped, so the collector threads' own children cannot make it flaky)."""
    import os
    import subprocess
    import time
    import traceback

    flagged: list[tuple] = []
    real_popen = subprocess.Popen

    class Spy(real_popen):                                     # type: ignore[misc, valid-type]
        def __init__(self, *args, **kwargs):
            if any(os.path.basename(frame.filename) in ("project_api.py", "dormant.py")
                   for frame in traceback.extract_stack()):
                flagged.append(args)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", Spy)

    from launch_fixtures import git, git_project

    base = tmp_path.resolve()
    repo = git_project(base / "alpha")
    wt = repo / ".forge-worktrees" / "alpha-s1"
    wt.parent.mkdir(parents=True)
    git("worktree", "add", "-q", "-b", "forge/s1", str(wt), cwd=repo)
    with TestClient(create_app(checkout.cfg()), base_url="http://127.0.0.1:8765") as client:
        for _ in range(80):
            if client.get("/api/fleet").json()["projects"]["state"] == "ok":
                break
            time.sleep(0.1)
        project = client.post("/api/projects", json={"name": "alpha", "directory": str(repo)}).json()
        path = "/api/projects/%s/dormant-sessions" % project["id"]
        for _ in range(80):
            body = client.get(path).json()
            if body["state"] == "ok":
                break
            time.sleep(0.1)
        assert body["state"] == "ok" and [(i["name"], i["status"]) for i in body["items"]] == [("s1", "dormant")]
        quiet = lambda: [c for c in checkout.calls() if c[1:2] not in (["board"], ["web-contract-version"])]  # noqa: E731
        before = quiet()
        for _ in range(5):
            response = client.get(path)
            assert response.status_code == 200 and response.json()["items"][0]["name"] == "s1"
        assert quiet() == before, "the dormant-sessions GET reads files only; it never runs a child"
    assert flagged == [], "the listing route started a child process"


def test_the_fleet_carries_projects_and_no_spawn_roots(client):
    fleet = wait_for_session(client)
    assert "spawn_roots" not in fleet
    assert set(fleet["projects"]) == {"state", "detail", "items", "unassigned", "unassigned_tests"}
    assert fleet["projects"]["unassigned_tests"] == []
    # The fixture root is not a git repository: the session is listed, unassigned, with no
    # suggestion (C10), and the zero-session seed still wrote the file.
    assert fleet["projects"]["state"] == "ok"
    assert fleet["projects"]["unassigned"] == [{"session_key": fleet["sessions"][0]["identity"]["key"],
                                               "in_git": False, "suggested_name": None,
                                               "suggested_directory": None}]


def test_spawn_duplicate_retry_reconciles_with_project_body(checkout, tmp_path):
    """The unchanged reconcile middleware (app.py) against the NEW spawn body: no `name`."""
    import os
    import time

    from launch_fixtures import git_project, install_launch_stub

    install_launch_stub(checkout)
    repo = git_project(tmp_path.resolve() / "alpha")
    other = git_project(tmp_path.resolve() / "beta")
    with TestClient(create_app(checkout.cfg()), base_url="http://127.0.0.1:8765") as client:
        for _ in range(80):
            if client.get("/api/fleet").json()["projects"]["state"] == "ok":
                break
            time.sleep(0.1)
        project = client.post("/api/projects", json={"name": "alpha", "directory": str(repo)}).json()
        decoy = client.post("/api/projects", json={"name": "beta", "directory": str(other)}).json()
        fleet = client.get("/api/fleet").json()
        body = {"project_id": project["id"], "request_id": RID,
                "expected_server_instance": fleet["server_instance"], "revision": fleet["revision"]}
        first = client.post("/api/spawn", json=body).json()
        second = client.post("/api/spawn", json=body).json()
        assert second["operation_id"] == first["operation_id"] and second["duplicate"] is True
        for _ in range(100):
            done = client.get("/api/operations/" + first["operation_id"]).json()
            if done["state"] not in ("queued", "running"):
                break
            time.sleep(0.1)
        assert done["components"]["spawn_result"] == "spawned"
        conflict = client.post("/api/spawn", json={**body, "project_id": decoy["id"]})
        assert (conflict.status_code, conflict.json()["code"]) == (409, "request_id_conflict")
        explicit = client.post("/api/spawn", json={**body, "name": None}).json()
        assert explicit["operation_id"] == first["operation_id"] and explicit["duplicate"] is True
    children = [c for c in checkout.calls() if c[1] in ("worktree", "spawn")]
    assert sum("--print-path" in c for c in children) == 1 and sum(c[1] == "spawn" for c in children) == 1
    assert os.path.isdir(done["components"]["launch_root"])


def test_the_collector_runs_board_and_nothing_else(client, checkout):
    wait_for_session(client)
    client.post("/api/refresh")
    import time

    time.sleep(1.0)
    verbs = {tuple(call[:3]) for call in checkout.calls()}
    for call in verbs:
        assert call[1] in ("board", "web-contract-version"), (
            "the collector called %r; it may only run `forge board --json`" % (call,)
        )


def test_the_fleet_card_carries_the_same_status_as_the_session_page(client):
    """The list and the page read ONE state; a watcher board row is an alert, not a status."""
    fleet = wait_for_session(client)
    card = fleet["sessions"][0]
    summary = client.get("/api/sessions/%s" % card["identity"]["key"]).json()["orchestrator"]["summary"]
    assert card["status"] == summary["state"]
    assert card["status_text"] == summary["activity"]
    assert card["awaiting_count"] == len(summary["awaiting_owner"])


def test_a_source_must_be_server_registered(client):
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    detail = client.get("/api/sessions/%s" % key).json()
    registered = detail["sources"][0]["key"]
    assert client.get("/api/sessions/%s/sources/%s" % (key, registered)).status_code == 200
    assert client.get("/api/sessions/%s/sources/%s" % (key, "made-up")).status_code == 404


def test_a_symlinked_source_escaping_dev_is_refused(client, tmp_path):
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    secret = tmp_path / "secret"
    secret.write_text("not yours")
    status_path = client.forge_root / ".dev" / "forge-status.forge-x.md"
    status_path.unlink()
    status_path.symlink_to(secret)
    detail = client.get("/api/sessions/%s" % key).json()
    status_key = next(s["key"] for s in detail["sources"] if s["key"].endswith(":status"))
    response = client.get("/api/sessions/%s/sources/%s" % (key, status_key))
    assert response.status_code == 422
    assert "after symlink resolution" in response.json()["detail"]


def test_a_source_is_served_as_text_never_html(client):
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    detail = client.get("/api/sessions/%s" % key).json()
    source_key = next(s["key"] for s in detail["sources"] if s["key"].endswith(":status"))
    response = client.get("/api/sessions/%s/sources/%s" % (key, source_key))
    assert response.headers["content-type"].startswith("text/plain")


def test_static_assets_do_not_shadow_the_api(checkout):
    dist = checkout.root / "web" / "frontend" / "dist"
    (dist / "index.html").write_text("<!doctype html><title>app</title>")
    with TestClient(create_app(checkout.cfg())) as client:
        assert client.get("/api/fleet").status_code == 200
        assert client.get("/api/fleet").headers["content-type"].startswith("application/json")
        assert "<title>app</title>" in client.get("/").text


def test_a_duplicate_post_returns_the_same_receipt(client):
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    body = {"request_id": RID, "revision": fleet["revision"], "text": "hello"}
    first = client.post("/api/sessions/%s/actions/message" % key, json=body)
    second = client.post("/api/sessions/%s/actions/message" % key, json=body)
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["operation_id"] == second.json()["operation_id"]
    assert second.json()["duplicate"] is True


def test_the_same_id_with_a_different_body_is_a_conflict(client):
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    base = {"request_id": RID, "revision": fleet["revision"]}
    client.post("/api/sessions/%s/actions/message" % key, json={**base, "text": "one"})
    conflict = client.post("/api/sessions/%s/actions/message" % key, json={**base, "text": "two"})
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "request_id_conflict"


def test_a_revision_from_the_future_is_refused(client):
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    response = client.post(
        "/api/sessions/%s/actions/message" % key,
        json={"request_id": RID, "revision": fleet["revision"] + 10_000, "text": "hi"},
    )
    assert response.status_code == 409 and response.json()["code"] == "stale_revision"


def test_an_unknown_operation_is_unknown_not_a_404(client):
    body = client.get("/api/operations/some-instance:000042").json()
    assert body["state"] == "unknown"


def test_the_lifespan_stops_the_collector(checkout):
    app = create_app(checkout.cfg())
    with TestClient(app):
        pass
    assert app.state.collector._tasks == []


def test_a_malformed_body_is_rejected_before_any_resolution(client):
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    for body in (
        {"request_id": "not-a-uuid", "revision": 1, "text": "x"},
        {"request_id": RID, "revision": 1},                          # missing text
        {"request_id": RID, "revision": 1, "text": "x", "cwd": "/"},  # extra="forbid"
    ):
        assert client.post("/api/sessions/%s/actions/message" % key,
                           data=json.dumps(body)).status_code == 422


NAME_RULE = ("Name can use letters, digits, - and _ only (no spaces or dots), up to 64 characters, "
             "and can't start with -.")


def test_a_spaced_spawn_name_is_refused_with_one_readable_sentence(client):
    """cc-start-name-error: 'My Project - Headless' used to come back as FastAPI's default
    {"detail": [...]} list, which the UI printed as 'undefined: [object Object]'."""
    fleet = wait_for_session(client)
    response = client.post("/api/spawn", json={
        "request_id": RID, "revision": fleet["revision"],
        "expected_server_instance": fleet["server_instance"],
        "project_id": "p-" + "a" * 12, "name": "My Project - Headless"})
    assert response.status_code == 422
    body = response.json()
    assert set(body) == {"code", "detail", "revision", "current_object_key", "end_preview"}
    assert body["code"] == "invalid_request"
    assert isinstance(body["detail"], str)
    assert body["detail"] == NAME_RULE
    assert "My Project - Headless" not in body["detail"]


def test_every_route_refuses_a_malformed_body_in_the_problem_envelope(client):
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    for body in (
        {"request_id": "not-a-uuid", "revision": 1, "text": "x"},
        {"request_id": RID, "revision": 1},                          # missing text
        {"request_id": RID, "revision": 1, "text": "x", "cwd": "/"},  # extra="forbid"
    ):
        response = client.post("/api/sessions/%s/actions/message" % key, data=json.dumps(body))
        assert response.status_code == 422
        problem = response.json()
        assert problem["code"] == "invalid_request"
        assert isinstance(problem["detail"], str) and problem["detail"]
        assert "{" not in problem["detail"] and "[" not in problem["detail"], problem["detail"]
    missing = client.post("/api/sessions/%s/actions/message" % key,
                          json={"request_id": RID, "revision": 1}).json()
    assert missing["detail"] == "text: Field required"


def test_the_detail_carries_an_orchestrator_view(client):
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    body = client.get("/api/sessions/%s" % key).json()
    assert body["orchestrator"]["summary"]["state"] in (
        "queued", "working", "waiting_owner", "waiting_terminal", "idle", "unknown")


def test_the_transcript_route_is_read_only_and_paged(client, checkout):
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    before = len(checkout.calls())
    response = client.get("/api/sessions/%s/transcript" % key)
    assert response.status_code == 200
    assert set(response.json()) == {"messages", "has_older", "older_cursor", "coverage",
                                    "coverage_note", "transcript_revision"}
    assert len(checkout.calls()) == before


def _perm_record(root, *, name="forge-x", sid="$4", created="1700000000",
                 options=("Yes",), question_count=1, multi_select=False, tool_name="AskUserQuestion",
                 pane_index="0"):
    import datetime

    now = datetime.datetime.now(datetime.timezone.utc)
    return {
        "schema": "cc-attention/1", "event": "permissionrequest", "variant": "permission",
        "session": name, "root": str(root), "pane_index": pane_index, "role": "orchestrator",
        "emitted_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "emitted_at_precise": now.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
        "state": "needs-input", "tool_name": tool_name, "command": "", "command_hash": "00000000",
        "question_snippet": "Pick?", "question_options": list(options),
        "question_count": question_count, "multi_select": multi_select,
        "session_id": sid, "session_created": created,
    }


def _stamped_record(root, *, name="forge-x", sid="$4", created="1700000000", **extra):
    """A stop/prompt record with exact tmux identity, stamped at the current instant."""
    import datetime

    now = datetime.datetime.now(datetime.timezone.utc)
    rec = {"schema": "cc-attention/1", "session": name, "root": str(root), "pane_index": "0",
          "emitted_at": now.strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
          "session_id": sid, "session_created": created}
    rec.update(extra)
    return rec


def _await_answerable(client, key):
    import time

    for _ in range(80):
        detail = client.get("/api/sessions/%s" % key).json()
        entries = [a for a in ((detail.get("orchestrator") or {}).get("summary") or {}).get("awaiting_owner", [])
                  if a["kind"] == "terminal" and a.get("answerable")]
        if entries:
            return detail, entries[0]
        time.sleep(0.05)
    raise AssertionError("the dialog never became answerable")


def _await_exited(client, operation_id):
    import time

    for _ in range(80):
        receipt = client.get("/api/operations/%s" % operation_id).json()
        if receipt["state"] not in ("queued", "running"):
            return receipt
        time.sleep(0.05)
    raise AssertionError("the operation never finished")


def test_answer_terminal_sends_the_option_digit(client, checkout):
    root = client.forge_root
    (root / ".dev/attention/perm.forge-x.0000000a.json").write_text(json.dumps(_perm_record(root)))
    client.post("/api/refresh")
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    detail, entry = _await_answerable(client, key)
    checkout.set_screen(["  1. Yes"])
    response = client.post("/api/sessions/%s/actions/answer-terminal" % key, json={
        "revision": detail["revision"], "request_id": RID,
        "dialog_id": entry["dialog_id"], "option_index": 1})
    assert response.status_code == 200
    receipt = _await_exited(client, response.json()["operation_id"])
    assert receipt["state"] == "exited" and receipt["rc"] == 0
    assert "Option sent" in receipt["summary"]


def test_answer_terminal_refuses_an_out_of_range_option(client):
    root = client.forge_root
    (root / ".dev/attention/perm.forge-x.0000000a.json").write_text(json.dumps(_perm_record(root)))
    client.post("/api/refresh")
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    detail, entry = _await_answerable(client, key)
    response = client.post("/api/sessions/%s/actions/answer-terminal" % key, json={
        "revision": detail["revision"], "request_id": RID,
        "dialog_id": entry["dialog_id"], "option_index": 2})
    assert response.status_code == 422 and response.json()["code"] == "not_actionable"


def test_answer_terminal_refuses_when_the_option_is_not_on_screen(client, checkout):
    # Finding 1c: the screen check fails CLOSED when the chosen option never shows up — the
    # fixture's default (empty) capture, here left unset, must refuse rather than send.
    root = client.forge_root
    (root / ".dev/attention/perm.forge-x.0000000a.json").write_text(json.dumps(_perm_record(root)))
    client.post("/api/refresh")
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    detail, entry = _await_answerable(client, key)
    response = client.post("/api/sessions/%s/actions/answer-terminal" % key, json={
        "revision": detail["revision"], "request_id": RID,
        "dialog_id": entry["dialog_id"], "option_index": 1})
    assert response.status_code == 200
    receipt = _await_exited(client, response.json()["operation_id"])
    assert receipt["state"] == "refused" and "not visible" in receipt["summary"]


def test_answer_terminal_sends_the_digit_with_a_wrapped_truncated_label(client, checkout):
    # A 60-char-clipped label, re-wrapped by a narrow terminal: only a short prefix must match.
    root = client.forge_root
    long_option = "This option label is long enough that the server clips it at sixty chars"
    (root / ".dev/attention/perm.forge-x.0000000a.json").write_text(
        json.dumps(_perm_record(root, options=(long_option,))))
    client.post("/api/refresh")
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    detail, entry = _await_answerable(client, key)
    clipped = long_option[:60]
    checkout.set_screen(["  1. %s" % clipped[:30], clipped[30:]])
    response = client.post("/api/sessions/%s/actions/answer-terminal" % key, json={
        "revision": detail["revision"], "request_id": RID,
        "dialog_id": entry["dialog_id"], "option_index": 1})
    assert response.status_code == 200
    receipt = _await_exited(client, response.json()["operation_id"])
    assert receipt["state"] == "exited" and receipt["rc"] == 0


def test_answer_terminal_refuses_an_unknown_dialog_id(client):
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    detail = client.get("/api/sessions/%s" % key).json()
    response = client.post("/api/sessions/%s/actions/answer-terminal" % key, json={
        "revision": detail["revision"], "request_id": RID,
        "dialog_id": "o-" + "0" * 32, "option_index": 1})
    assert response.status_code == 404 and response.json()["code"] == "unknown_object"


def test_answer_terminal_refuses_a_dialog_replaced_before_launch(client, checkout):
    root = client.forge_root
    (root / ".dev/attention/perm.forge-x.0000000a.json").write_text(json.dumps(_perm_record(root)))
    client.post("/api/refresh")
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    detail, entry = _await_answerable(client, key)
    # A new question overwrites the live dialog before this action's lock-time revalidation runs.
    # Its option IS on screen (the screen check is a separate, earlier gate; this exercises the
    # object-version mismatch specifically, not finding 1c).
    (root / ".dev/attention/perm.forge-x.0000000a.json").write_text(
        json.dumps(_perm_record(root, options=("No",))))
    checkout.set_screen(["  1. No"])
    response = client.post("/api/sessions/%s/actions/answer-terminal" % key, json={
        "revision": detail["revision"], "request_id": RID,
        "dialog_id": entry["dialog_id"], "option_index": 1})
    assert response.status_code == 200
    receipt = _await_exited(client, response.json()["operation_id"])
    assert receipt["state"] == "refused" and "changed between display and launch" in receipt["summary"]


def test_answer_terminal_refuses_when_the_record_is_gone_before_launch(client):
    root = client.forge_root
    path = root / ".dev/attention/perm.forge-x.0000000a.json"
    path.write_text(json.dumps(_perm_record(root)))
    client.post("/api/refresh")
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    detail, entry = _await_answerable(client, key)
    path.unlink()                                      # posttooluse archived it
    response = client.post("/api/sessions/%s/actions/answer-terminal" % key, json={
        "revision": detail["revision"], "request_id": RID,
        "dialog_id": entry["dialog_id"], "option_index": 1})
    assert response.status_code == 200
    receipt = _await_exited(client, response.json()["operation_id"])
    assert receipt["state"] == "refused" and "changed between display and launch" in receipt["summary"]


def test_answer_terminal_refuses_when_a_newer_bash_permission_supersedes(client):
    root = client.forge_root
    (root / ".dev/attention/perm.forge-x.0000000a.json").write_text(json.dumps(_perm_record(root)))
    client.post("/api/refresh")
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    detail, entry = _await_answerable(client, key)
    (root / ".dev/attention/perm.forge-x.0000000b.json").write_text(
        json.dumps(_perm_record(root, tool_name="Bash", options=())))
    response = client.post("/api/sessions/%s/actions/answer-terminal" % key, json={
        "revision": detail["revision"], "request_id": RID,
        "dialog_id": entry["dialog_id"], "option_index": 1})
    assert response.status_code == 200
    receipt = _await_exited(client, response.json()["operation_id"])
    assert receipt["state"] == "refused" and "changed between display and launch" in receipt["summary"]


def test_answer_terminal_refuses_a_dialog_a_later_stop_closed(client):
    root = client.forge_root
    (root / ".dev/attention/perm.forge-x.0000000a.json").write_text(json.dumps(_perm_record(root)))
    client.post("/api/refresh")
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    detail, entry = _await_answerable(client, key)
    (root / ".dev/attention/stop.forge-x.json").write_text(json.dumps(_stamped_record(root)))
    response = client.post("/api/sessions/%s/actions/answer-terminal" % key, json={
        "revision": detail["revision"], "request_id": RID,
        "dialog_id": entry["dialog_id"], "option_index": 1})
    assert response.status_code == 200
    receipt = _await_exited(client, response.json()["operation_id"])
    assert receipt["state"] == "refused" and "changed between display and launch" in receipt["summary"]


def test_answer_terminal_refuses_a_dialog_a_completed_turn_closed(client):
    # Finding 1b at the endpoint: an Esc-interrupted dialog is also closed by the turn that
    # follows it completing, read cheaply off `turns/current` (no Stop record at all here).
    from forge_web.orchestrator import inc_key

    root = client.forge_root
    (root / ".dev/attention/perm.forge-x.0000000a.json").write_text(json.dumps(_perm_record(root)))
    client.post("/api/refresh")
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    detail, entry = _await_answerable(client, key)
    turns = root / ".dev/attention/turns"
    turns.mkdir(parents=True, exist_ok=True)
    name, sid, created = "forge-x", "$4", "1700000000"
    now = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    key_hash = inc_key(str(root), name, sid, created)
    (turns / ("current.%s.json" % key_hash)).write_text(json.dumps({
        "schema": "cc-orchestrator-current/1", "kind": "orchestrator-current", "root": str(root),
        "session": name, "session_id": sid, "session_created": created, "capture_id": "c1",
        "state": "complete", "updated_at": stamp, "recent": [{"capture_id": "c1", "turn_id": None}],
    }))
    response = client.post("/api/sessions/%s/actions/answer-terminal" % key, json={
        "revision": detail["revision"], "request_id": RID,
        "dialog_id": entry["dialog_id"], "option_index": 1})
    assert response.status_code == 200
    receipt = _await_exited(client, response.json()["operation_id"])
    assert receipt["state"] == "refused" and "changed between display and launch" in receipt["summary"]


def test_answer_terminal_refuses_a_dialog_a_newer_prompt_closed(client):
    # Finding 1a at the endpoint: an Esc-interrupted dialog emits no Stop, but the owner's next
    # prompt proves it is gone.
    root = client.forge_root
    (root / ".dev/attention/perm.forge-x.0000000a.json").write_text(json.dumps(_perm_record(root)))
    client.post("/api/refresh")
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    detail, entry = _await_answerable(client, key)
    (root / ".dev/attention/prompt.forge-x.json").write_text(
        json.dumps(_stamped_record(root, event="userpromptsubmit", prompt_snippet="next")))
    response = client.post("/api/sessions/%s/actions/answer-terminal" % key, json={
        "revision": detail["revision"], "request_id": RID,
        "dialog_id": entry["dialog_id"], "option_index": 1})
    assert response.status_code == 200
    receipt = _await_exited(client, response.json()["operation_id"])
    assert receipt["state"] == "refused" and "changed between display and launch" in receipt["summary"]


def test_answer_terminal_ignores_a_worker_pane_record_and_still_sends(client, checkout):
    # A pane_index != 0 permission record shares the same "perm.<session>.*.json" filename
    # prefix; it must never supersede the pane-0 dialog.
    root = client.forge_root
    (root / ".dev/attention/perm.forge-x.0000000a.json").write_text(json.dumps(_perm_record(root)))
    client.post("/api/refresh")
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    detail, entry = _await_answerable(client, key)
    (root / ".dev/attention/perm.forge-x.0000000b.json").write_text(
        json.dumps(_perm_record(root, tool_name="Bash", options=(), pane_index="2")))
    checkout.set_screen(["  1. Yes"])
    response = client.post("/api/sessions/%s/actions/answer-terminal" % key, json={
        "revision": detail["revision"], "request_id": RID,
        "dialog_id": entry["dialog_id"], "option_index": 1})
    assert response.status_code == 200
    receipt = _await_exited(client, response.json()["operation_id"])
    assert receipt["state"] == "exited" and receipt["rc"] == 0


def test_answer_terminal_refuses_a_dialog_id_from_another_session(client, checkout):
    other = client.forge_root.parent / "other-proj"
    (other / ".dev" / "attention" / "payloads").mkdir(parents=True)
    checkout.set_sessions([("forge-x", str(client.forge_root), "$4", "1700000000"),
                           ("forge-y", str(other), "$5", "1700000001")])
    (client.forge_root / ".dev/attention/perm.forge-x.0000000a.json").write_text(
        json.dumps(_perm_record(client.forge_root)))
    client.post("/api/refresh")
    fleet = None
    for _ in range(80):
        fleet = client.get("/api/fleet").json()
        if len(fleet["sessions"]) >= 2:
            break
        import time

        time.sleep(0.05)
    sessions = {s["identity"]["name"]: s["identity"]["key"] for s in fleet["sessions"]}
    detail, entry = _await_answerable(client, sessions["forge-x"])
    response = client.post("/api/sessions/%s/actions/answer-terminal" % sessions["forge-y"], json={
        "revision": client.get("/api/sessions/%s" % sessions["forge-y"]).json()["revision"],
        "request_id": RID, "dialog_id": entry["dialog_id"], "option_index": 1})
    assert response.status_code == 409 and response.json()["code"] == "object_changed"


def test_answer_terminal_refuses_when_mutations_are_disabled(checkout, tmp_path):
    from fastapi.testclient import TestClient

    from forge_web.app import create_app

    root = tmp_path / "proj"
    (root / ".dev" / "proposals").mkdir(parents=True)
    (root / ".dev" / "attention" / "payloads").mkdir(parents=True)
    (root / ".dev/attention/perm.forge-x.0000000a.json").write_text(json.dumps(_perm_record(root)))
    checkout.set_sessions([("forge-x", str(root), "$4", "1700000000")])
    checkout.env["FORGE_WEB_MUTATIONS_ENABLED"] = "0"
    with TestClient(create_app(checkout.cfg())) as test_client:
        fleet = wait_for_session(test_client)
        key = fleet["sessions"][0]["identity"]["key"]
        detail, entry = _await_answerable(test_client, key)
        response = test_client.post("/api/sessions/%s/actions/answer-terminal" % key, json={
            "revision": detail["revision"], "request_id": RID,
            "dialog_id": entry["dialog_id"], "option_index": 1})
        assert (response.status_code, response.json()["code"]) == (409, "mutations_disabled")


def test_answer_terminal_refuses_a_stale_revision(client):
    root = client.forge_root
    (root / ".dev/attention/perm.forge-x.0000000a.json").write_text(json.dumps(_perm_record(root)))
    client.post("/api/refresh")
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    detail, entry = _await_answerable(client, key)
    response = client.post("/api/sessions/%s/actions/answer-terminal" % key, json={
        "revision": detail["revision"] + 10_000, "request_id": RID,
        "dialog_id": entry["dialog_id"], "option_index": 1})
    assert response.status_code == 409 and response.json()["code"] == "stale_revision"


def test_a_non_answerable_terminal_notice_carries_no_dialog_id(client):
    root = client.forge_root
    (root / ".dev/attention/perm.forge-x.0000000a.json").write_text(
        json.dumps(_perm_record(root, question_count=2)))
    client.post("/api/refresh")
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    for _ in range(80):
        detail = client.get("/api/sessions/%s" % key).json()
        entries = (detail.get("orchestrator") or {}).get("summary", {}).get("awaiting_owner", [])
        if entries:
            break
        import time

        time.sleep(0.05)
    (entry,) = entries
    assert entry["answerable"] is False and entry["dialog_id"] is None


def test_transcript_cursor_and_session_errors(client):
    fleet = wait_for_session(client)
    key = fleet["sessions"][0]["identity"]["key"]
    for bad in ("../x", "o-" + "0" * 32):
        r = client.get("/api/sessions/%s/transcript" % key, params={"cursor": bad})
        assert r.status_code == 409 and r.json()["code"] == "cursor_invalid"
    assert client.get("/api/sessions/s-deadbeefdeadbeef/transcript").status_code == 404