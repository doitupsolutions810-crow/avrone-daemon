import asyncio, os
os.environ.setdefault("AVRONE_LLM_MODE", "mock")
from avrone.jobqueue import JobQueue, Worker


def test_queue_retry_dead_and_durable(tmp_path):
    async def go():
        q = JobQueue(tmp_path / "j.db")
        calls = {"n": 0}

        async def flaky(kind, p):
            calls["n"] += 1
            if p.get("fail"):
                raise RuntimeError("node down")
            if calls["n"] == 1:
                raise RuntimeError("transient")
            return {"answer": p["task"].upper()}

        ok = await q.enqueue("run", {"task": "hi"}, max_attempts=3)
        bad = await q.enqueue("run", {"task": "x", "fail": True}, max_attempts=2)
        # make retries immediate for the test
        q._db.execute("UPDATE jobs SET lease_until=0")
        w = Worker(q, flaky, idle_s=0.01)
        w.start()
        for _ in range(400):
            q._db.execute("UPDATE jobs SET lease_until=0 WHERE status='queued'")
            s = await q.stats()
            if s.get("done") == 1 and s.get("dead") == 1:
                break
            await asyncio.sleep(0.02)
        await w.stop()
        assert (await q.get(ok))["result"] == {"answer": "HI"}
        assert (await q.get(bad))["status"] == "dead"
        # crash recovery: a 'running' job whose lease expired is reclaimed after reopen
        jid = await q.enqueue("run", {"task": "y"})
        await q.claim()
        q._db.execute("UPDATE jobs SET lease_until=0 WHERE id=?", (jid,))
        await q.close()
        q2 = JobQueue(tmp_path / "j.db")
        again = await q2.claim()
        assert again and again["id"] == jid and again["attempts"] == 2
        await q2.close()
    asyncio.run(go())


def test_inbox_reaches_live_agent(tmp_path, monkeypatch):
    from avrone.config import Settings
    from avrone.bootstrap import build_core, run_cleanups
    monkeypatch.setenv("AVRONE_RUNNER", "local")
    monkeypatch.setenv("AVRONE_WORKSPACE", str(tmp_path / "ws"))
    monkeypatch.setenv("AVRONE_DATA_DIR", str(tmp_path / "d"))

    async def go():
        core, cleanups = await build_core(Settings(), extras=False)
        seen = []
        orig = core._chat

        async def spy(messages, **kw):
            seen.append(messages[-1]["content"])
            if len(seen) == 1:  # while the agent is mid-run, the operator messages it
                recipient = next(iter(core.active))
                assert not core.message_agent(
                    recipient, "wrong run", "root/operator",
                    message_type="handoff", run_id="different-run"
                )
                assert not core.message_agent(
                    recipient, "bad type", "root/operator", message_type=[]
                )
                assert core.message_agent(
                    recipient, "also build api.py", "root/operator",
                    message_type="handoff", run_id="r1", message_id="test-handoff-1"
                )
            return await orig(messages, **kw)
        core._chat = spy
        await core.run_agent("r1", "Builder", "build app")
        events = core.codex.replay("r1")
        await run_cleanups(cleanups)
        return seen, events
    seen, events = asyncio.run(go())
    assert any("MESSAGE FROM root/operator: also build api.py [type: handoff]" in s for s in seen)
    received = [e for e in events if e.get("kind") == "agent.message_received"]
    assert len(received) == 1
    assert received[0]["data"]["message_id"] == "test-handoff-1"
    assert received[0]["data"]["message_type"] == "handoff"


def test_agent_dialogue_tools_only_address_live_same_run_peers():
    import json
    from types import SimpleNamespace
    from avrone.tools_extra import t_agent_message, t_agent_peers

    class Core:
        def __init__(self):
            self.active = {
                "Builder-1": {"run_id": "run-a", "status": "working", "role": "Builder",
                              "parent": "Lead-1", "depth": 1},
                "Reviewer-1": {"run_id": "run-a", "status": "working", "role": "Reviewer",
                               "parent": "Lead-1", "depth": 1},
                "Other-Run-1": {"run_id": "run-b", "status": "working", "role": "Researcher",
                                "parent": "Lead-2", "depth": 1},
                "Finished-1": {"run_id": "run-a", "status": "done", "role": "Writer",
                               "parent": "Lead-1", "depth": 1},
            }
            self.messages = []

        def message_agent(self, recipient, message, sender, **kwargs):
            self.messages.append((recipient, message, sender, kwargs))
            return True

    core = Core()
    ctx = SimpleNamespace(core=core, run_id="run-a", name="Builder-1")
    peers = json.loads(awaitable_result(t_agent_peers(ctx, {"format": "json"})))
    assert peers["count"] == 1
    assert peers["peers"][0]["name"] == "Reviewer-1"
    assert "task" not in peers["peers"][0]

    accepted = json.loads(awaitable_result(t_agent_message(ctx, {
        "recipient": "Reviewer-1", "message": "Please independently review the retry test.",
        "type": "review_request"
    })))
    assert accepted["status"] == "queued"
    assert core.messages[0][0] == "Reviewer-1"
    assert core.messages[0][2] == "Builder-1"
    assert core.messages[0][3]["run_id"] == "run-a"
    assert core.messages[0][3]["message_type"] == "review_request"

    cross_run = awaitable_result(t_agent_message(ctx, {
        "recipient": "Other-Run-1", "message": "This must not cross runs.", "type": "handoff"
    }))
    finished = awaitable_result(t_agent_message(ctx, {
        "recipient": "Finished-1", "message": "This peer is not live.", "type": "handoff"
    }))
    invalid_type = awaitable_result(t_agent_message(ctx, {
        "recipient": "Reviewer-1", "message": "Bad category.", "type": "secret_thought"
    }))
    assert cross_run.startswith("ERROR:")
    assert finished.startswith("ERROR:")
    assert invalid_type.startswith("ERROR:")
    assert len(core.messages) == 1


def awaitable_result(coro):
    import asyncio
    return asyncio.run(coro)
