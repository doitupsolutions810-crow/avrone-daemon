#!/usr/bin/env python3
"""Edge-case tests for the LIVE harness itself."""
import asyncio, os, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from shell_gateway import ShellGateway
from research_tools import ResearchTools
from lattice_core import LatticeMonitor, AgentNode, NodeState
from session_runner import EDGE_CASES, SessionRunner

def test_shell_gateway_blocks_denylist():
    sg = ShellGateway(workdir=Path("/tmp/avrone-lattice-test"))
    os.makedirs("/tmp/avrone-lattice-test", exist_ok=True)
    e = sg.execute("test", "rm -rf /")
    assert not e.allowed and "BLOCKED" in e.stderr

def test_shell_gateway_allows_python():
    sg = ShellGateway(workdir=Path("/tmp/avrone-lattice-test"))
    e = sg.execute("test", "python3 -c 'print(42)'")
    assert e.allowed and e.exit_code == 0 and "42" in e.stdout

def test_shell_gateway_auto_fix_missing_module():
    sg = ShellGateway(workdir=Path("/tmp/avrone-lattice-test"))
    e = sg.execute("test", "python3 -c 'import not_a_real_module_xyz'", timeout=30)
    # may or may not have network; either way it must not crash
    assert e.allowed
    assert e.auto_fixed or e.exit_code != 0

def test_research_unreachable():
    rt = ResearchTools()
    r = rt.scrape_url("http://127.0.0.1:1/nope")
    assert "error" in r

def test_research_ddg_live():
    rt = ResearchTools()
    r = rt.web_search("python asyncio", 2)
    assert isinstance(r, list)
    # network may be unavailable in CI; just ensure no crash
    assert all( isinstance(x, dict) for x in r)

def test_edge_case_catalog_nonempty():
    assert len(EDGE_CASES) >= 10
    kinds = {ec["kind"] for ec in EDGE_CASES}
    assert "shell" in kinds and "research" in kinds

def test_monitor_registers_and_snapshots():
    m = LatticeMonitor()
    n = AgentNode(agent_id="abc", name="T", role="tester", instructions="x")
    m.register(n)
    n.think("hello")
    n.eureka("found it", {"k": 1})
    s = m.snapshot()
    assert s["node_count"] == 1 and s["eurekas"] == 1

def test_quick_session_smoke():
    """2-minute live smoke: must complete without crashing."""
    async def _run():
        r = SessionRunner(duration_s=15, workdir="/tmp/avrone-lattice-smoke")
        return await r.run()
    result = asyncio.run(_run())
    assert result["node_count"] >= 4
    assert result["edge_cases_injected"] >= 1
    assert "duration_s" in result

if __name__ == "__main__":
    import pytest
    raise SystemExit(pytest.main([__file__, "-v"]))
