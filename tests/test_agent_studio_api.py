"""API coverage for named agents, their saved chats, memory and speech configuration."""
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def studio_client(tmp_path, monkeypatch):
    from avrone import server
    monkeypatch.delenv("AVRONE_FLEET_TOKEN", raising=False)
    monkeypatch.setattr(server.settings, "workspace", tmp_path / "workspace")
    monkeypatch.setattr(server.settings, "data_dir", tmp_path / "data")
    with TestClient(server.app) as client:
        yield client


def test_profiles_memory_threads_and_archive(studio_client):
    created = studio_client.post("/api/agent-profiles", json={
        "name": "Evidence Analyst", "base_set": "analyst",
        "instructions": "Prefer primary sources and explicit uncertainty."
    })
    assert created.status_code == 200
    profile = created.json()["profile"]
    assert profile["base_set"] == "analyst"
    assert profile["id"].startswith("agent-")

    listed = studio_client.get("/api/agent-profiles").json()
    assert any(item["id"] == profile["id"] for item in listed["profiles"])
    assert "researcher" in listed["base_sets"]

    duplicate = studio_client.post("/api/agent-profiles", json={"name": "evidence analyst"})
    assert duplicate.status_code == 422

    saved = studio_client.post(
        f"/api/agent-profiles/{profile['id']}/memory",
        json={"key": "source/url", "value": "Check publication dates and source provenance."},
    )
    assert saved.status_code == 200 and saved.json()["saved"] is True
    memory = studio_client.get(f"/api/agent-profiles/{profile['id']}/memory").json()
    assert memory["items"][0]["key"] == "source/url"
    assert "source provenance" in memory["items"][0]["value"]

    thread = studio_client.post(
        f"/api/agent-profiles/{profile['id']}/threads",
        json={"title": "Research workflow"},
    ).json()["thread"]
    details = studio_client.get(f"/api/threads/{thread['id']}").json()
    assert details["thread"]["profile_id"] == profile["id"]
    assert details["messages"] == []

    deleted = studio_client.delete(f"/api/agent-profiles/{profile['id']}/memory?key=source%2Furl")
    assert deleted.status_code == 200
    archived = studio_client.delete(f"/api/agent-profiles/{profile['id']}")
    assert archived.status_code == 200
    assert studio_client.get("/api/agent-profiles").json()["profiles"] == []
    # Archiving intentionally leaves durable thread and memory evidence in storage.
    assert studio_client.get(f"/api/threads/{thread['id']}").status_code == 200


def test_agent_chat_reuses_stable_profile_identity_and_thread_context(studio_client, monkeypatch):
    from avrone import server

    profile = studio_client.post("/api/agent-profiles", json={"name": "Research Partner"}).json()["profile"]
    calls = []

    class FakeCodex:
        def emit(self, *args, **kwargs):
            calls.append(("event", args, kwargs))

    class FakeCore:
        codex = FakeCodex()

        def _lessons_block(self, run_id, task):
            return "DURABLE-LESSON: previously verified context."

        async def run_agent(self, *args, **kwargs):
            calls.append(("agent", args, kwargs))
            return "A grounded answer."

    fake = FakeCore()
    monkeypatch.setitem(server.state, "core", fake)

    first = studio_client.post("/api/chat", json={
        "message": "Start a research thread.",
        "mode": "agent",
        "agent_profile_id": profile["id"],
    })
    assert first.status_code == 200, first.text
    first_json = first.json()
    assert first_json["thread_id"]
    assert first_json["agent_profile_id"] == profile["id"]
    first_agent_call = [entry for entry in calls if entry[0] == "agent"][-1]
    assert first_agent_call[2]["agent_id"] == profile["id"]
    assert "DURABLE-LESSON" in first_agent_call[2]["context_pack"]

    second = studio_client.post("/api/chat", json={
        "message": "Continue from our last exchange.",
        "mode": "agent",
        "agent_profile_id": profile["id"],
        "thread_id": first_json["thread_id"],
    })
    assert second.status_code == 200, second.text
    second_agent_call = [entry for entry in calls if entry[0] == "agent"][-1]
    assert second_agent_call[2]["agent_id"] == profile["id"]
    assert "Start a research thread." in second_agent_call[2]["context_pack"]

    thread = studio_client.get(f"/api/threads/{first_json['thread_id']}").json()
    assert [m["role"] for m in thread["messages"]] == ["user", "assistant", "user", "assistant"]
    assert thread["messages"][-1]["content"] == "A grounded answer."
    assert "cannot grant tools" in second_agent_call[2]["system"]


