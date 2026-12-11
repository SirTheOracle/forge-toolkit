from __future__ import annotations

import hashlib
import json
import secrets
import subprocess
import time
from dataclasses import dataclass
from typing import Any, Callable

from .actions import ActionRefused
from .models import EndFact, EndPreview, EndTracking, SessionIdentity


@dataclass(frozen=True)
class PreviewRecord:
    token: str
    server_instance: str
    session_key: str
    identity: tuple[str, str, str, str]
    digest: str
    issued_at: float


def _digest(facts: dict[str, Any], will_close: list[dict[str, Any]]) -> str:
    body = json.dumps({"facts": facts, "will_close": will_close}, sort_keys=True,
                      separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(body.encode()).hexdigest()


#: Detail for every fact when `forge end --dry-run` failed, timed out or printed no report.
UNCHECKABLE = "Could not check: the read-only check did not complete"


class EndPreviews:
    def __init__(self, server_instance: str, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.server_instance = server_instance
        self.clock = clock
        self.records: dict[str, PreviewRecord] = {}
        self.by_session: dict[str, str] = {}

    @staticmethod
    def parse_child(rc: int, stdout: str, stderr: str, completed: bool) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
        if completed and rc in (0, 4):
            try:
                report = json.loads(stdout)
                facts = report["facts"]
                closing = report.get("will_close", [])
                kept = report.get("kept", [])
                if isinstance(facts, dict) and isinstance(closing, list) and isinstance(kept, list):
                    return facts, closing, kept
            except (KeyError, TypeError, ValueError):
                pass
        names = ("pipeline_running", "worker_mid_stage", "open_questions", "infra_lock_held",
                 "uncommitted_changes", "dev_tracked", "parked_or_blocked")
        # A FIXED detail: an all-unknown preview must digest identically at confirm time when the
        # facts are still uncheckable, so the operator can confirm End with the unknowns shown.
        detail = UNCHECKABLE
        return ({name: {"state": "unknown", "detail": detail} for name in names}, [],
                ["worktree", "branch", "uncommitted and untracked files", "stashes",
                 "proposals", "QA artifacts", "logs"])

    @staticmethod
    def parse_tracking(rc: int, stdout: str, completed: bool) -> dict[str, Any]:
        """Plan 3.6, read alongside `parse_child` but kept as its own helper so existing callers
        that still unpack `parse_child`'s 3-tuple are untouched."""
        if completed and rc in (0, 4):
            try:
                raw = json.loads(stdout).get("tracking")
                if isinstance(raw, dict):
                    planned = raw.get("planned_paths")
                    return {"mode": str(raw.get("mode") or "unknown"),
                            "planned_paths": [str(p) for p in planned] if isinstance(planned, list) else []}
            except (TypeError, ValueError):
                pass
        return {"mode": "unknown", "planned_paths": []}

    def issue(self, session_key: str, identity: SessionIdentity, facts: dict[str, Any],
              will_close: list[dict[str, Any]], kept: list[str], *, notice: str = "",
              tracking: dict[str, Any] | None = None) -> EndPreview:
        old = self.by_session.pop(session_key, None)
        if old: self.records.pop(old, None)
        token = secrets.token_hex(16)
        record = PreviewRecord(token, self.server_instance, session_key,
            (identity.name, identity.session_id, identity.created, identity.root),
            _digest(facts, will_close), self.clock())
        self.records[token] = record
        self.by_session[session_key] = token
        return EndPreview(preview_token=token, identity={"name": identity.name,
            "session_id": identity.session_id, "created": identity.created, "root": identity.root},
            facts={name: EndFact.model_validate(value) for name, value in facts.items()},
            will_close=will_close, kept=kept, notice=notice,
            tracking=EndTracking.model_validate(tracking) if tracking else None)

    def from_child(self, session_key: str, identity: SessionIdentity, rc: int, stdout: str,
                   stderr: str, completed: bool) -> EndPreview:
        facts, closing, kept = self.parse_child(rc, stdout, stderr, completed)
        tracking = self.parse_tracking(rc, stdout, completed)
        return self.issue(session_key, identity, facts, closing, kept, tracking=tracking)

    def take(self, token: str) -> PreviewRecord:
        record = self.records.pop(token, None)
        if record is None: raise ActionRefused("preview_missing", "Preview token is unknown or already used")
        if self.by_session.get(record.session_key) == token: self.by_session.pop(record.session_key, None)
        if self.clock() - record.issued_at > 120:
            raise ActionRefused("preview_expired", "The confirmation expired; check the facts again")
        if record.server_instance != self.server_instance:
            raise ActionRefused("preview_wrong_server", "The Command Center restarted; check the facts again")
        return record

    def validate(self, record: PreviewRecord, session_key: str, identity: SessionIdentity) -> None:
        current = (identity.name, identity.session_id, identity.created, identity.root)
        if record.session_key != session_key or record.identity != current:
            raise ActionRefused("confirmation_mismatch", "The selected session identity changed")

    def compare_child(self, record: PreviewRecord, session_key: str, identity: SessionIdentity,
                      rc: int, stdout: str, stderr: str, completed: bool) -> EndPreview | None:
        # An uncheckable confirm-time run yields the all-unknown facts. If the operator confirmed
        # exactly those (same digest), End proceeds with the unknowns they saw; otherwise the facts
        # changed and the refreshed (possibly all-unknown) preview is returned as stale.
        facts, closing, kept = self.parse_child(rc, stdout, stderr, completed)
        if _digest(facts, closing) == record.digest:
            return None
        tracking = self.parse_tracking(rc, stdout, completed)
        return self.issue(session_key, identity, facts, closing, kept, tracking=tracking,
                          notice="These facts changed since you opened this. Check them again.")
