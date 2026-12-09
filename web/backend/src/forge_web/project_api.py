"""Project routes and the folder browser (plan §3.5-§3.6). Kept out of app.py so app.py's edit
is wiring only.

    GET    /api/directories?path=<abs>[&hidden=1]  -> DirectoryListing   (read-only, no subprocess)
    POST   /api/projects {name, directory}         -> 201 ProjectView     (store write only)
    PATCH  /api/projects/{id} {name, directory}    -> 200 ProjectView     (store write only; id kept)
    DELETE /api/projects/{id}                      -> 204                 (store write only)
    PUT    /api/projects/assignments/{session} {project_id} -> 204        (store write only)
    DELETE /api/projects/assignments/{session}     -> 204                 (back to repository match)

None of them runs a child process. Every write is gated on the LAUNCHER's mutation switch only
(`cfg.mutations_enabled_at_launch`); they run no CLI, so the contract probe is not consulted.
DELETE changes nothing but the projects file, its lock and its temp file: the directory, its
worktrees and every running session are left as they are (C4). An assignment names a session
handle from the CURRENT confirmed inventory (tmux answered); anything else is refused.

HOST GUARD. These are the first routes that return filesystem structure. The server binds
127.0.0.1 and sends no CORS headers, so a cross-origin page cannot read them — but a
DNS-rebinding page is same-origin. A request whose Host NAME is not 127.0.0.1 or localhost is
refused with 403 `forbidden_host` before anything else runs. The PORT is not compared: the Vite
dev proxy forwards with `changeOrigin: false`, i.e. `Host: 127.0.0.1:5190`, and the rebinding
attack is defeated by the name alone.
"""

from __future__ import annotations

import os
import re
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from .directories import DirectoryError, list_directory
from .models import (
    HANDLE_RE,
    PROJECT_ID_RE,
    AssignmentRequest,
    DirectoryListing,
    Problem,
    ProjectCreateRequest,
    ProjectUpdateRequest,
    ProjectView,
)
from .projects import ProjectError, ProjectStore

LOOPBACK_NAMES = ("127.0.0.1", "localhost")
GUARDED_PREFIXES = ("/api/directories", "/api/projects")

#: POST/DELETE refusals. `directory_not_found` is 422 here (a bad request body) and 404 on the
#: browser (a missing resource), which is why this module maps its own statuses.
CREATE_STATUS = {
    "invalid_name": 422,
    "invalid_directory": 422,
    "directory_not_found": 422,
    "not_a_directory": 422,
    "not_a_git_repository": 422,
    "name_taken": 409,
    "project_exists": 409,
    "project_store_unavailable": 409,
    "unknown_project": 404,
    "unknown_session": 404,
    "assignment_store_unavailable": 409,
    "mutations_disabled": 409,
}


def host_allowed(host: str | None) -> bool:
    if not host:
        return False
    host = host.strip().lower()
    name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    return name in LOOPBACK_NAMES


def _problem(status: int, code: str, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status, content=Problem(code=code, detail=detail).model_dump())