def test_agent_mode_rejects_empty_message(studio_client):
    profile = studio_client.post("/api/agent-profiles", json={"name": "Empty Input Guard"}).json()["profile"]
    response = studio_client.post("/api/chat", json={
        "message": "   ", "mode": "agent", "agent_profile_id": profile["id"],
    })
    assert response.status_code == 422
    assert "must not be empty" in response.json()["detail"]

@pytest.mark.parametrize("body,status", [
    ({"message": "x", "mode": "agent"}, 400),
    ({"message": "x", "mode": "chat", "agent_profile_id": "agent-abcd"}, 400),
    ({"message": "x", "mode": "agent", "agent_profile_id": "missing-profile"}, 404),
])
def test_agent_mode_requires_valid_profile_binding(studio_client, body, status):
    response = studio_client.post("/api/chat", json=body)
    assert response.status_code == status


def test_research_feed_is_bounded_and_returns_lessons(studio_client, monkeypatch):
    from avrone import server
    from avrone.memstore import MemoryStore
    store = MemoryStore(server.settings.data_dir / "memory.jsonl")
    store.save("lessons", "research-1", "A verified result.", agent="Analyst", kind="finding",
               task="Research topic", run_id="run-1")
    result = studio_client.get("/api/research?limit=1")
    assert result.status_code == 200
    data = result.json()
    assert len(data["items"]) == 1
    assert data["items"][0]["value"] == "A verified result."


def test_voice_status_and_missing_elevenlabs_configuration(studio_client, monkeypatch):
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    monkeypatch.delenv("AVRONE_ELEVENLABS_API_KEY", raising=False)
    monkeypatch.delenv("AVRONE_ELEVENLABS_VOICE_ID", raising=False)
    status = studio_client.get("/api/voice/status")
    assert status.status_code == 200
    assert status.json()["browser_speech"] is True
    assert status.json()["elevenlabs"] is False
    speak = studio_client.post("/api/voice/speak", json={"text": "Hello."})
    assert speak.status_code == 503

def test_studio_is_separate_and_dashboard_is_preserved(studio_client):
    dashboard = studio_client.get("/")
    studio = studio_client.get("/studio")

    assert dashboard.status_code == 200
    assert 'id="chat"' in dashboard.text
    assert 'href="/studio"' in dashboard.text

    assert studio.status_code == 200
    assert '<span>AGENT STUDIO</span>' in studio.text
    assert 'src="/static/agent-studio.js"' in studio.text
    assert 'href="/static/agent-studio.css"' in studio.text


@pytest.mark.asyncio
async def test_concurrent_runs_for_one_profile_are_serialized(studio_client, monkeypatch):
    import asyncio
    from starlette.requests import Request
    from avrone import server

    profile = studio_client.post("/api/agent-profiles", json={"name": "Serial Agent"}).json()["profile"]
    active = 0
    peak = 0

    class FakeCodex:
        def emit(self, *args, **kwargs):
            pass

    class FakeCore:
        codex = FakeCodex()

        def _lessons_block(self, run_id, task):
            return ""

        async def run_agent(self, *args, **kwargs):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.05)
            active -= 1
            return "Serialized answer."

    monkeypatch.setitem(server.state, "core", FakeCore())
    request = Request({
        "type": "http", "method": "POST", "scheme": "http", "path": "/api/chat",
        "raw_path": b"/api/chat", "query_string": b"", "headers": [],
        "client": ("127.0.0.1", 43210), "server": ("127.0.0.1", 8710),
        "http_version": "1.1",
    })

    async def send(message):
        body = server.ChatIn(message=message, mode="agent", agent_profile_id=profile["id"])
        return await server.chat(body, request, None)

    first, second = await asyncio.gather(
        send("First concurrent request"),
        send("Second concurrent request"),
    )
    assert first["answer"] == second["answer"] == "Serialized answer."
    assert first["thread_id"] != second["thread_id"]
    assert peak == 1

    first_history = await asyncio.to_thread(
        server._agent_profile_store().thread_messages, first["thread_id"], 10,
    )
    second_history = await asyncio.to_thread(
        server._agent_profile_store().thread_messages, second["thread_id"], 10,
    )
    assert [row["role"] for row in first_history] == ["user", "assistant"]
    assert [row["role"] for row in second_history] == ["user", "assistant"]
