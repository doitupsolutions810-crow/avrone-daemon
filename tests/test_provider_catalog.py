from __future__ import annotations

import json

import pytest

from avrone.config import (
    DEFAULT_PROVIDER,
    PROVIDERS,
    ProviderCatalogError,
    load_provider_catalog,
    provider_request_headers,
)


def test_checked_in_catalog_drives_legacy_provider_tuple_contract():
    catalog = load_provider_catalog()
    assert set(catalog) == {"openclaw", "xai", "openai", "openrouter", "ollama", "custom"}
    assert DEFAULT_PROVIDER == "openclaw"
    assert sum(bool(entry["is_default"]) for entry in catalog.values()) == 1
    for provider_id, entry in catalog.items():
        assert PROVIDERS[provider_id] == (
            entry["base_url"], entry["default_model"], entry["credential_env"]
        )


def test_external_providers_require_https_and_local_http_stays_loopback(tmp_path):
    catalog_path = tmp_path / "providers.json"
    raw = json.loads(__import__("pathlib").Path(__file__).parents[1].joinpath("avrone/provider_catalog.json").read_text())
    raw["providers"][1]["base_url"] = "http://api.x.ai/v1"
    catalog_path.write_text(json.dumps(raw))
    with pytest.raises(ProviderCatalogError, match="base_url"):
        load_provider_catalog(catalog_path)

    raw["providers"][1]["base_url"] = "https://api.x.ai/v1"
    raw["providers"][4]["base_url"] = "http://192.168.1.5:11434/v1"
    catalog_path.write_text(json.dumps(raw))
    with pytest.raises(ProviderCatalogError, match="cleartext HTTP"):
        load_provider_catalog(catalog_path)


def test_custom_provider_is_operator_configured_not_prepointed(tmp_path):
    source = __import__("pathlib").Path(__file__).parents[1].joinpath("avrone/provider_catalog.json")
    raw = json.loads(source.read_text())
    raw["providers"][-1]["base_url"] = "https://unexpected.example/v1"
    path = tmp_path / "providers.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ProviderCatalogError, match="must not be preselected"):
        load_provider_catalog(path)


def test_duplicate_ids_and_secret_headers_are_rejected(tmp_path):
    source = __import__("pathlib").Path(__file__).parents[1].joinpath("avrone/provider_catalog.json")
    raw = json.loads(source.read_text())
    raw["providers"].append(dict(raw["providers"][0]))
    path = tmp_path / "providers.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ProviderCatalogError, match="duplicate"):
        load_provider_catalog(path)

    raw["providers"].pop()
    raw["providers"][0]["static_headers"] = {"Authorization": "Bearer should-never-be-here"}
    path.write_text(json.dumps(raw))
    with pytest.raises(ProviderCatalogError, match="unsafe static header"):
        load_provider_catalog(path)


def test_provider_protocol_headers_come_from_manifest():
    assert provider_request_headers("openclaw", "agent/session") == {
        "x-openclaw-session-key": "agent/session"
    }
    assert provider_request_headers("openrouter") == {"X-Title": "AVRONE"}
    assert provider_request_headers("ollama", "ignored") == {}
    assert provider_request_headers("custom", "agent/session") == {}
    assert provider_request_headers("not-configured", "ignored") == {}


def test_missing_or_malformed_catalog_fails_closed(tmp_path):
    missing = tmp_path / "missing.json"
    with pytest.raises(ProviderCatalogError, match="unavailable"):
        load_provider_catalog(missing)
    malformed = tmp_path / "bad.json"
    malformed.write_text("{")
    with pytest.raises(ProviderCatalogError, match="valid UTF-8 JSON"):
        load_provider_catalog(malformed)


def test_catalog_requires_exactly_one_local_default(tmp_path):
    source = __import__("pathlib").Path(__file__).parents[1] / "avrone" / "provider_catalog.json"
    raw = json.loads(source.read_text())
    raw["providers"][0]["is_default"] = False
    path = tmp_path / "providers.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ProviderCatalogError, match="exactly one default"):
        load_provider_catalog(path)

    raw["providers"][0]["is_default"] = True
    raw["providers"][1]["is_default"] = True
    path.write_text(json.dumps(raw))
    with pytest.raises(ProviderCatalogError, match="exactly one default"):
        load_provider_catalog(path)

    raw["providers"][1]["is_default"] = False
    raw["providers"][0]["is_default"] = False
    raw["providers"][2]["is_default"] = True
    path.write_text(json.dumps(raw))
    with pytest.raises(ProviderCatalogError, match="must be local"):
        load_provider_catalog(path)


@pytest.mark.parametrize("scope", [[], {}, None, 7, True])
def test_non_string_provider_scope_fails_with_catalog_error(tmp_path, scope):
    source = __import__("pathlib").Path(__file__).parents[1] / "avrone" / "provider_catalog.json"
    raw = json.loads(source.read_text())
    raw["providers"][0]["scope"] = scope
    path = tmp_path / "providers.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ProviderCatalogError, match="invalid scope"):
        load_provider_catalog(path)


@pytest.mark.parametrize(
    "base_url",
    [
        "https://api.x.ai:bad/v1",
        "https://api.x.ai:65536/v1",
        "https://[2001:db8::1/v1",
        "https://api.x.ai/v1\n",
    ],
)
def test_malformed_provider_urls_fail_with_catalog_error(tmp_path, base_url):
    source = __import__("pathlib").Path(__file__).parents[1] / "avrone" / "provider_catalog.json"
    raw = json.loads(source.read_text())
    raw["providers"][1]["base_url"] = base_url
    path = tmp_path / "providers.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ProviderCatalogError, match="base_url"):
        load_provider_catalog(path)

def test_local_scope_rejects_a_public_https_endpoint(tmp_path):
    source = __import__("pathlib").Path(__file__).parents[1] / "avrone" / "provider_catalog.json"
    raw = json.loads(source.read_text())
    raw["providers"][0]["base_url"] = "https://public.example/v1"
    path = tmp_path / "providers.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ProviderCatalogError, match="loopback or private"):
        load_provider_catalog(path)


def test_remote_http_override_is_rejected_but_private_http_is_allowed():
    from avrone.config import resolve_provider

    with pytest.raises(ValueError, match="remote model endpoints must use HTTPS"):
        resolve_provider("custom", base_url="http://public.example/v1", env={})
    name, url, _, _ = resolve_provider(
        "custom", base_url="http://192.168.10.12:11434/v1", env={}
    )
    assert name == "custom"
    assert url == "http://192.168.10.12:11434/v1"
