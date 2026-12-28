from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from avrone.tools_extra import t_agent_message, t_agent_peers
from avrone.trinity import AGENT_MESSAGE_TYPES, MAX_AGENT_INBOX_MESSAGES, TrinityCore


class RecordingCodex:
    def __init__(self):
        self.events = []

    def emit(self, run_id, kind, agent, **data):
        self.events.append({
            "run_id": run_id, "kind": kind, "agent": agent, "data": data,
        })


def test_peer_discovery_and_typed_messages_are_same_run_only():
    core = SimpleNamespace()
    core.active = {
        "Builder-1": {
            "run_id": "run-a", "status": "working", "role": "Builder",
            "parent": "Lead-1", "depth": 1, "task": "private task must not be exposed",
        },
        "Reviewer-1": {
            "run_id": "run-a", "status": "working", "role": "Reviewer",
            "parent": "Lead-1", "depth": 1,
        },
        "Other-Run-1": {
            "run_id": "run-b", "status": "working", "role": "Researcher",
            "parent": "Lead-2", "depth": 1,
        },
        "Finished-1": {
            "run_id": "run-a", "status": "done", "role": "Writer",
            "parent": "Lead-1", "depth": 1,
        },
    }
    core.messages = []

    def message_agent(recipient, message, sender="operator", **kwargs):
        core.messages.append((recipient, message, sender, kwargs))
        return True

    core.message_agent = message_agent
    ctx = SimpleNamespace(core=core, run_id="run-a", name="Builder-1")

    peers = json.loads(asyncio.run(t_agent_peers(ctx, {"format": "json"})))
    assert peers["count"] == 1
    assert peers["peers"][0]["name"] == "Reviewer-1"
    assert "task" not in peers["peers"][0]

    accepted = json.loads(asyncio.run(t_agent_message(ctx, {
        "recipient": "Reviewer-1",
        "message": "Independently review the retry test.",
        "type": "review_request",
    })))
    assert accepted["status"] == "queued"
    assert accepted["recipient"] == "Reviewer-1"
    assert core.messages[0][0] == "Reviewer-1"
    assert core.messages[0][2] == "Builder-1"
    assert core.messages[0][3]["run_id"] == "run-a"
    assert core.messages[0][3]["message_type"] == "review_request"

    for recipient in ("Other-Run-1", "Finished-1"):
        result = asyncio.run(t_agent_message(ctx, {
            "recipient": recipient, "message": "must be rejected", "type": "handoff",
        }))
        assert result.startswith("ERROR:")
    invalid = asyncio.run(t_agent_message(ctx, {
        "recipient": "Reviewer-1", "message": "bad category", "type": "private_reasoning",
    }))
    assert invalid.startswith("ERROR:")
    assert len(core.messages) == 1


def test_typed_inbox_is_bounded_pinned_and_audited():
    core = TrinityCore.__new__(TrinityCore)
    core.active = {
        "Reviewer-1": {"run_id": "run-a", "status": "working", "role": "Reviewer"},
    }
    core.inbox = {}
    core.codex = RecordingCodex()

    assert not core.message_agent(
        "Reviewer-1", "wrong run", sender="Builder-1",
        message_type="handoff", run_id="run-b", message_id="wrong-run",
    )
    assert not core.message_agent(
        "Reviewer-1", "bad category", sender="Builder-1",
        message_type="not-a-type", run_id="run-a",
    )
    assert core.message_agent(
        "Reviewer-1", "review this file", sender="Builder-1",
        message_type="review_request", run_id="run-a", message_id="msg-1",
    )
    assert not core.message_agent(
        "Reviewer-1", "duplicate", sender="Builder-1",
        message_type="handoff", run_id="run-a", message_id="msg-1",
    )
    event = core.codex.events[-1]
    assert event["kind"] == "agent.message_refused"
    assert event["data"]["reason"] == "duplicate_id"

    core.inbox["Reviewer-1"] = []
    for index in range(MAX_AGENT_INBOX_MESSAGES):
        assert core.message_agent(
            "Reviewer-1", f"message {index}", sender="Builder-1",
            message_type="finding", run_id="run-a", message_id=f"msg-{index}",
        )
    assert not core.message_agent(
        "Reviewer-1", "overflow", sender="Builder-1",
        message_type="finding", run_id="run-a", message_id="overflow",
    )
    assert len(core.inbox["Reviewer-1"]) == MAX_AGENT_INBOX_MESSAGES
    assert core.codex.events[-1]["kind"] == "agent.message_refused"
    assert core.codex.events[-1]["data"]["reason"] == "inbox_full"
    assert len(AGENT_MESSAGE_TYPES) == 9
