"""The FastAPI application: the session routes, one lifespan, one static mount, and the three
project routes installed by project_api.py (GET /api/directories, POST and DELETE
/api/projects).

READ HANDLERS RETURN CACHED PROJECTIONS AND NEVER SPAWN A SUBPROCESS. The collector runs
`forge board --json` and nothing else — never `forge-bridge status`, never `forge-watch
check`. That is asserted by a test with a spawn spy, not just stated here.

STATIC ASSETS MOUNT AFTER THE API ROUTES. FastAPI matches in declaration order, so a mount at
"/" declared first would shadow /api/*. Dev uses the Vite proxy instead and the mount is
simply absent when the dist directory has not been built.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import time
from typing import Any, Callable

from fastapi import Body, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import links, orchestrator, panes, project_api, repo_identity
from .actions import ActionRefused, ActionRunner, Plan
from .end_previews import EndPreviews
from .ack import ack_scope
from .collector import Collector
from .config import Config, load, probe_contract
from .handles import HandleError, HandleTable, ReceiptConflict, ReceiptStore, canonical_body_sha
from .launch import LaunchSpec
from .models import (
    AckRequest,
    AnswerRequest,
    AnswerTerminalRequest,
    ControlRequest,
    ActionEnvelope,
    DismissRequest,
    EndPreview,
    EndRequest,
    FleetSnapshot,
    LinkCheckRequest,
    LinkCheckResponse,
    MessageRequest,
    OpenLinkRequest,
    OperationReceipt,
    ParkRequest,
    Problem,
    ResolveRequest,
    SessionDetailView,
    SpawnRequest,
    TranscriptPage,
)
from .projects import ProjectStore, effective_repo_id, projects_path
from .sampler import BoardSampler

SOURCE_MAX_BYTES = 1 << 20

_STATUS_FOR_CODE = {
    "mutations_disabled": 409,
    "contract_mismatch": 409,
    "object_changed": 409,
    "target_vanished": 409,
    "target_changed": 409,
    "preview_missing": 409,
    "preview_expired": 409,
    "preview_wrong_server": 409,
    "preview_stale": 409,
    "preview_unverifiable": 409,
    "confirmation_mismatch": 409,
    "session_ending": 409,
    "actions_still_running": 409,
    "request_id_conflict": 409,
    "duplicate_unresolved": 409,
    "unknown_object": 404,
    "wrong_object_kind": 404,
    "unknown_session": 404,
    "not_actionable": 422,
    "stale_revision": 409,
    #: An expired / cross-session / recreated-session / prior-process transcript cursor. The
    #: client resets to the newest page (refreshable, not fatal).
    "cursor_invalid": 409,
    #: command-center-project-sessions. POST/DELETE /api/projects map their own statuses in
    #: project_api.py (directory_not_found is 422 there and 404 on the folder browser).
    "unknown_project": 404,
    "project_store_unavailable": 409,
    "forbidden_host": 403,
    #: cc-clickable-links: a link target that fails the scheme allowlist or no longer exists.
    "link_refused": 422,
    #: cc-start-name-error: a body, path or query the request schema refused (FastAPI's
    #: RequestValidationError), in the same envelope as every other refusal.
    "invalid_request": 422,
}

_LOCATIONS = ("body", "query", "path", "header", "cookie")


def _validation_detail(errors) -> str:
    """ONE plain sentence for a request the schema refused, from its first error: the
    validator's own message (pydantic's "Value error, " prefix removed), or "<field>: <msg>"
    for any other kind. Never the submitted input and never a JSON dump."""
    first = next(iter(errors or ()), None)
    if not isinstance(first, dict):
        return "The request was not valid."
    msg = str(first.get("msg") or "is not valid")
    if first.get("type") == "value_error":
        if msg.startswith("Value error, "):
            msg = msg[len("Value error, "):]
        return msg[:1].upper() + msg[1:]
    loc = [str(part) for part in (first.get("loc") or ())]
    if loc and loc[0] in _LOCATIONS:
        loc = loc[1:]
    return "%s: %s" % (".".join(loc) or "request", msg)


def create_app(cfg: Config | None = None) -> FastAPI:
    cfg = cfg or load()
    handles = HandleTable()
    receipts = ReceiptStore()
    sampler = BoardSampler()
    end_previews = EndPreviews(receipts.instance)

    contract = probe_contract(cfg)
    mutations_enabled = cfg.mutations_enabled_at_launch and contract.ok
    mutations_detail = (
        "" if mutations_enabled else
        ("read-only: %s" % (contract.detail if not contract.ok
                            else "the launcher disabled mutations"))
    )

    projects_store = ProjectStore(projects_path())
    collector = Collector(
        cfg, handles=handles, sampler=sampler, server_instance=receipts.instance,
        mutations_enabled=mutations_enabled, mutations_detail=mutations_detail,
        projects=projects_store,
    )

    state: dict[str, Any] = {"contract": contract}

    def mutations_gate() -> tuple[bool, str]:
        if not cfg.mutations_enabled_at_launch:
            return False, "the launcher started this server with mutations disabled"
        if not state["contract"].ok:
            return False, state["contract"].detail
        return True, ""

    runner = ActionRunner(
        cfg, receipts=receipts, sampler=sampler,
        live_identity=collector.live_identity, mutations_enabled=mutations_gate,
    )

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        await collector.start()
        try:
            yield
        finally:
            await collector.stop()

    app = FastAPI(title="Forge control center", lifespan=lifespan, docs_url=None, redoc_url=None)

    def problem(code: str, detail: str, revision: int | None = None,
                current_object_key: str | None = None, end_preview=None) -> JSONResponse:
        return JSONResponse(status_code=_STATUS_FOR_CODE.get(code,400),
            content=Problem(code=code,detail=detail,revision=revision,
                current_object_key=current_object_key,end_preview=end_preview).model_dump(mode='json'))

    @app.exception_handler(ActionRefused)
    async def _refused(_request: Request, exc: ActionRefused) -> JSONResponse:
        return problem(exc.code,exc.detail,current_object_key=exc.current_object_key,end_preview=exc.end_preview)

    @app.exception_handler(HandleError)
    async def _handle(_request: Request, exc: HandleError) -> JSONResponse:
        return problem(exc.code, exc.detail)

    @app.exception_handler(ReceiptConflict)
    async def _conflict(_request: Request, exc: ReceiptConflict) -> JSONResponse:
        return problem("request_id_conflict", exc.detail)

    @app.exception_handler(RequestValidationError)
    async def _invalid(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return problem("invalid_request", _validation_detail(exc.errors()))

    @app.middleware("http")
    async def reconcile_before_resolution(request: Request, call_next):
        if request.method == "POST" and (request.url.path.startswith("/api/sessions/") or request.url.path.startswith("/api/ends/") or request.url.path == "/api/spawn"):
            try:
                body = await request.json()
            except ValueError:
                return await call_next(request)
            if not isinstance(body, dict):
                return await call_next(request)
            expected = body.get("expected_server_instance")
            if expected is not None and expected != receipts.instance:
                return problem("request_id_conflict", "Server restarted; outcome uncertain. This intent was not replayed.")
            action = request.url.path.rsplit("/", 1)[-1]
            owner = request.url.path.split("/")[3] if action != "spawn" else None
            # Defaults must match Pydantic's canonical submitted body.
            body.setdefault("expected_server_instance", None)
            if action == "spawn": body.setdefault("name", None)
            if action == "resolve": body.setdefault("note", "")
            if action == "ack": body.setdefault("slug_key", None)
            reservation = receipts._slots.get(str(body.get("request_id") or ""))
            if reservation is not None:
                if (reservation.action, reservation.session_key, reservation.body_sha) != (action, owner, canonical_body_sha(body)):
                    return problem("request_id_conflict", "request ID was used for a different action, target, or body")
                await reservation.ready.wait()
                if reservation.operation_id:
                    receipt = runner.operation(reservation.operation_id).model_copy(update={"duplicate": True})
                    return JSONResponse(receipt.model_dump(mode="json"))
        return await call_next(request)

    # ── reads ────────────────────────────────────────────────────────────────

    @app.get("/api/fleet", response_model=FleetSnapshot)
    def get_fleet() -> FleetSnapshot:
        return collector.snapshot().fleet

    @app.get("/api/sessions/{key}", response_model=SessionDetailView)
    def get_session(key: str):
        snapshot = collector.snapshot()
        detail = snapshot.details.get(key)
        if detail is None:
            return problem("unknown_session",
                           "no live session for handle %s in revision %d"
                           % (key, snapshot.revision), revision=snapshot.revision)
        return detail

    @app.get("/api/sessions/{key}/transcript", response_model=TranscriptPage)
    def get_transcript(key: str, cursor: str | None = None):
        """Paged, read-only. The client names only a session handle and an opaque cursor handle
        this server issued — never a path, offset or pane."""
        import re as _re
        from .models import HANDLE_RE

        if cursor is not None and not _re.match(HANDLE_RE, cursor):
            return problem("cursor_invalid", "malformed transcript cursor; reload the newest page")
        return collector.transcript(key, cursor)

    @app.get("/api/sessions/{key}/sources/{source_key:path}")
    def get_source(key: str, source_key: str):
        """SERVER-REGISTERED sources only.

        `source_key` is looked up in a map the COLLECTOR built; a client cannot name a path,
        and the realpath containment check is a second line of defence against a symlink that
        appeared under `.dev/` between registration and read.
        """
        import os

        snapshot = collector.snapshot()
        if key not in snapshot.details:
            return problem("unknown_session", "no live session for handle %s" % key)
        path = snapshot.sources.get(source_key)
        if path is None:
            return problem("unknown_object",
                           "source %s is not registered for this snapshot" % source_key)
        root = snapshot.details[key].identity.root
        real = os.path.realpath(path)
        dev = os.path.realpath(os.path.join(root, ".dev"))
        from .readers import contained
        if not source_key.startswith(key + ":") or not contained(root, path):
            return problem("not_actionable",
                           "source resolves outside %s after symlink resolution" % dev)
        from .readers import read_text

        result = read_text(real, cap=SOURCE_MAX_BYTES)
        if result.state != "ok":
            return problem("not_actionable", "%s: %s" % (result.state, result.detail))
        # text/plain, never text/html: the browser must not be handed a source file to
        # execute. The frontend renders it escaped as well.
        return PlainTextResponse(result.text or "", media_type="text/plain; charset=utf-8")

    @app.get("/api/operations/{operation_id}", response_model=OperationReceipt)
    def get_operation(operation_id: str) -> OperationReceipt:
        return runner.operation(operation_id)

    # ── mutations ────────────────────────────────────────────────────────────

    def _session(key: str):
        snapshot = collector.snapshot()
        detail = snapshot.details.get(key)
        if detail is None:
            raise ActionRefused("unknown_session", "no live session for handle %s" % key)
        return snapshot, detail

    def _revision_guard(snapshot, revision: int) -> None:
        """A displayed revision from the FUTURE is a client bug; an older one is normal (the
        operator composed for a while). Only the impossible case is refused."""
        if revision > snapshot.revision:
            raise ActionRefused(
                "stale_revision",
                "the request cites revision %d but this server has only produced %d"
                % (revision, snapshot.revision),
            )

    def _pending_plan(action: str, detail, body, handles_key: str, note_or_reason: str) -> Plan:
        ref = handles.resolve(handles_key, expect_kind="pending")
        identity = detail.identity
        slug = ref.payload["slug"]
        stage = ref.payload["stage"]
        pending_ts = ref.payload["timestamp"]
        if ref.session_key != identity.key:
            raise ActionRefused("object_changed", "pending handle belongs to another session")
        callback_id, callback_sha = ref.payload["callback_id"], ref.payload["callback_sha"]
        if callback_id == "ambiguous":
            raise ActionRefused("object_changed", "callback selection is ambiguous")

        def revalidate() -> tuple[str, str]:
            from .readers import read_log_entries, callback_binding
            entries, clean, result = read_log_entries(identity.root, slug)
            matches = [e for e in entries if str(e.get("timestamp") or "") == pending_ts
                and e.get("session") == identity.name
                and str(e.get("incarnation") or "") == identity.created]
            if not clean or result.state != "ok" or len(matches) != 1:
                return "gone", ""
            entry = matches[0]
            cid, sha = callback_binding(identity.root, slug, entry, identity.name, identity.created, pending_entries=entries)
            version = "%s|%s|%s|%s|%s" % (entry.get("response") is None,
                str(entry.get("parked_at") or ""), str(entry.get("prompt_sha256") or ""), cid, sha)
            return version, HandleTable.compute_key(
                "pending", identity.key, "%s/%s" % (slug, pending_ts), version)

        if action == "park":
            argv = runner.commands.park(
                identity.name, identity.root, identity.session_id, identity.created,
                slug=slug, stage=stage, reason=note_or_reason, pending_ts=pending_ts,
                callback_id=callback_id, callback_sha=callback_sha,
            )
        else:
            argv = runner.commands.resolve(
                identity.name, identity.root, identity.session_id, identity.created,
                slug=slug, stage=stage, note=note_or_reason, pending_ts=pending_ts,
                callback_id=callback_id, callback_sha=callback_sha,
            )
        return Plan(
            action=action, argv=argv, cwd=identity.root, lock_key=identity.key,
            lock_kind="session", session_name=identity.name, session_id=identity.session_id,
            session_created=identity.created, session_root=identity.root, object_ref=ref,
            revalidate_object=revalidate,
        )

    @app.post("/api/sessions/{key}/actions/message", response_model=OperationReceipt)
    async def post_message(key: str, payload: MessageRequest) -> OperationReceipt:
        snapshot, detail = _session(key)
        _revision_guard(snapshot, payload.revision)
        identity = detail.identity

        def factory() -> Plan:
            return Plan(
                action="message",
                argv=runner.commands.message(identity.name, identity.root, identity.session_id,
                                             identity.created, payload.text, None),
                cwd=identity.root, lock_key=identity.key, lock_kind="session",
                session_name=identity.name, session_id=identity.session_id,
                session_created=identity.created, session_root=identity.root,
            )

        return await runner.submit("message", payload.model_dump(), factory, key)

    @app.post("/api/sessions/{key}/actions/answer", response_model=OperationReceipt)
    async def post_answer(key: str, payload: AnswerRequest) -> OperationReceipt:
        snapshot, detail = _session(key)
        _revision_guard(snapshot, payload.revision)
        identity = detail.identity
        ref = handles.resolve(payload.ask_key, expect_kind="ask")
        if ref.session_key != identity.key:
            raise ActionRefused("object_changed", "ask handle belongs to another session")
        card = next((a for a in detail.asks if a.object_key == payload.ask_key), None)
        if card is not None and not card.actionable:
            raise ActionRefused("not_actionable", card.ownership_note)

        def revalidate() -> tuple[str, str]:
            from .readers import read_json

            record = read_json(ref.payload["path"])
            if record.state != "ok" or not isinstance(record.data, dict):
                return "gone", ""
            version = "%s|%s" % (
                str(record.data.get("question_sha256") or ""),
                str(record.data.get("answered_at") or ""),
            )
            return version, HandleTable.compute_key("ask", identity.key,
                                                    ref.natural_id, version)

        def factory() -> Plan:
            return Plan(
                action="answer",
                argv=runner.commands.message(identity.name, identity.root, identity.session_id,
                                             identity.created, payload.text, ref.payload["ask_id"]),
                cwd=identity.root, lock_key=identity.key, lock_kind="session",
                session_name=identity.name, session_id=identity.session_id,
                session_created=identity.created, session_root=identity.root,
                object_ref=ref, answers_ask_id=ref.payload["ask_id"],
                revalidate_object=revalidate,
            )

        return await runner.submit("answer", payload.model_dump(), factory, key)

    @app.post("/api/sessions/{key}/actions/dismiss", response_model=OperationReceipt)
    async def post_dismiss(key: str, payload: DismissRequest) -> OperationReceipt:
        snapshot, detail = _session(key)
        _revision_guard(snapshot, payload.revision)
        identity = detail.identity
        ref = handles.resolve(payload.ask_key, expect_kind="ask")
        if ref.session_key != identity.key:
            raise ActionRefused("object_changed", "ask handle belongs to another session")

        def revalidate() -> tuple[str, str]:
            from .readers import read_json
            record = read_json(ref.payload["path"])
            if record.state != "ok" or not isinstance(record.data, dict):
                return "gone", ""
            version = "%s|%s" % (str(record.data.get("question_sha256") or ""),
                                  str(record.data.get("answered_at") or ""))
            return version, HandleTable.compute_key("ask", identity.key, ref.natural_id, version)

        def factory() -> Plan:
            return Plan(action="dismiss",
                argv=runner.commands.dismiss(identity.root, identity.name, ref.payload["ask_id"],
                                             str(payload.request_id)),
                cwd=identity.root, lock_key=identity.key, lock_kind="session",
                session_name=identity.name, session_id=identity.session_id,
                session_created=identity.created, session_root=identity.root,
                object_ref=ref, revalidate_object=revalidate)
        return await runner.submit("dismiss", payload.model_dump(), factory, key)

    @app.post("/api/sessions/{key}/actions/answer-terminal", response_model=OperationReceipt)
    async def post_answer_terminal(key: str, payload: AnswerTerminalRequest) -> OperationReceipt:
        """Answer a pane-0 AskUserQuestion selector from the Command Center (plan
        cc-terminal-answer-buttons). `dialog_id` is the handle shown on the matching
        `AwaitingOwner`; everything else about WHAT is typed into the pane is resolved
        server-side, under the lock, immediately before launch — the request contributes only
        the validated `option_index`."""
        snapshot, detail = _session(key)
        _revision_guard(snapshot, payload.revision)
        identity = detail.identity
        ref = handles.resolve(payload.dialog_id, expect_kind="terminal_dialog")
        if ref.session_key != identity.key:
            raise ActionRefused("object_changed", "dialog handle belongs to another session")
        awaiting = detail.orchestrator.summary.awaiting_owner if detail.orchestrator else []
        entry = next((a for a in awaiting
                     if a.kind == "terminal" and a.dialog_id == payload.dialog_id), None)
        if entry is None or not entry.answerable:
            raise ActionRefused("not_actionable",
                                "this dialog can no longer be answered from the browser")
        if not (1 <= payload.option_index <= len(entry.options)):
            raise ActionRefused("not_actionable",
                                "option %d is out of range (%d option(s))"
                                % (payload.option_index, len(entry.options)))

        def revalidate() -> tuple[str, str]:
            from .discovery import LiveSession

            live = LiveSession(name=identity.name, root=identity.root, session_id=identity.session_id,
                               created=identity.created, has_dev=True)
            perm = orchestrator.live_terminal_perm(live)
            if perm is None:
                return "gone", ""
            tool = str(perm.get("tool_name") or "")
            options = [str(o)[:60] for o in perm.get("question_options") or []][:8]
            question_count = perm.get("question_count") if isinstance(perm.get("question_count"), int) else None
            answerable = orchestrator.answerable_perm(
                tool, perm["_identity"], question_count, bool(perm.get("multi_select")), options)
            if not answerable or not (1 <= payload.option_index <= len(options)):
                return "gone", ""
            # Finding 1c: under the lock, immediately before the send, prove the chosen option
            # is actually on screen. Fail CLOSED — a capture error, an empty capture or no
            # matching line refuses the send rather than guessing the dialog is still open.
            screen = panes.capture_pane0(cfg, "%s:0.0" % identity.session_id)
            if not panes.option_visible(screen, payload.option_index, options[payload.option_index - 1]):
                raise ActionRefused(
                    "object_changed",
                    "the chosen option is not visible on the orchestrator's screen right now")
            version = str(perm.get("emitted_at_precise") or perm.get("emitted_at") or "")
            return version, HandleTable.compute_key(
                "terminal_dialog", identity.key, "terminal-dialog", version)

        def factory() -> Plan:
            return Plan(
                action="answer-terminal",
                argv=runner.commands.answer_terminal(identity.session_id, str(payload.option_index)),
                cwd=identity.root, lock_key=identity.key, lock_kind="session",
                session_name=identity.name, session_id=identity.session_id,
                session_created=identity.created, session_root=identity.root,
                object_ref=ref, revalidate_object=revalidate,
            )

        return await runner.submit("answer-terminal", payload.model_dump(), factory, key)

    async def _control(key: str, payload: ControlRequest) -> OperationReceipt:
        snapshot, detail = _session(key)
        _revision_guard(snapshot, payload.revision)
        identity = detail.identity

        def factory() -> Plan:
            return Plan(
                action=payload.control,
                argv=(runner.commands.clear(identity.session_id) if payload.control == "clear"
                      else runner.commands.control(identity.name, identity.root, identity.session_id,
                                                   identity.created, payload.control)),
                cwd=identity.root, lock_key=identity.key, lock_kind="session",
                session_name=identity.name, session_id=identity.session_id,
                session_created=identity.created, session_root=identity.root,
            )

        return await runner.submit(payload.control, payload.model_dump(), factory, key)

    @app.post("/api/sessions/{key}/actions/pause", response_model=OperationReceipt)
    async def post_pause(key: str, payload: ControlRequest = Body(...)) -> OperationReceipt:
        payload.control = "pause"
        return await _control(key, payload)

    @app.post("/api/sessions/{key}/actions/stop", response_model=OperationReceipt)
    async def post_stop(key: str, payload: ControlRequest = Body(...)) -> OperationReceipt:
        payload.control = "stop"
        return await _control(key, payload)

    @app.post("/api/sessions/{key}/actions/clear", response_model=OperationReceipt)
    async def post_clear(key: str, payload: ControlRequest = Body(...)) -> OperationReceipt:
        payload.control = "clear"
        return await _control(key, payload)

    @app.post("/api/sessions/{key}/end-preview", response_model=EndPreview)
    async def post_end_preview(key: str) -> EndPreview:
        _snapshot, detail = _session(key)
        identity = detail.identity
        argv = runner.commands.end(identity.name, identity.root, identity.session_id,
                                   identity.created, dry_run=True)
        # A timed-out or failed check yields every fact "unknown" with a fixed detail; that preview
        # is still confirmable (End proceeds only if the confirm-time check digests the same).
        rc, out, err, completed = await runner.run_preview(argv, identity.root)
        return end_previews.from_child(key, identity, rc, out, err, completed)

    @app.post("/api/sessions/{key}/actions/end", response_model=OperationReceipt)
    async def post_end(key: str, payload: EndRequest) -> OperationReceipt:
        _snapshot, detail = _session(key)
        identity = detail.identity
        repo = repo_identity.resolve(identity.root).repo_id or "root:" + os.path.realpath(identity.root)
        def factory() -> Plan:
            return Plan(action="end",
                argv=runner.commands.end(identity.name, identity.root, identity.session_id, identity.created),
                cwd=identity.root, lock_key="project:" + repo if not repo.startswith("root:") else repo,
                lock_kind="root", session_name=identity.name, session_id=identity.session_id,
                session_created=identity.created, session_root=os.path.realpath(identity.root),
                end_preview_token=payload.preview_token, end_preview_table=end_previews,
                end_preview_argv=runner.commands.end(identity.name, identity.root,
                    identity.session_id, identity.created, dry_run=True),
                end_session_key=key, end_identity=identity,
                end_key_factory=lambda end_id: handles.issue("end", None, identity.root, end_id,
                    payload={"root":identity.root,"end_id":end_id,"name":identity.name,
                        "session_id":identity.session_id,"created":identity.created,"key":key}))
        return await runner.submit("end", payload.model_dump(), factory, key)

    @app.post("/api/ends/{end_key}/actions/finish", response_model=OperationReceipt)
    async def post_finish(end_key: str, payload: ActionEnvelope) -> OperationReceipt:
        reference = handles.resolve(end_key, expect_kind="end")
        root = str(reference.payload["root"])
        end_id = str(reference.payload["end_id"])
        session_key = str(reference.payload.get("key") or "ended:" + end_id)
        identity = {"name": str(reference.payload["name"]),
                    "session_id": str(reference.payload["session_id"]),
                    "created": str(reference.payload["created"]), "root": root,
                    "key": session_key}
        repo = repo_identity.resolve(root).repo_id or "root:" + os.path.realpath(root)
        def factory() -> Plan:
            return Plan(action="finish", argv=runner.commands.finish_end(
                    end_id, root), cwd=root,
                lock_key="project:" + repo if not repo.startswith("root:") else repo,
                lock_kind="root", finish_identity=identity)
        return await runner.submit("finish", payload.model_dump(), factory, session_key)

    @app.post("/api/sessions/{key}/actions/ack", response_model=OperationReceipt)
    async def post_ack(key: str, payload: AckRequest) -> OperationReceipt:
        import os

        snapshot, detail = _session(key)
        _revision_guard(snapshot, payload.revision)
        identity = detail.identity
        if payload.scope == "session":
            target = identity.name
        elif payload.scope == "root":
            target = identity.root
        elif payload.scope == "root_basename":
            target = os.path.basename(identity.root.rstrip("/"))
        else:
            if payload.slug_key:
                ref = handles.resolve(payload.slug_key, expect_kind="pending")
                if ref.session_key != identity.key:
                    raise ActionRefused("object_changed", "slug handle belongs to another session")
                target = ref.payload["slug"]
            else:
                target = detail.stage.active_pipeline or ""
                from .readers import valid_slug
                if not valid_slug(target):
                    raise ActionRefused("not_actionable", "no active pipeline is available")
        fleet_roots = {card.identity.root for card in snapshot.fleet.sessions}
        scope = ack_scope(collector.board(), target, payload.scope, fleet_roots)
        if not scope.available:
            raise ActionRefused("not_actionable",
                                "ack is disabled: %s" % scope.unavailable_reason)

        def factory() -> Plan:
            return Plan(
                action="ack", argv=runner.commands.ack(target), cwd=identity.root,
                ack_visible={(row.condition, row.msg) for row in scope.visible},
                lock_key=identity.key, lock_kind="session", session_name=identity.name,
                session_id=identity.session_id, session_created=identity.created,
                session_root=identity.root,
            )

        return await runner.submit("ack", payload.model_dump(), factory, key)

    @app.post("/api/sessions/{key}/actions/park", response_model=OperationReceipt)
    async def post_park(key: str, payload: ParkRequest) -> OperationReceipt:
        snapshot, detail = _session(key)
        _revision_guard(snapshot, payload.revision)
        return await runner.submit(
            "park", payload.model_dump(),
            lambda: _pending_plan("park", detail, payload, payload.pending_key, payload.reason),
            key,
        )

    @app.post("/api/sessions/{key}/actions/resolve", response_model=OperationReceipt)
    async def post_resolve(key: str, payload: ResolveRequest) -> OperationReceipt:
        snapshot, detail = _session(key)
        _revision_guard(snapshot, payload.revision)
        return await runner.submit(
            "resolve", payload.model_dump(),
            lambda: _pending_plan("resolve", detail, payload, payload.pending_key, payload.note),
            key,
        )

    # ── clickable links (cc-clickable-links) ─────────────────────────────────

    @app.middleware("http")
    async def loopback_link_routes(request: Request, call_next):
        """The link routes report filesystem facts and launch /usr/bin/open, so they take the
        DNS-rebinding guard project_api applies to the folder browser. A MIDDLEWARE, registered
        after reconcile_before_resolution: Starlette runs the last-registered middleware first,
        so a non-loopback request is refused 403 before reconcile can answer it (a 409 on a
        server-instance mismatch, or a stored receipt for a known request_id). Host name only,
        not port: the native app (127.0.0.1:58730) and the Vite proxy (127.0.0.1:5190) both pass."""
        path = request.url.path
        if (path.startswith("/api/sessions/")
                and (path.endswith("/links/check") or path.endswith("/actions/open-link"))
                and not project_api.host_allowed(request.headers.get("host"))):
            return problem("forbidden_host",
                           "this route answers only requests addressed to 127.0.0.1 or localhost")
        return await call_next(request)

    @app.post("/api/sessions/{key}/links/check", response_model=LinkCheckResponse)
    def post_link_check(key: str, payload: LinkCheckRequest):
        """READ-ONLY although it is a POST (a bounded list does not belong in a query string):
        `os.stat` on each candidate, never a subprocess, and not mutations-gated. Relative
        candidates are joined to THIS session's root, taken from the server's own inventory.
        Bounded (D4): an over-limit request is refused whole, in the Problem shape. The route
        name avoids `resolve`, which the reconcile middleware treats specially."""
        if len(payload.candidates) > links.CANDIDATES_MAX:
            raise ActionRefused("not_actionable",
                                "at most %d link candidates per request" % links.CANDIDATES_MAX)
        if any(len(candidate) > links.CANDIDATE_MAX_CHARS for candidate in payload.candidates):
            raise ActionRefused("not_actionable",
                                "a link candidate is longer than %d characters" % links.CANDIDATE_MAX_CHARS)
        snapshot = collector.snapshot()
        detail = snapshot.details.get(key)
        if detail is None:
            return problem("unknown_session",
                           "no live session for handle %s in revision %d"
                           % (key, snapshot.revision), revision=snapshot.revision)
        return LinkCheckResponse(results=links.check(payload.candidates, detail.identity.root))

    @app.post("/api/sessions/{key}/actions/open-link", response_model=OperationReceipt)
    async def post_open_link(key: str, payload: OpenLinkRequest) -> OperationReceipt:
        """Open one link (D1/D4). Same envelope and guards as every other action: request_id
        dedup, the server-instance check in the middleware, mutations_enabled, the contract
        recheck, and live-identity revalidation under a lock. The target is re-validated (URL)
        or re-resolved against the session root (path) when the plan is built; the child is
        always /usr/bin/open via runner.execute (argv array, controlled env, stdin /dev/null).
        Its lock is per-session but SEPARATE from the session lock, so a slow dispatch never
        delays a Finder window and a link click never delays a dispatch. The session_* fields
        make _revalidate re-check live identity under the lock (one tmux probe per click)."""
        snapshot, detail = _session(key)
        _revision_guard(snapshot, payload.revision)
        identity = detail.identity

        def factory() -> Plan:
            try:
                if payload.kind == "url":
                    argv = runner.commands.open_url(links.validate_url(payload.target))
                else:
                    path, kind = links.require_path(payload.target, identity.root)
                    argv = (runner.commands.open_folder(path) if kind == "directory"
                            else runner.commands.reveal_file(path))
            except links.LinkRefused as exc:
                raise ActionRefused("link_refused", str(exc)) from exc
            return Plan(
                action="open-link", argv=argv, cwd=identity.root,
                lock_key="open-link:" + identity.key, lock_kind="root",
                session_name=identity.name, session_id=identity.session_id,
                session_created=identity.created, session_root=identity.root,
            )

        return await runner.submit("open-link", payload.model_dump(), factory, key)

    @app.post("/api/spawn", response_model=OperationReceipt)
    async def post_spawn(payload: SpawnRequest) -> OperationReceipt:
        """Start a session in a saved project (launch.py). The client names a PROJECT, never a
        path; the project is re-read under the per-repository lock before anything runs."""
        snapshot = collector.snapshot()
        _revision_guard(snapshot, payload.revision)
        state, _records, detail = projects_store.load()
        if state == "unavailable":
            raise ActionRefused("project_store_unavailable", detail)
        record = projects_store.get(payload.project_id)
        if record is None:
            raise ActionRefused("unknown_project", "no project %s" % payload.project_id)
        repo = effective_repo_id(record)

        def factory() -> Plan:
            return Plan(
                action="spawn", argv=[], cwd=record.directory,
                lock_key="project:" + repo, lock_kind="root",
                launch=LaunchSpec(project_id=record.id, requested_name=payload.name, store=projects_store,
                                  repo_id=repo),
            )

        return await runner.submit("spawn", payload.model_dump(), factory, None)

    @app.post("/api/refresh")
    def post_refresh() -> dict[str, Any]:
        """Coalesced refresh request. It does NOT bypass the cooldown or the budget; it only
        renews the client lease and records that a refresh is pending."""
        collector.request_refresh()
        return {"coalesced": sampler.coalesced_requests,
                "next_attempt_in_s": max(0.0, sampler.state.next_attempt_at - time.monotonic())}

    project_api.install(app, store=projects_store, collector=collector, cfg=cfg)

    # ── static, declared LAST so nothing shadows /api ────────────────────────
    if (cfg.frontend_dist / "index.html").exists():
        app.mount("/", StaticFiles(directory=str(cfg.frontend_dist), html=True), name="app")

    app.state.collector = collector
    app.state.projects = projects_store
    app.state.runner = runner
    app.state.handles = handles
    app.state.receipts = receipts
    app.state.sampler = sampler
    app.state.config = cfg
    return app