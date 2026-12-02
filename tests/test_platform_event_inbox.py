from __future__ import annotations

import hashlib
import os
import stat
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from avrone.platform_event_inbox import (
    InboxConflict,
    InboxError,
    PlatformEventInbox,
)
from avrone.platform_event_v1 import canonical_event_bytes


NOW = 1_800_000_000
AUDIENCE = "avrone-daemon"


def make_harness(tmp_path):
    private = Ed25519PrivateKey.generate()
    public_raw = private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw,
    )
    public_hex = public_raw.hex()
    key_id = hashlib.sha256(public_raw).hexdigest()[:16]
    trusted = {
        "crow-os": {
            "public_key_hex": public_hex,
            "key_id": key_id,
        }
    }
    directory = tmp_path / "platform-inbox"
    directory.mkdir(mode=0o700)
    inbox = PlatformEventInbox(directory / "events.sqlite3")
    return inbox, private, key_id, trusted, directory


def signed_event(private, key_id, *, payload=None, issued_at=NOW, decision="ALLOW"):
    inner = {
        "schema": "avrone-i2.event/v1",
        "event_id": "evt-001",
        "occurred_at": datetime(2026, 12, 2, 7, 0, tzinfo=timezone.utc).isoformat(),
        "task_id": "task-001",
        "producer": "research-worker-1",
        "correlation_id": "trace-001",
        "event_type": "research.source.captured",
        "data_classification": "internal",
        "payload": payload if payload is not None else {
            "source_id": "source-001",
            "content_sha256": "a" * 64,
        },
    }
    body = {
        "schema_version": 1,
        "event_id": inner["event_id"],
        "trace_id": inner["correlation_id"],
        "parent_event_id": None,
        "idempotency_key": inner["task_id"] + ":" + inner["event_id"],
        "issuer": "crow-os",
        "actor": inner["producer"],
        "audience": AUDIENCE,
        "issued_at": issued_at,
        "expires_at": issued_at + 120,
        "action": inner["event_type"],
        "resource": "task:" + inner["task_id"],
        "capabilities": ["ledger.append"],
        "decision": decision,
        "payload": inner,
        "payload_sha256": hashlib.sha256(canonical_event_bytes(inner)).hexdigest(),
        "source_commits": {"crow-os": "0123456789abcdef"},
        "evidence": ["sha256:" + "b" * 64],
        "signature_algorithm": "Ed25519",
        "key_id": key_id,
    }
    return {
        **body,
        "signature": private.sign(canonical_event_bytes(body)).hex(),
    }


def receive(inbox, event, trusted, **kwargs):
    return inbox.receive(
        event,
        trusted_keys=trusted,
        expected_audience=AUDIENCE,
        now=kwargs.pop("now", NOW + 30),
        **kwargs,
    )


def test_first_delivery_is_durable_and_identical_replay_is_duplicate(tmp_path):
    inbox, private, key_id, trusted, _ = make_harness(tmp_path)
    event = signed_event(private, key_id)

    first = receive(inbox, event, trusted, received_at=100.0)
    second = receive(inbox, event, trusted, received_at=101.0)

    assert first["status"] == "accepted"
    assert second["status"] == "duplicate"
    assert second["inbox_id"] == first["inbox_id"]
    assert second["deliveries"] == 2
    stored = inbox.get("crow-os", event["idempotency_key"])
    assert stored["event_id"] == "evt-001"
    assert stored["action"] == "research.source.captured"
    assert stored["decision"] == "ALLOW"
    assert stored["deliveries"] == 2
    assert stored["first_received_at"] == 100.0
    assert stored["last_received_at"] == 101.0
    assert inbox.count() == 1
    assert inbox.conflict_count() == 0


def test_retry_with_new_transport_timestamp_is_same_logical_delivery(tmp_path):
    inbox, private, key_id, trusted, _ = make_harness(tmp_path)
    first_event = signed_event(private, key_id, issued_at=NOW)
    retry_event = signed_event(private, key_id, issued_at=NOW + 10)

    first = receive(inbox, first_event, trusted)
    retry = receive(inbox, retry_event, trusted)

    assert retry["status"] == "duplicate"
    assert retry["inbox_id"] == first["inbox_id"]
    assert inbox.get("crow-os", first_event["idempotency_key"])["deliveries"] == 2