def install(app: FastAPI, *, store: ProjectStore, collector: Any, cfg: Any) -> None:
    @app.middleware("http")
    async def loopback_host_only(request: Request, call_next):
        if request.url.path.startswith(GUARDED_PREFIXES) and not host_allowed(request.headers.get("host")):
            return _problem(403, "forbidden_host",
                            "this route answers only requests addressed to 127.0.0.1 or localhost")
        return await call_next(request)

    def mutations_refusal() -> JSONResponse | None:
        if not cfg.mutations_enabled_at_launch:
            return _problem(409, "mutations_disabled",
                            "the launcher started this server with mutations disabled")
        return None

    @app.get("/api/directories", response_model=DirectoryListing)
    def get_directories(path: str | None = None, hidden: str | None = None):
        state, records, _detail = store.load()
        try:
            listing = list_directory(
                path, hidden=hidden == "1", records=records if state == "ok" else [],
                shortcuts=collector.shortcuts(),
                home=os.environ.get("HOME") or os.path.expanduser("~"),
            )
        except DirectoryError as exc:
            return _problem(exc.status, exc.code, exc.detail)
        return DirectoryListing.model_validate(listing)

    @app.post("/api/projects", status_code=201, response_model=ProjectView)
    def post_project(payload: ProjectCreateRequest):
        refusal = mutations_refusal()
        if refusal is not None:
            return refusal
        try:
            record = store.create(payload.name, payload.directory)
        except ProjectError as exc:
            return _problem(CREATE_STATUS.get(exc.code, 400), exc.code, exc.detail)
        collector.refresh_projects()
        view = next((item for item in collector.snapshot().fleet.projects.items if item.id == record.id), None)
        if view is None:                      # a concurrent delete; report what was saved
            view = ProjectView(id=record.id, name=record.name, directory=record.directory,
                               origin=record.origin, launchable=False, launch_blocker="")
        return JSONResponse(status_code=201, content=view.model_dump(mode="json"))

    @app.patch("/api/projects/{project_id}", response_model=ProjectView)
    def patch_project(project_id: str, payload: ProjectUpdateRequest):
        refusal = mutations_refusal()
        if refusal is not None:
            return refusal
        if not re.match(PROJECT_ID_RE, project_id):
            return _problem(404, "unknown_project", "no project %s" % project_id)
        try:
            record = store.update(project_id, payload.name, payload.directory)
        except ProjectError as exc:
            return _problem(CREATE_STATUS.get(exc.code, 400), exc.code, exc.detail)
        collector.refresh_projects()
        view = next((item for item in collector.snapshot().fleet.projects.items if item.id == record.id), None)
        if view is None:                      # a concurrent delete; report what was saved
            view = ProjectView(id=record.id, name=record.name, directory=record.directory,
                               origin=record.origin, launchable=False, launch_blocker="")
        return JSONResponse(status_code=200, content=view.model_dump(mode="json"))

    @app.delete("/api/projects/{project_id}", status_code=204)
    def delete_project(project_id: str):
        refusal = mutations_refusal()
        if refusal is not None:
            return refusal
        if not re.match(PROJECT_ID_RE, project_id):
            return _problem(404, "unknown_project", "no project %s" % project_id)
        try:
            store.delete(project_id)
        except ProjectError as exc:
            return _problem(CREATE_STATUS.get(exc.code, 400), exc.code, exc.detail)
        collector.refresh_projects()
        return Response(status_code=204)

    @app.put("/api/projects/assignments/{session_key}", status_code=204)
    def put_assignment(session_key: str, payload: AssignmentRequest):
        refusal = mutations_refusal()
        if refusal is not None:
            return refusal
        fleet = collector.snapshot().fleet
        if fleet.tmux_state != "ok":
            return _problem(409, "inventory_unconfirmed",
                            "tmux could not be read, so the session's current incarnation is not confirmed")
        if not any(card.identity.key == session_key for card in fleet.sessions):
            return _problem(404, "unknown_session", "no live session for handle %s" % session_key)
        try:
            store.set_assignment(session_key, payload.project_id)
        except ProjectError as exc:
            return _problem(CREATE_STATUS.get(exc.code, 400), exc.code, exc.detail)
        collector.refresh_projects()
        return Response(status_code=204)

    @app.delete("/api/projects/assignments/{session_key}", status_code=204)
    def delete_assignment(session_key: str):
        refusal = mutations_refusal()
        if refusal is not None:
            return refusal
        if not re.match(HANDLE_RE, session_key):
            return _problem(404, "unknown_session", "no live session for handle %s" % session_key)
        try:
            store.clear_assignment(session_key)
        except ProjectError as exc:
            return _problem(CREATE_STATUS.get(exc.code, 400), exc.code, exc.detail)
        collector.refresh_projects()
        return Response(status_code=204)
