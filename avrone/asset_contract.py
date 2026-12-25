"""AVRONE adapter for Crow OS's canonical asset-reference/1 contract.

The schema is owned by Crow OS and vendored in schemas/ for offline validation.
This module validates references only; it never opens or serves storage_uri content.
"""
from __future__ import annotations

import math
import re
import uuid
from datetime import datetime
from typing import Any

ASSET_REFERENCE_VERSION = "asset-reference/1"
SENSITIVITY = {"public", "internal", "private", "restricted"}
MAX_ASSET_BYTES = 1_099_511_627_776
_SHA256 = re.compile(r"^[a-f0-9]{64}\\Z")


class AssetReferenceError(ValueError):
    """An asset reference does not satisfy the shared v1 contract."""


_RFC3339_DATETIME = re.compile(
    r"^[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt]"
    r"(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]"
    r"(?:\.[0-9]+)?(?:[Zz]|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])$"
)


def _timestamp(value: Any) -> None:
    if not isinstance(value, str) or len(value) > 64 or not _RFC3339_DATETIME.fullmatch(value):
        raise AssetReferenceError("created_at must be an RFC 3339 date-time with timezone")
    normalized = value[:-1] + "+00:00" if value[-1:] in {"Z", "z"} else value
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        raise AssetReferenceError("created_at must be an RFC 3339 date-time with timezone") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise AssetReferenceError("created_at must be an RFC 3339 date-time with timezone")


def _uuid(value: Any, field: str) -> None:
    try:
        if not isinstance(value, str) or str(uuid.UUID(value)) != value.lower():
            raise ValueError
    except (ValueError, AttributeError):
        raise AssetReferenceError(f"{field} must be a canonical UUID") from None


def validate_asset_reference(value: Any) -> dict[str, Any]:
    """Validate and return a shallow defensive copy of an asset-reference/1 object."""
    if not isinstance(value, dict):
        raise AssetReferenceError("asset reference must be an object")

    required = {
        "asset_version", "asset_id", "sha256", "media_type", "size_bytes",
        "storage_uri", "created_at", "owner", "sensitivity",
    }
    missing = sorted(required - set(value))
    if missing:
        raise AssetReferenceError("missing required fields: " + ", ".join(missing))

    allowed = required | {"job_id", "agent_id", "provenance"}
    if set(value) - allowed:
        raise AssetReferenceError("unknown asset-reference fields")

    if value["asset_version"] != ASSET_REFERENCE_VERSION:
        raise AssetReferenceError("unsupported asset_version")
    _uuid(value["asset_id"], "asset_id")

    digest = value["sha256"]
    if not isinstance(digest, str) or _SHA256.fullmatch(digest) is None:
        raise AssetReferenceError("sha256 must be 64 lowercase hexadecimal characters")

    media_type = value["media_type"]
    if not isinstance(media_type, str) or not 1 <= len(media_type) <= 128:
        raise AssetReferenceError("media_type must be a non-empty string of at most 128 characters")

    size = value["size_bytes"]
    if isinstance(size, bool) or not isinstance(size, int) or not 0 <= size <= MAX_ASSET_BYTES:
        raise AssetReferenceError("size_bytes must be an integer within the v1 byte limit")

    uri = value["storage_uri"]
    if not isinstance(uri, str) or not 1 <= len(uri) <= 2048:
        raise AssetReferenceError("storage_uri must be a non-empty string of at most 2048 characters")

    _timestamp(value["created_at"])

    owner = value["owner"]
    if not isinstance(owner, str) or not 1 <= len(owner) <= 128:
        raise AssetReferenceError("owner must be a non-empty string of at most 128 characters")

    for field, limit in (("job_id", 128), ("agent_id", 80)):
        if field in value:
            item = value[field]
            if item is not None and (not isinstance(item, str) or len(item) > limit):
                raise AssetReferenceError(f"{field} must be text or null and at most {limit} characters")

    sensitivity = value["sensitivity"]
    if not isinstance(sensitivity, str) or sensitivity not in SENSITIVITY:
        raise AssetReferenceError("sensitivity is unsupported")

    if "provenance" in value:
        provenance = value["provenance"]
        if not isinstance(provenance, dict) or len(provenance) > 32:
            raise AssetReferenceError("provenance must be an object with at most 32 fields")
        for key, item in provenance.items():
            if not isinstance(key, str):
                raise AssetReferenceError("provenance keys must be strings")
            if item is not None and not isinstance(item, (str, int, float, bool)):
                raise AssetReferenceError(f"provenance.{key} must be a JSON scalar")
            if isinstance(item, float) and not math.isfinite(item):
                raise AssetReferenceError(f"provenance.{key} must be finite")

    out = dict(value)
    if "provenance" in out:
        out["provenance"] = dict(out["provenance"])
    return out
