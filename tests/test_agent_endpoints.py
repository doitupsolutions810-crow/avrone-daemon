"""Agent profile API security and persistence tests."""
import json
import os
import stat

from fastapi import HTTPException
from fastapi.testclient import TestClient

from avrone import server


def test_agent_api_is_gated_and_persists_in_private_data_dir(tmp_path, monkeypatch):
    admin_token = "agent-endpoint-test-token-0123456789"

    async def fake_build_core(settings):
        return object(), []

    def fake_require_local(request, token):
        if token != admin_token:
            raise HTTPException(401, "Bad admin token")

    monkeypatch.setattr(server, "build_core", fake_build_core)
    monkeypatch.setattr(server, "require_local", fake_require_local)
    monkeypatch.setattr(server.settings, "data_dir", tmp_path / "data")

    with TestClient(server.app) as client:
        assert client.get("/api/agents").status_code == 401
        headers = {"x-admin-token": admin_token}
        created = client.post(
            "/api/agents",
            headers=headers,
            json={
                "name": "Atlas",
                "profile": "Researcher",
                "instructions": "Research, cite sources, and report uncertainty.",
                "tools": ["web_search", "github_search"],
            },
        )
        assert created.status_code == 201, created.text
        record = created.json()
        assert record["status"] == "registered"
        assert record["memory_namespace"] == f"agent:{record['id']}"

        listed = client.get("/api/agents", headers=headers)
        assert listed.status_code == 200 and len(listed.json()) == 1
        stored = client.get(f"/api/agents/{record['id']}", headers=headers)
        assert stored.status_code == 200

        chat = client.post(
            f"/api/agents/{record['id']}/chat",
            headers=headers,
            json={"message": "Run the evidence review."},
        )
        assert chat.status_code == 200
        assert chat.json()["status"] == "stored_not_executed"

        logs = client.get(f"/api/agents/{record['id']}/logs", headers=headers)
        assert logs.status_code == 200
        assert logs.json()[0]["content"] == "Run the evidence review."

        db_path = tmp_path / "data" / "agents" / "avrone_agents.sqlite3"
        info = db_path.stat()
        assert stat.S_ISREG(info.st_mode)
        assert stat.S_IMODE(info.st_mode) == 0o600
        assert db_path.parent.stat().st_mode & 0o777 == 0o700


def test_agent_api_rejects_unbounded_instructions_and_log_limits(tmp_path, monkeypatch):
    admin_token = "agent-endpoint-test-token-0123456789"

    async def fake_build_core(settings):
        return object(), []

    def fake_require_local(request, token):
        if token != admin_token:
            raise HTTPException(401, "Bad admin token")

    monkeypatch.setattr(server, "build_core", fake_build_core)
    monkeypatch.setattr(server, "require_local", fake_require_local)
    monkeypatch.setattr(server.settings, "data_dir", tmp_path / "data")

    with TestClient(server.app) as client:
        headers = {"x-admin-token": admin_token}
        response = client.post(
            "/api/agents",
            headers=headers,
            json={"name": "Huge", "profile": "Builder", "instructions": "x" * 4001},
        )
        assert response.status_code == 422
        assert client.get("/api/agents/not-real/logs?limit=0", headers=headers).status_code == 422
