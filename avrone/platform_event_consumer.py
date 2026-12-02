"""Lease-based AVRONE platform event consumer.

Delivery is at-least-once. Executors must make side effects idempotent using
the stable issuer/idempotency key supplied to execute(); this module never
claims exactly-once semantics for arbitrary external systems.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from .platform_event_inbox import (
    InboxError,
    InboxLeaseLost,
    PlatformEventInbox,
)


class PlatformEventConsumer:
    """Claim admitted events, reauthorize locally, execute bounded work, and receipt it.

    authorize(event) must return:
      {"allowed": bool, "capabilities": [locally granted capability strings],
       "reason": optional text}

    execute(event, idempotency_key=..., renew_lease=...) must make external
    side effects idempotent by that key, renew long-running leases as needed,
    and return a JSON-compatible mapping receipt. The renew callback accepts
    an optional test timestamp and otherwise uses the receiver's wall clock.
    """

    def __init__(
        self,
        inbox: PlatformEventInbox,
        *,
        authorize: Callable[[Mapping[str, Any]], Mapping[str, Any]],
        execute: Callable[..., Mapping[str, Any]],
    ) -> None:
        if not isinstance(inbox, PlatformEventInbox):
            raise TypeError("inbox must be a PlatformEventInbox")
        if not callable(authorize) or not callable(execute):
            raise TypeError("authorize and execute callbacks are required")
        self.inbox = inbox
        self.authorize = authorize
        self.execute = execute

    def run_once(
        self,
        worker_id: str,
        *,
        lease_seconds: float = 30.0,
        retry_after: float = 5.0,
        now: float | None = None,
    ) -> dict[str, Any]:
        claim = self.inbox.claim_next(
            worker_id, lease_seconds=lease_seconds, now=now,
        )
        if claim is None:
            return {"status": "idle"}

        inbox_id = claim["inbox_id"]
        lease_token = claim["lease_token"]
        event = claim["envelope"]

        def reject(reason: str) -> dict[str, Any]:
            try:
                self.inbox.reject(inbox_id, lease_token, reason, now=now)
                return {"status": "denied", "inbox_id": inbox_id, "reason": reason}
            except InboxLeaseLost:
                return {"status": "lease_lost", "inbox_id": inbox_id}

        if event.get("decision") != "ALLOW":
            return reject("event decision is not ALLOW")

        try:
            authorization = self.authorize(event)
        except Exception as exc:
            message = "local authorization failed: " + str(exc)[:400]
            try:
                settled = self.inbox.fail(
                    inbox_id, lease_token, message, retryable=True,
                    retry_after=retry_after, now=now,
                )
                return {**settled, "status": "retry_scheduled", "inbox_id": inbox_id}
            except InboxLeaseLost:
                return {"status": "lease_lost", "inbox_id": inbox_id}

        if not isinstance(authorization, Mapping) or type(authorization.get("allowed")) is not bool:
            return reject("local authorization returned an invalid decision")
        if authorization["allowed"] is not True:
            reason = authorization.get("reason")
            return reject(str(reason)[:1000] if isinstance(reason, str) and reason else "local policy denied event")

        requested = event.get("capabilities")
        granted = authorization.get("capabilities")
        if (
            not isinstance(requested, list)
            or any(not isinstance(value, str) or not value for value in requested)
            or not isinstance(granted, (list, tuple, set, frozenset))
            or any(not isinstance(value, str) or not value for value in granted)
            or not set(requested).issubset(set(granted))
        ):
            return reject("requested capabilities exceed locally authorized capabilities")

        try:
            def renew_lease(*, now: float | None = None) -> dict[str, Any]:
                return self.inbox.renew_lease(
                    inbox_id, lease_token,
                    lease_seconds=lease_seconds,
                    now=now,
                )

            result = self.execute(
                event,
                idempotency_key=claim["idempotency_key"],
                renew_lease=renew_lease,
            )
            if not isinstance(result, Mapping):
                self.inbox.fail(
                    inbox_id, lease_token,
                    "executor returned a non-object receipt",
                    retryable=False, now=now,
                )
                return {"status": "failed", "inbox_id": inbox_id}
            receipt = {
                "schema": "avrone-i2.execution-receipt/v1",
                "event_id": claim["event_id"],
                "issuer": claim["issuer"],
                "idempotency_key": claim["idempotency_key"],
                "worker_id": claim["worker_id"],
                "attempt": claim["attempt"],
                "result": dict(result),
            }
            settled = self.inbox.complete(
                inbox_id, lease_token, receipt, now=now,
            )
            return {"status": "completed", "inbox_id": inbox_id, "receipt": receipt, **settled}
        except InboxLeaseLost:
            return {"status": "lease_lost", "inbox_id": inbox_id}
        except InboxError:
            raise
        except Exception as exc:
            message = "executor failed: " + str(exc)[:400]
            try:
                settled = self.inbox.fail(
                    inbox_id, lease_token, message, retryable=True,
                    retry_after=retry_after, now=now,
                )
                return {**settled, "status": "retry_scheduled", "inbox_id": inbox_id}
            except InboxLeaseLost:
                return {"status": "lease_lost", "inbox_id": inbox_id}
