"""Persistent named-agent profiles, thread logs and hostile-input boundaries."""
import os
import sqlite3
import stat
import threading
from pathlib import Path

import pytest

from avrone.agent_profiles import (
    AgentProfileStore, BASE_SETS, MAX_ACTIVE_PROFILES, ProfileError,
)


@pytest.fixture
def store(tmp_path):
    return AgentProfileStore(tmp_path / "data")


def test_create_profile_is_stable_and_defaults_to_researcher(store):
    profile = store.create_profile("Field Researcher")
    assert profile["id"].startswith("agent-")
    assert profile["base_set"] == "researcher"
    assert profile["instructions"] == ""
    assert store.get_profile(profile["id"]) == profile
    assert set(BASE_SETS) >= {"researcher", "analyst", "builder", "reviewer", "tutor", "synthesizer"}


def test_profile_updates_and_archive_preserve_identity_and_threads(store):
    profile = store.create_profile("Engineer", "builder", "Prefer small commits")
    thread = store.create_thread(profile["id"], "Release plan")
    store.add_message(thread["id"], "user", "Review release risks", "run-1")
    store.add_message(thread["id"], "assistant", "I found three risks.", "run-1")
    changed = store.update_profile(profile["id"], {"name": "Release Engineer", "base_set": "reviewer"})
    assert changed["name"] == "Release Engineer" and changed["id"] == profile["id"]
    assert store.archive_profile(profile["id"])
    assert store.get_profile(profile["id"]) is None
    assert store.get_profile(profile["id"], include_archived=True)["archived"] is True
    assert store.get_thread(thread["id"])["profile_id"] == profile["id"]
    assert len(store.thread_messages(thread["id"])) == 2


@pytest.mark.parametrize("name", ["", "  ", "A\x00B", "x" * 65, "bad\nname"])
def test_invalid_names_are_refused(store, name):
    with pytest.raises(ProfileError):
        store.create_profile(name)


def test_invalid_base_set_and_oversized_instructions_are_refused(store):
    with pytest.raises(ProfileError):
        store.create_profile("Agent", "superuser")
    with pytest.raises(ProfileError):
        store.create_profile("Agent", "researcher", "x" * 8001)


def test_duplicate_active_names_are_case_insensitive(store):
    store.create_profile("Researcher")
    with pytest.raises(ProfileError, match="already uses"):
        store.create_profile("researcher")
    archived = store.create_profile("Second")
    store.archive_profile(archived["id"])
    assert store.create_profile("SECOND")["name"] == "SECOND"


def test_unknown_fields_and_bad_updates_are_refused(store):
    profile = store.create_profile("Analyst")
    with pytest.raises(ProfileError):
        store.update_profile(profile["id"], {"capabilities": ["shell"]})
    with pytest.raises(ProfileError):
        store.update_profile(profile["id"], {"base_set": "root"})


def test_thread_messages_are_persisted_bounded_and_ordered(store, tmp_path):
    profile = store.create_profile("Tutor", "tutor")
    thread = store.create_thread(profile["id"])
    store.add_message(thread["id"], "user", "First question")
    store.add_message(thread["id"], "assistant", "First answer")
    store.add_message(thread["id"], "user", "Second question")
    reopened = AgentProfileStore(tmp_path / "data")
    messages = reopened.thread_messages(thread["id"], limit=2)
    assert [m["content"] for m in messages] == ["First answer", "Second question"]
    assert reopened.list_threads(profile["id"])[0]["title"] == "First question"


def test_archived_threads_reject_appends(store):
    profile = store.create_profile("Reviewer", "reviewer")
    thread = store.create_thread(profile["id"])
    assert store.archive_thread(thread["id"])
    with pytest.raises(ProfileError):
        store.add_message(thread["id"], "user", "must not append")


def test_concurrent_profile_creation_is_serialized(tmp_path):
    errors = []
    ids = []
    barrier = threading.Barrier(6)

    def create(n):
        try:
            local = AgentProfileStore(tmp_path / "data")
            barrier.wait()
            item = local.create_profile(f"Agent {n}")
            ids.append(item["id"])
        except Exception as exc:  # surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=create, args=(n,)) for n in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert len(set(ids)) == 6


def test_active_profile_limit_can_be_exercised_without_100_database_writes(store, monkeypatch):
    import avrone.agent_profiles as profiles
    monkeypatch.setattr(profiles, "MAX_ACTIVE_PROFILES", 1)
    store.create_profile("One")
    with pytest.raises(ProfileError, match="limit reached"):
        store.create_profile("Two")



def test_profile_database_and_wal_sidecars_are_private(tmp_path):
    root = tmp_path / "private-data"
    store = AgentProfileStore(root)
    store.create_profile("Private Researcher")

    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    lock_path = root / ".agent_profiles.init.lock"
    assert stat.S_IMODE(lock_path.stat().st_mode) == 0o600

    holder = sqlite3.connect(store.path)
    try:
        assert holder.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        store.create_profile("Second Profile")
        sidecars = [
            Path(str(store.path) + suffix)
            for suffix in ("-wal", "-shm", "-journal")
        ]
        present = [path for path in sidecars if path.exists()]
        assert present
        assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in present)
    finally:
        holder.close()


def test_profile_database_rejects_symlink_and_hardlink(tmp_path):
    symlink_root = tmp_path / "symlink-data"
    symlink_root.mkdir()
    outside = tmp_path / "outside.sqlite3"
    outside.write_bytes(b"not a profile database")
    os.symlink(outside, symlink_root / "agent_profiles.sqlite3")
    with pytest.raises(ProfileError):
        AgentProfileStore(symlink_root)

    hardlink_root = tmp_path / "hardlink-data"
    hardlink_root.mkdir()
    original = hardlink_root / "agent_profiles.sqlite3"
    original.write_bytes(b"not a profile database")
    os.link(original, hardlink_root / "second-link.sqlite3")
    with pytest.raises(ProfileError):
        AgentProfileStore(hardlink_root)
