"""The wire contract's tri-states and its refusal to accept a client-named target."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from forge_web.models import (
    AckRequest,
    ActionEnvelope,
    ResponseCard,
    ResponseMetadataState,
    SessionDetailView,
    SourceState,
)

RID = "11111111-1111-4111-a111-111111111111"


def test_unknown_truncation_is_none_not_false():
    card = ResponseCard(dispatch_id="cc-1", text="x",
                        metadata_state=ResponseMetadataState.LOST_OVERWRITTEN,
                        observed_at="2026-09-14T10:00:00Z")
    assert card.truncated is None and card.full_bytes is None
    assert card.model_dump()["truncated"] is None, "the wire must carry null, not false"


def test_the_two_byte_bases_are_fixed_literals():
    card = ResponseCard(dispatch_id=None, text="", metadata_state=ResponseMetadataState.MATCHED,
                        observed_at="t")
    assert card.full_bytes_basis == "raw_pre_redaction"
    assert card.truncated_basis == "redacted_post_redaction"


def test_extra_fields_are_forbidden_everywhere():
    with pytest.raises(ValidationError):
        ActionEnvelope(request_id=RID, revision=1, pane="0")


def test_the_request_id_must_be_a_uuid_shape():
    with pytest.raises(ValidationError):
        ActionEnvelope(request_id="12345", revision=1)


def test_ack_scope_is_a_breadth_not_a_string():
    with pytest.raises(ValidationError):
        AckRequest(request_id=RID, revision=1, scope="/etc/passwd")
    assert AckRequest(request_id=RID, revision=1, scope="session").scope == "session"


def test_a_handle_cannot_be_a_path_fragment():
    for bad in ("../x", "s-../..", "o-" + "/" * 32, "x-abc"):
        with pytest.raises(ValidationError):
            AckRequest(request_id=RID, revision=1, scope="slug", slug_key=bad)


def test_the_forward_reference_to_ack_scope_is_resolved():
    view = SessionDetailView.model_json_schema()
    assert "ack_scope" in view["properties"]


def test_source_state_has_a_distinct_value_for_every_failure_mode():
    assert {s.value for s in SourceState} == {
        "ok", "stale", "unavailable", "oversized", "malformed", "absent"
    }


def test_the_orchestrator_view_is_on_the_detail_contract():
    from forge_web.models import TranscriptMessage
    props = SessionDetailView.model_json_schema()["properties"]
    assert "orchestrator" in props
    with pytest.raises(ValidationError):
        TranscriptMessage(message_id="m", role="owner", text="x" * (65 * 1024), text_state="full",
                          origin="terminal", sort_key="k")
    with pytest.raises(ValidationError):
        TranscriptMessage(message_id="m", role="owner", text="", text_state="full", origin="terminal",
                          sort_key="k", surprise=1)


def test_awaiting_owner_bounds_its_options():
    from forge_web.models import AwaitingOwner
    with pytest.raises(ValidationError):
        AwaitingOwner(kind="terminal", text="t", options=["o"] * 9)

def test_initiative_schema_matches_ts():
    """cc-initiative-progress-bar S9: the TypeScript mirror carries exactly the Pydantic fields and
    literals of the three initiative types, and both views carry `initiative`."""
    import re
    from pathlib import Path

    from forge_web.models import InitiativePR, InitiativeProgress, InitiativeStep, SessionCard

    ts_src = (Path(__file__).resolve().parents[2] / "frontend/src/types.ts").read_text()

    def interface(name):
        match = re.search(r"export interface %s \{\n(.*?)\n\}" % name, ts_src, re.S)
        assert match, name
        fields = {}
        for line in match.group(1).splitlines():
            found = re.match(r"\s+(\w+)\??:\s*(.+?);", line)
            if found:
                fields[found.group(1)] = found.group(2)
        return fields

    for model in (InitiativeStep, InitiativePR, InitiativeProgress):
        schema = model.model_json_schema()
        fields = interface(model.__name__)
        assert set(fields) == set(schema["properties"]), model.__name__
        for name, prop in schema["properties"].items():
            if "enum" in prop:
                assert set(re.findall(r'"([^"]+)"', fields[name])) == set(prop["enum"]), (model.__name__, name)
    for view in ("SessionCard", "SessionDetailView"):
        assert interface(view).get("initiative") == "InitiativeProgress | null", view
    assert "initiative" in SessionCard.model_json_schema()["properties"]
    assert "initiative" in SessionDetailView.model_json_schema()["properties"]


def test_workers_schema_matches_ts():
    """cc-worker-live-activity §8: the TypeScript mirror carries exactly the Pydantic fields and
    literals of WorkerActivity / WorkersBlock, and both views carry `workers`."""
    import re
    from pathlib import Path

    from forge_web.models import SessionCard, WorkerActivity, WorkersBlock

    ts_src = (Path(__file__).resolve().parents[2] / "frontend/src/types.ts").read_text()

    def interface(name):
        match = re.search(r"export interface %s \{\n(.*?)\n\}" % name, ts_src, re.S)
        assert match, name
        fields = {}
        for line in match.group(1).splitlines():
            found = re.match(r"\s+(\w+)\??:\s*(.+?);", line)
            if found:
                fields[found.group(1)] = found.group(2)
        return fields

    for model in (WorkerActivity, WorkersBlock):
        schema = model.model_json_schema()
        fields = interface(model.__name__)
        assert set(fields) == set(schema["properties"]), model.__name__
        for name, prop in schema["properties"].items():
            options = prop.get("anyOf", [prop])
            enum = {v for option in options for v in option.get("enum", [])}
            if enum:
                assert set(re.findall(r'"([^"]+)"', fields[name])) == enum, (model.__name__, name)
    for view in ("SessionCard", "SessionDetailView"):
        assert interface(view).get("workers") == "WorkersBlock | null", view
    assert "workers" in SessionCard.model_json_schema()["properties"]
    assert "workers" in SessionDetailView.model_json_schema()["properties"]
