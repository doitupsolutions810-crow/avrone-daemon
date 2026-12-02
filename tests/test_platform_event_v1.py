from __future__ import annotations

import copy
import hashlib
import unittest

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from avrone.platform_event_v1 import (
    PlatformEventError,
    canonical_event_bytes,
    capabilities_are_attenuated,
    replay_key,
    verify_platform_event,
    verify_avrone_i2_event,
    validate_avrone_i2_event,
)


class PlatformEventV1Tests(unittest.TestCase):
    def setUp(self):
        self.private = Ed25519PrivateKey.generate()
        public_raw = self.private.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        self.public_hex = public_raw.hex()
        self.key_id = hashlib.sha256(public_raw).hexdigest()[:16]
        self.trusted = {
            "crow-os": {
                "public_key_hex": self.public_hex,
                "key_id": self.key_id,
            }
        }
        self.now = 1_800_000_000
        self.body = {
            "schema_version": 1,
            "event_id": "evt-1",
            "trace_id": "trace-1",
            "parent_event_id": None,
            "idempotency_key": "mission-1:step-1",
            "issuer": "crow-os",
            "actor": "agent-7",
            "audience": "avrone-daemon",
            "issued_at": self.now,
            "expires_at": self.now + 120,
            "action": "agent.enqueue",
            "resource": "workspace:project-a",
            "capabilities": ["repo.inspect", "workspace.read"],
            "decision": "ALLOW",
            "payload": {"count": 7, "message": "Café 🚀"},
            "payload_sha256": "",
            "source_commits": {"crow-os": "0123456789abcdef"},
            "evidence": ["sha256:" + "a" * 64],
            "signature_algorithm": "Ed25519",
            "key_id": self.key_id,
        }
        self.body["payload_sha256"] = hashlib.sha256(
            canonical_event_bytes(self.body["payload"])
        ).hexdigest()

    def signed(self, body=None):
        body = dict(self.body if body is None else body)
        signature = self.private.sign(canonical_event_bytes(body)).hex()
        return {**body, "signature": signature}

    def verify(self, event, **kwargs):
        options = {
            "trusted_keys": self.trusted,
            "expected_audience": "avrone-daemon",
            "now": self.now + 30,
        }
        options.update(kwargs)
        return verify_platform_event(event, **options)

    def test_round_trip_matches_crow_os_canonical_bytes(self):
        self.assertEqual(
            canonical_event_bytes({"z": "Café 🚀", "a": 2}),
            b'{"a":2,"z":"Caf\\u00e9 \\ud83d\\ude80"}',
        )
        event = self.signed()
        verified = self.verify(event)
        self.assertEqual(verified["event_id"], "evt-1")
        self.assertEqual(verified["decision"], "ALLOW")

    def i2_event(self):
        from datetime import datetime, timezone
        return {
            "schema": "avrone-i2.event/v1",
            "event_id": "evt-i2-1",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "task_id": "task-1",
            "producer": "agent-7",
            "correlation_id": "trace-i2-1",
            "event_type": "research.source.captured",
            "data_classification": "public",
            "payload": {"source_id": "src-1", "sha256": "a" * 64},
        }

    def signed_i2(self, inner=None):
        inner = self.i2_event() if inner is None else dict(inner)
        body = dict(
            self.body,
            event_id=inner["event_id"],
            trace_id=inner["correlation_id"],
            idempotency_key=inner["task_id"] + ":" + inner["event_id"],
            actor=inner["producer"],
            action=inner["event_type"],
            resource="task:" + inner["task_id"],
            payload=inner,
        )
        body["payload_sha256"] = hashlib.sha256(
            canonical_event_bytes(body["payload"])
        ).hexdigest()
        return self.signed(body)

    def test_signed_platform_event_binds_avrone_i2_payload(self):
        event = self.signed_i2()
        verified = verify_avrone_i2_event(
            event, trusted_keys=self.trusted,
            expected_audience="avrone-daemon", now=self.now + 30,
        )
        self.assertEqual(verified["payload"]["schema"], "avrone-i2.event/v1")
        self.assertEqual(verified["action"], "research.source.captured")

    def test_i2_metadata_must_match_signed_outer_envelope(self):
        event = self.signed_i2()
        event["actor"] = "other-agent"
        body = {key: value for key, value in event.items() if key != "signature"}
        changed = self.signed(body)
        with self.assertRaisesRegex(PlatformEventError, "actor does not match"):
            verify_avrone_i2_event(
                changed, trusted_keys=self.trusted,
                expected_audience="avrone-daemon", now=self.now + 30,
            )

    def test_i2_rejects_extra_fields_types_and_naive_timestamps(self):
        inner = self.i2_event()
        inner["unexpected"] = "deny"
        with self.assertRaisesRegex(PlatformEventError, "fields"):
            validate_avrone_i2_event(inner)
        inner = self.i2_event()
        inner["event_type"] = "deployment.production"
        with self.assertRaisesRegex(PlatformEventError, "event type"):
            validate_avrone_i2_event(inner)
        inner = self.i2_event()
        inner["event_type"] = []
        with self.assertRaisesRegex(PlatformEventError, "event type"):
            validate_avrone_i2_event(inner)
        inner = self.i2_event()
        inner["data_classification"] = {"label": "internal"}
        with self.assertRaisesRegex(PlatformEventError, "classification"):
            validate_avrone_i2_event(inner)
        inner = self.i2_event()
        inner["occurred_at"] = "2026-12-02T10:00:00"
        with self.assertRaisesRegex(PlatformEventError, "timezone"):
            validate_avrone_i2_event(inner)

    def test_untrusted_issuer_and_key_are_rejected(self):
        event = self.signed()
        with self.assertRaisesRegex(PlatformEventError, "trusted key registry"):
            verify_platform_event(
                event, trusted_keys={}, expected_audience="avrone-daemon",
                now=self.now + 30,
            )
        bad_registry = {"crow-os": {"public_key_hex": "00" * 32, "key_id": self.key_id}}
        with self.assertRaisesRegex(PlatformEventError, "does not match"):
            verify_platform_event(
                event, trusted_keys=bad_registry,
                expected_audience="avrone-daemon", now=self.now + 30,
            )

    def test_rejects_wrong_audience_expiry_future_and_invalid_time(self):
        event = self.signed()
        with self.assertRaisesRegex(PlatformEventError, "audience"):
            self.verify(event, expected_audience="grok-bot")
        for now in (self.now + 121, self.now - 100):
            with self.subTest(now=now), self.assertRaises(PlatformEventError):
                self.verify(event, now=now)
        with self.assertRaisesRegex(PlatformEventError, "nonnegative integer"):
            self.verify(event, now=True)

    def test_rejects_payload_digest_and_signature_tampering(self):
        event = self.signed()
        changed = copy.deepcopy(event)
        changed["payload"]["count"] = 8
        with self.assertRaisesRegex(PlatformEventError, "digest"):
            self.verify(changed)
        changed = dict(event, signature="00" * 64)
        with self.assertRaisesRegex(PlatformEventError, "signature does not verify"):
            self.verify(changed)

    def test_rejects_float_nonfinite_large_integer_and_unicode_key(self):
        payloads = (
            {"value": 0.25},
            {"value": float("inf")},
            {"value": 1 << 60},
            {"clé": "value"},
        )
        for payload in payloads:
            with self.subTest(payload=payload), self.assertRaises(PlatformEventError):
                canonical_event_bytes(payload)

    def test_rejects_duplicate_capabilities_and_unbounded_payload_depth(self):
        body = dict(self.body, capabilities=["workspace.read", "workspace.read"])
        with self.assertRaisesRegex(PlatformEventError, "duplicate capability"):
            self.verify(self.signed(body))
        nested = 1
        for _ in range(40):
            nested = [nested]
        with self.assertRaisesRegex(PlatformEventError, "nesting"):
            canonical_event_bytes({"nested": nested})

    def test_replay_key_is_stable_and_issuer_scoped(self):
        event = self.signed()
        self.assertEqual(replay_key(event), replay_key(dict(event)))
        self.assertNotEqual(replay_key(event), replay_key(dict(event, issuer="other")))

    def test_child_capabilities_cannot_exceed_parent(self):
        self.assertTrue(capabilities_are_attenuated(["workspace.read"], ["workspace.read", "repo.inspect"]))
        self.assertTrue(capabilities_are_attenuated([], ["workspace.read"]))
        self.assertFalse(capabilities_are_attenuated(["workspace.write"], ["workspace.read"]))
        self.assertFalse(capabilities_are_attenuated(["workspace.read", "workspace.read"], ["workspace.read"]))


if __name__ == "__main__":
    unittest.main()
