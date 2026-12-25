"""Durable per-agent memory namespaces: isolation, reload from disk, caps, concurrent saves."""
import asyncio
import json
import threading
from types import SimpleNamespace

import pytest

from avrone import memstore
from avrone import tools_extra as tx
from avrone.config import Settings
from avrone.tools import ToolRegistry


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for k in ("AVRONE_MEMORY_MAX_ENTRIES", "AVRONE_MEMORY_MAX_VALUE", "AVRONE_MEMORY_MAX_NAMESPACES"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def data(tmp_path):
    return tmp_path / "data"


def agent(data, name, **kw):
    s = Settings(workspace=data.parent / "ws", data_dir=data)
    core = SimpleNamespace(settings=s, codex=None)
    return SimpleNamespace(core=core, run_id="r1", name=name, depth=0, **kw)


def call(ctx, tool, **args):
    reg = ToolRegistry()
    tx.register_extra_tools(reg)
    return run(reg.call(ctx, tool, args))


def test_agent_namespace_is_stable_and_local():
    assert memstore.agent_namespace("Builder-3") == "builder"
    assert memstore.agent_namespace("Builder-17") == "builder"
    assert memstore.agent_namespace("Fact-Checker-2") == "fact-checker"
    assert memstore.agent_namespace("") == "agent"
    assert memstore.agent_namespace("???") == "agent"
    assert memstore.is_local("builder") and not memstore.is_local("fleet:edge/builder")


def test_namespaces_isolate(data):
    a, b = agent(data, "Builder-1"), agent(data, "Researcher-2")
    call(a, "memory_save", key="db", value="postgres")
    call(b, "memory_save", key="db", value="sqlite")
    assert "postgres" in call(a, "memory_recall", query="db") and "sqlite" not in call(a, "memory_recall", query="db")
    assert "sqlite" in call(b, "memory_recall", query="db") and "postgres" not in call(b, "memory_recall", query="db")
    call(b, "memory_save", key="only_b", value="x")
    assert "only_b" not in call(a, "memory_list") and "only_b" in call(b, "memory_list")
    assert call(agent(data, "Stranger-1"), "memory_recall") == "No memories saved yet."
    # a pinned namespace wins, but only if it is a local one (an agent can't pin into fleet:...)
    assert "postgres" in call(agent(data, "X-1", memory_namespace="builder"), "memory_recall")
    assert call(agent(data, "X-1", memory_namespace="fleet:edge/builder"), "memory_recall") == "No memories saved yet."


def test_namespaces_survive_reload(data):
    call(agent(data, "Builder-1"), "memory_save", key="plan", value="ship v2 friday")
    call(agent(data, "Builder-1"), "memory_save", key="plan", value="ship v2 monday")
    # "restart": brand-new store/context objects, and the per-process counter differs
    fresh = agent(data, "Builder-9")
    out = call(fresh, "memory_recall", query="plan")
    assert "monday" in out and "friday" not in out
    assert "namespace builder: 1/" in call(fresh, "memory_list")
    spaces = memstore.MemoryStore(data / "memory.jsonl").namespaces()
    assert set(spaces) == {"builder"} and spaces["builder"]["plan"]["agent"] == "Builder-1"


def test_legacy_records_load_into_agent_namespace(data):
    data.mkdir(parents=True)
    (data / "memory.jsonl").write_text(json.dumps({"key": "old", "value": "v", "ts": 1, "agent": "Worker-1"}) + "\n")
    assert "old" in call(agent(data, "Worker-4"), "memory_recall")
    assert call(agent(data, "Other-1"), "memory_recall") == "No memories saved yet."


def test_entry_cap_evicts_oldest_atomically(data, monkeypatch):
    monkeypatch.setenv("AVRONE_MEMORY_MAX_ENTRIES", "3")
    a = agent(data, "Builder-1")
    for i in range(5):
        call(a, "memory_save", key=f"k{i}", value=str(i))
    keys = set(memstore.MemoryStore(data / "memory.jsonl").load("builder"))
    assert keys == {"k2", "k3", "k4"}
    call(a, "memory_save", key="k4", value="updated")  # overwriting an existing key never evicts
    assert set(memstore.MemoryStore(data / "memory.jsonl").load("builder")) == {"k2", "k3", "k4"}
    # the cap is per namespace: another agent is unaffected
    call(agent(data, "Other-1"), "memory_save", key="z", value="1")
    assert len(memstore.MemoryStore(data / "memory.jsonl").load("builder")) == 3
    assert not list(data.glob(".memory.jsonl.*.tmp"))  # temp files from the atomic rewrite are gone


def test_value_cap_refuses(data, monkeypatch):
    monkeypatch.setenv("AVRONE_MEMORY_MAX_VALUE", "10")
    a = agent(data, "Builder-1")
    assert call(a, "memory_save", key="ok", value="0123456789") == "saved memory 'ok'"
    out = call(a, "memory_save", key="big", value="x" * 11)
    assert out.startswith("ERROR") and "cap is 10" in out
    assert "big" not in call(a, "memory_list")
    assert call(a, "memory_save", key="k" * 201, value="v").startswith("ERROR")


def test_env_knobs_are_clamped_to_hard_caps(monkeypatch):
    monkeypatch.setenv("AVRONE_MEMORY_MAX_ENTRIES", "999999999")
    monkeypatch.setenv("AVRONE_MEMORY_MAX_VALUE", "999999999")
    monkeypatch.setenv("AVRONE_MEMORY_MAX_NAMESPACES", "999999999")
    assert memstore.max_entries() == memstore.HARD_MAX_ENTRIES
    assert memstore.max_value() == memstore.HARD_MAX_VALUE
    assert memstore.max_namespaces() == memstore.HARD_MAX_NAMESPACES
    monkeypatch.setenv("AVRONE_MEMORY_MAX_ENTRIES", "0")
    monkeypatch.setenv("AVRONE_MEMORY_MAX_VALUE", "junk")
    assert memstore.max_entries() == 1 and memstore.max_value() == memstore.DEFAULT_MAX_VALUE


def test_namespace_cap(data, monkeypatch):
    monkeypatch.setenv("AVRONE_MEMORY_MAX_NAMESPACES", "2")
    call(agent(data, "A-1"), "memory_save", key="k", value="v")
    call(agent(data, "B-1"), "memory_save", key="k", value="v")
    out = call(agent(data, "C-1"), "memory_save", key="k", value="v")
    assert out.startswith("ERROR") and "namespace cap" in out
    assert call(agent(data, "A-1"), "memory_save", key="k2", value="v") == "saved memory 'k2'"


def test_concurrent_saves_do_not_corrupt(data):
    store_path = data / "memory.jsonl"
    data.mkdir(parents=True)

    def worker(n):
        st = memstore.MemoryStore(store_path)
        for i in range(40):
            st.save(f"agent{n}", f"k{i}", "v" * 50 + str(i))

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for line in store_path.read_text().splitlines():
        json.loads(line)  # every line intact
    spaces = memstore.MemoryStore(store_path).namespaces()
    assert {f"agent{n}" for n in range(6)} == set(spaces)
    assert all(len(spaces[f"agent{n}"]) == 40 for n in range(6))


def test_concurrent_async_tool_saves(data):
    ctxs = [agent(data, f"Role{n}-1") for n in range(4)]
    reg = ToolRegistry()
    tx.register_extra_tools(reg)

    async def go():
        await asyncio.gather(*(reg.call(c, "memory_save", {"key": f"k{i}", "value": "v"})
                               for c in ctxs for i in range(10)))
    run(go())
    spaces = memstore.MemoryStore(data / "memory.jsonl").namespaces()
    assert all(len(spaces[f"role{n}"]) == 10 for n in range(4))


def test_compaction_keeps_latest(data):
    st = memstore.MemoryStore(data / "memory.jsonl")
    for i in range(300):
        st.save("builder", "same", f"v{i}")
    lines = (data / "memory.jsonl").read_text().splitlines()
    assert len(lines) < 300  # superseded records were compacted away
    assert st.load("builder")["same"]["value"] == "v299"


def test_new_memory_records_have_stable_v1_provenance_fields(data):
    store = memstore.MemoryStore(data / "memory.jsonl")
    record = store.save(
        "builder", "decision", "use sqlite", agent="Builder-1", run_id="run-123",
        source_kind="agent_run", source_ref="run-123", confidence=0.9,
        sensitivity="private", provenance={"task": "database selection", "verified": True},
    )
    assert record["memory_version"] == 1
    assert len(record["record_id"]) == 36
    assert record["source_kind"] == "agent_run" and record["source_ref"] == "run-123"
    assert record["confidence"] == 0.9 and record["sensitivity"] == "private"
    assert store.load("builder")["decision"]["record_id"] == record["record_id"]


@pytest.mark.parametrize("fields", [
    {"source_kind": "unknown"},
    {"confidence": 1.5},
    {"confidence": True},
    {"sensitivity": "publicly-secret"},
    {"provenance": {"api_token": "must-not-enter-memory-metadata"}},
])
def test_invalid_memory_provenance_refused(data, fields):
    with pytest.raises(memstore.MemoryRefused):
        memstore.MemoryStore(data / "memory.jsonl").save("builder", "bad", "value", **fields)


def test_invalid_versioned_memory_row_is_ignored_but_legacy_still_loads(data):
    data.mkdir(parents=True)
    rows = [
        {"key": "legacy", "value": "still readable", "ts": 1, "agent": "Builder-1"},
        {"memory_version": 1, "record_id": "not-a-uuid", "ns": "builder",
         "key": "broken", "value": "ignore", "ts": 2, "source_kind": "agent_run",
         "confidence": 0.5, "sensitivity": "private"},
    ]
    (data / "memory.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    store = memstore.MemoryStore(data / "memory.jsonl")
    assert "legacy" in store.load("builder")
    assert "broken" not in store.load("builder")


def test_memory_recall_uses_confidence_and_provenance_filters(data):
    ctx = agent(data, "Researcher-1")
    call(ctx, "memory_save", key="low", value="python benchmark result",
         source_kind="import", confidence=0.2, sensitivity="private")
    call(ctx, "memory_save", key="high", value="python benchmark result",
         source_kind="agent_run", confidence=0.95, sensitivity="private")
    call(ctx, "memory_save", key="public", value="python public note",
         source_kind="user", confidence=0.8, sensitivity="public")
    out = call(ctx, "memory_recall", query="python")
    assert out.index("high") < out.index("low")
    assert "confidence=0.95" in out
    assert "confidence=0.20" in out

    high_only = call(ctx, "memory_recall", query="python", min_confidence=0.9)
    assert "high" in high_only and "low" not in high_only
    agent_only = call(ctx, "memory_recall", query="python", source_kind="agent_run")
    assert "high" in agent_only and "public" not in agent_only
    public_only = call(ctx, "memory_recall", query="python", sensitivity="public")
    assert "public" in public_only and "high" not in public_only


def test_memory_recall_never_exposes_restricted_records(data):
    ctx = agent(data, "Researcher-1")
    call(ctx, "memory_save", key="safe", value="ordinary finding",
         source_kind="agent_run", sensitivity="private")
    call(ctx, "memory_save", key="classified", value="restricted finding",
         source_kind="system", sensitivity="restricted")
    out = call(ctx, "memory_recall")
    assert "ordinary finding" in out
    assert "restricted finding" not in out and "classified" not in out
    assert "restricted memories cannot be recalled" in call(
        ctx, "memory_recall", sensitivity="restricted"
    )


@pytest.mark.parametrize("args", [
    {"min_confidence": True},
    {"min_confidence": 10 ** 1000},
    {"min_confidence": 1.1},
    {"min_confidence": float("nan")},
    {"source_kind": "unknown"},
    {"source_kind": []},
    {"sensitivity": "top-secret"},
    {"sensitivity": {}},
    {"query": "x" * 4001},
])
def test_memory_recall_rejects_malformed_filters(data, args):
    out = call(agent(data, "Researcher-1"), "memory_recall", **args)
    assert out.startswith("ERROR:")


def test_memory_recall_does_not_trust_unversioned_provenance_fields(data):
    data.mkdir(parents=True, exist_ok=True)
    path = data / "memory.jsonl"
    legacy = {
        "ns": memstore.agent_namespace("Researcher-1"),
        "key": "legacy", "value": "keep private",
        "ts": 10, "agent": "Researcher-1",
        # These fields are not authoritative without memory_version=1.
        "sensitivity": "public", "confidence": 1.0, "source_kind": "user",
    }
    path.write_text(json.dumps(legacy) + "\n")
    out = call(agent(data, "Researcher-1"), "memory_recall")
    assert "legacy" in out
    assert "[legacy; confidence=0.50; sensitivity=private]" in out


@pytest.mark.parametrize("field,value", [
    ("source_kind", []),
    ("source_kind", {}),
    ("sensitivity", []),
    ("sensitivity", {}),
])
def test_versioned_memory_rows_with_unhashable_provenance_are_ignored(data, field, value):
    data.mkdir(parents=True, exist_ok=True)
    path = data / "memory.jsonl"
    record = {
        "memory_version": memstore.MEMORY_VERSION,
        "record_id": "123e4567-e89b-12d3-a456-426614174000",
        "ns": "builder",
        "key": "malformed",
        "value": "must not crash the loader",
        "ts": 10,
        "source_kind": "agent_run",
        "confidence": 0.5,
        "sensitivity": "private",
        "provenance": {},
    }
    record[field] = value
    path.write_text(json.dumps(record) + "\\n")
    # A malformed foreign/persisted record is ignored; it cannot crash recall.
    assert memstore.MemoryStore(path).load("builder") == {}
