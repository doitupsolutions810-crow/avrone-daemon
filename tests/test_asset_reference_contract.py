import json
import uuid
from pathlib import Path

import pytest

from avrone.asset_contract import (
    ASSET_REFERENCE_VERSION,
    MAX_ASSET_BYTES,
    AssetReferenceError,
    validate_asset_reference,
)


def reference(**overrides):
    value = {
        "asset_version": ASSET_REFERENCE_VERSION,
        "asset_id": "123e4567-e89b-12d3-a456-426614174000",
        "sha256": "a" * 64,
        "media_type": "image/png",
        "size_bytes": 42,
        "storage_uri": "/api/assets/123e4567-e89b-12d3-a456-426614174000/content",
        "created_at": "2026-12-25T05:00:00Z",
        "owner": "image-agent",
        "sensitivity": "private",
    }
    value.update(overrides)
    return value


def test_valid_asset_reference_v1_round_trips_optional_metadata():
    source = reference(
        job_id="job-1", agent_id="image-agent",
        provenance={"provider": "comfyui", "revision": 3, "verified": True, "note": None},
    )
    result = validate_asset_reference(source)
    assert result == source
    assert result is not source
    assert result["provenance"] is not source["provenance"]


def test_valid_asset_reference_allows_schema_optional_provenance():
    result = validate_asset_reference(reference())
    assert "provenance" not in result
    assert "job_id" not in result and "agent_id" not in result


@pytest.mark.parametrize("value,match", [
    (None, "must be an object"),
    ({}, "missing required fields"),
    (reference(asset_version="asset-reference/2"), "unsupported asset_version"),
    (reference(asset_id="not-a-uuid"), "canonical UUID"),
    (reference(sha256="A" * 64), "lowercase hexadecimal"),
    (reference(media_type=""), "media_type"),
    (reference(size_bytes=True), "size_bytes"),
    (reference(size_bytes=-1), "size_bytes"),
    (reference(size_bytes=MAX_ASSET_BYTES + 1), "size_bytes"),
    (reference(storage_uri=""), "storage_uri"),
    (reference(created_at="2026-12-25T05:00:00"), "RFC 3339"),
    (reference(created_at="2026-12-25 05:00:00Z"), "RFC 3339"),
    (reference(created_at="2026-12-25T05:00Z"), "RFC 3339"),
    (reference(created_at="2026-02-30T05:00:00Z"), "RFC 3339"),
    (reference(created_at="2026-12-25T05:00:00+0000"), "RFC 3339"),
    (reference(owner=""), "owner"),
    (reference(job_id=17), "job_id"),
    (reference(agent_id="x" * 81), "agent_id"),
    (reference(sensitivity="secret"), "sensitivity"),
    (reference(sensitivity=[]), "sensitivity"),
    (reference(provenance={1: "numeric key"}), "provenance keys"),
    (reference(unexpected="field"), "unknown"),
    (reference(provenance=[]), "provenance"),
    (reference(provenance={str(i): i for i in range(33)}), "provenance"),
    (reference(provenance={"nested": {"bad": True}}), "JSON scalar"),
    (reference(provenance={"score": float("nan")}), "finite"),
])
def test_invalid_asset_references_are_rejected(value, match):
    with pytest.raises(AssetReferenceError, match=match):
        validate_asset_reference(value)


def test_asset_reference_schema_is_the_vendored_crow_contract():
    schema_path = Path(__file__).resolve().parents[1] / "schemas" / "asset-reference-v1.schema.json"
    schema = json.loads(schema_path.read_text())
    assert schema["$id"] == "https://crow-os.local/schemas/asset-reference-v1.schema.json"
    assert schema["properties"]["asset_version"]["const"] == ASSET_REFERENCE_VERSION
    assert set(schema["required"]) == {
        "asset_version", "asset_id", "sha256", "media_type", "size_bytes",
        "storage_uri", "created_at", "owner", "sensitivity",
    }
    assert schema["additionalProperties"] is False



def test_crow_os_asset_reference_conformance_vectors_are_shared():
    vectors_path = Path(__file__).resolve().parents[1] / "schemas" / "conformance" / "asset-reference-v1.json"
    vectors = json.loads(vectors_path.read_text())
    assert vectors["contract"] == ASSET_REFERENCE_VERSION
    for vector in vectors["valid"]:
        assert validate_asset_reference(vector["value"]) == vector["value"], vector["id"]
    for vector in vectors["invalid"]:
        with pytest.raises(AssetReferenceError):
            validate_asset_reference(vector["value"])
