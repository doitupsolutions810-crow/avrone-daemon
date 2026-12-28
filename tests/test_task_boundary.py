import asyncio
import json

from avrone.config import Settings
from avrone.codex import Codex
from avrone.sovereign import LocalRunner
from avrone.tools import Tool, ToolRegistry
from avrone.trinity import TrinityCore, _task_boundary_policies


class ScriptLLM:
    def __init__(self, replies):
        self.replies = list(replies)

    async def chat(self, messages, **kwargs):
        return self.replies.pop(0) if self.replies else '{"final":"done"}'


def _core(tmp_path, replies):
    settings = Settings()
    settings.data_dir = tmp_path / "data"
    settings.workspace = tmp_path / "workspace"
    settings.max_steps = 4
    registry = ToolRegistry()
    calls = []

    async def execute(ctx, args):
        calls.append(args.get("text"))
        return "executed"

    registry.register(Tool("echo", "record text", '{"text": str}', execute,
                           schema={"required": {"text": "str"}}))
    core = TrinityCore(settings, ScriptLLM(replies), LocalRunner(settings), Codex(settings.data_dir),
                       tools=registry)
    return core, calls


def test_policy_extracts_only_unique_sibling_markers():
    subtasks = [
        {"role": "AgentA", "focus": 'Use print("AVRONE_AGENT_A_MARKER_001") exactly once and reference AVRONE_COMMON_MARKER_001.'},
        {"role": "AgentB", "focus": 'Use print("AVRONE_AGENT_B_MARKER_001") exactly once and reference AVRONE_COMMON_MARKER_001.'},
        {"role": "Shared", "focus": "Also reference AVRONE_COMMON_MARKER_001 and do not execute it."},
    ]
    policies = _task_boundary_policies(subtasks)
    assert "AVRONE_AGENT_A_MARKER_001" in policies[0]["owned"]
    assert policies[0]["forbidden"]["AVRONE_AGENT_B_MARKER_001"] == "AgentB"
    assert "AVRONE_AGENT_A_MARKER_001" not in policies[0]["forbidden"]
    assert all("AVRONE_COMMON_MARKER_001" not in p["forbidden"] for p in policies)


def test_cross_assigned_marker_is_blocked_and_reported(tmp_path):
    core, calls = _core(tmp_path, [
        json.dumps({"tool": "echo", "args": {"text": "AVRONE_AGENT_A_MARKER_001"}}),
        '{"final":"Both agents succeeded."}',
    ])
    result = asyncio.run(core.run_agent(
        "boundary-cross", "AgentB", "test", focus="Use AVRONE_AGENT_B_MARKER_001 exactly once.",
        forbidden_markers={"AVRONE_AGENT_A_MARKER_001": "AgentA"},
        owned_markers=("AVRONE_AGENT_B_MARKER_001",), boundary_exact_once=True))
    assert result == "Both agents succeeded."
    assert calls == []
    events = core.codex.replay("boundary-cross")
    violation = next(e for e in events if e["kind"] == "task.boundary.violation")
    assert violation["data"]["reason"] == "sibling_marker"
    assert violation["data"]["blocked"] is True
    audit = next(e for e in events if e["kind"] == "task.boundary.agent_audit")
    assert audit["data"]["missing"] == ["AVRONE_AGENT_B_MARKER_001"]


def test_exact_once_marker_repeat_is_blocked(tmp_path):
    own = "AVRONE_AGENT_A_MARKER_001"
    core, calls = _core(tmp_path, [
        json.dumps({"tool": "echo", "args": {"text": own}}),
        json.dumps({"tool": "echo", "args": {"text": own}}),
        '{"final":"done"}',
    ])
    result = asyncio.run(core.run_agent(
        "boundary-repeat", "AgentA", "test", focus=f"Use {own} exactly once.",
        owned_markers=(own,), boundary_exact_once=True))
    assert result == "done"
    assert calls == [own]
    violations = [e for e in core.codex.replay("boundary-repeat")
                  if e["kind"] == "task.boundary.violation"]
    assert len(violations) == 1 and violations[0]["data"]["reason"] == "marker_reused"


def test_explicit_python_exact_once_policy_extracts_expected_tool():
    subtasks = [{"role": "AgentA", "focus": 'Call the Python tool exactly once with print("AVRONE_AGENT_A_MARKER_001").'}]
    policy = _task_boundary_policies(subtasks, "Agent A must call the Python tool exactly once.")[0]
    assert policy["exact_once"] is True
    assert policy["expected_tool"] == "python"


def test_exact_once_expected_tool_blocks_any_second_tool(tmp_path):
    own = "AVRONE_AGENT_A_MARKER_001"
    core, calls = _core(tmp_path, [
        json.dumps({"tool": "python", "args": {"code": f'print("{own}")'}}),
        json.dumps({"tool": "echo", "args": {"text": "extra work"}}),
        '{"final":"done"}',
    ])
    core.tools.register(Tool("python", "execute Python", '{"code": str}',
                             lambda ctx, args: _python_result(args),
                             schema={"required": {"code": "str"}}))
    result = asyncio.run(core.run_agent(
        "boundary-once-tool", "AgentA", "test", focus=f"Call the Python tool exactly once with {own}.",
        owned_markers=(own,), boundary_exact_once=True, boundary_expected_tool="python"))
    assert result == "done"
    assert calls == []
    events = core.codex.replay("boundary-once-tool")
    violations = [e for e in events if e["kind"] == "task.boundary.violation"]
    assert len(violations) == 1 and violations[0]["data"]["reason"] == "unexpected_tool"


def _python_result(args):
    return f"$ python3 snippet.py\n[exit 0]\n{args['code']}"


def test_explicit_python_tool_can_be_recovered_from_original_task():
    subtasks = [{"role": "AgentA", "focus": "Execute the assigned code and return the output."}]
    policy = _task_boundary_policies(subtasks, "Agent A must call the Python tool exactly once.")[0]
    assert policy["exact_once"] is True
    assert policy["expected_tool"] == "python"



def test_explicit_agent_sections_are_preserved_without_planner():
    from avrone.trinity import _explicit_agent_subtasks
    task = (
        'Coordinate two workers. Agent A must call the Python tool exactly once with code '
        'print("AVRONE_AGENT_A_NET_MARKER_001"). '
        'Agent B must call the Python tool exactly once with code '
        'print("AVRONE_AGENT_B_NET_MARKER_001").'
    )
    parts = _explicit_agent_subtasks(task, 2)
    assert [p["role"] for p in parts] == ["AGENT_A", "AGENT_B"]
    assert "AVRONE_AGENT_A_NET_MARKER_001" in parts[0]["focus"]
    assert "AVRONE_AGENT_B_NET_MARKER_001" not in parts[0]["focus"]
    assert "AVRONE_AGENT_B_NET_MARKER_001" in parts[1]["focus"]
    assert "AVRONE_AGENT_A_NET_MARKER_001" not in parts[1]["focus"]