def test_reused_idempotency_key_with_different_payload_is_audited_conflict(tmp_path):
    inbox, private, key_id, trusted, _ = make_harness(tmp_path)
    original = signed_event(private, key_id)
    changed = signed_event(private, key_id, payload={
        "source_id": "different-source",
        "content_sha256": "c" * 64,
    })

    first = receive(inbox, original, trusted)
    with pytest.raises(InboxConflict, match="different event content"):
        receive(inbox, changed, trusted)

    stored = inbox.get("crow-os", original["idempotency_key"])
    assert stored["inbox_id"] == first["inbox_id"]
    assert stored["deliveries"] == 1
    assert inbox.count() == 1
    assert inbox.conflict_count() == 1


@pytest.mark.parametrize("decision", ["DENY", "HOLD"])
def test_non_allow_decisions_are_recorded_but_never_dispatched(tmp_path, decision):
    inbox, private, key_id, trusted, _ = make_harness(tmp_path)
    event = signed_event(private, key_id, decision=decision)

    result = receive(inbox, event, trusted)

    assert result["status"] == "accepted"
    assert result["decision"] == decision
    assert not hasattr(inbox, "dispatch")
    assert not hasattr(inbox, "execute")

def test_invalid_signature_audience_and_expiry_are_rejected_before_write(tmp_path):
    inbox, private, key_id, trusted, _ = make_harness(tmp_path)
    event = signed_event(private, key_id)
    forged = dict(event, signature="00" * 64)
    with pytest.raises(ValueError, match="signature"):
        receive(inbox, forged, trusted)

    with pytest.raises(ValueError, match="audience"):
        inbox.receive(
            event, trusted_keys=trusted,
            expected_audience="grok-bot", now=NOW + 30,
        )
    with pytest.raises(ValueError, match="expired"):
        receive(inbox, event, trusted, now=NOW + 121)
    assert inbox.count() == 0


def test_concurrent_replays_commit_exactly_one_first_seen_record(tmp_path):
    inbox, private, key_id, trusted, _ = make_harness(tmp_path)
    event = signed_event(private, key_id)

    def deliver(_):
        return receive(inbox, event, trusted)["status"]

    with ThreadPoolExecutor(max_workers=12) as pool:
        statuses = list(pool.map(deliver, range(36)))

    assert statuses.count("accepted") == 1
    assert statuses.count("duplicate") == 35
    assert inbox.count() == 1
    assert inbox.get("crow-os", event["idempotency_key"])["deliveries"] == 36


def test_database_reopens_with_the_same_first_seen_event(tmp_path):
    inbox, private, key_id, trusted, directory = make_harness(tmp_path)
    event = signed_event(private, key_id)
    first = receive(inbox, event, trusted)

    reopened = PlatformEventInbox(directory / "events.sqlite3")

    assert reopened.count() == 1
    assert reopened.get("crow-os", event["idempotency_key"])["inbox_id"] == first["inbox_id"]


def test_database_and_parent_permissions_are_private(tmp_path):
    inbox, private, key_id, trusted, directory = make_harness(tmp_path)
    event = signed_event(private, key_id)
    receive(inbox, event, trusted)

    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE((directory / "events.sqlite3").stat().st_mode) == 0o600


def test_symlinked_parent_or_database_is_rejected(tmp_path):
    target_dir = tmp_path / "target"
    target_dir.mkdir(mode=0o700)
    linked_dir = tmp_path / "linked"
    linked_dir.symlink_to(target_dir, target_is_directory=True)
    with pytest.raises(InboxError, match="symlink"):
        PlatformEventInbox(linked_dir / "events.sqlite3")

    private_dir = tmp_path / "private"
    private_dir.mkdir(mode=0o700)
    target = private_dir / "target.sqlite3"
    target.write_bytes(b"not a database")
    os.chmod(target, 0o600)
    link = private_dir / "events.sqlite3"
    link.symlink_to(target)
    with pytest.raises(InboxError, match="regular non-symlink"):
        PlatformEventInbox(link)


def test_conflict_event_does_not_replace_first_envelope(tmp_path):
    inbox, private, key_id, trusted, _ = make_harness(tmp_path)
    first_event = signed_event(private, key_id)
    changed = signed_event(private, key_id, payload={"content": "tampered"})
    receive(inbox, first_event, trusted)
    original_hash = inbox.get("crow-os", first_event["idempotency_key"])["envelope_sha256"]

    with pytest.raises(InboxConflict):
        receive(inbox, changed, trusted)

    assert inbox.get("crow-os", first_event["idempotency_key"])["envelope_sha256"] == original_hash
