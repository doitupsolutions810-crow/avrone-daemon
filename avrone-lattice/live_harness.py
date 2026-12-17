#!/usr/bin/env python3
"""End-to-end live harness: provision lattice, run live session, snapshot, report.
Replaces simulation with real shell/research execution."""
from __future__ import annotations
import asyncio, json, os, sys, time
from pathlib import Path

# ensure local imports work
sys.path.insert(0, str(Path(__file__).parent))
from session_runner import SessionRunner

WORK = Path("/tmp/avrone-lattice")
WORK.mkdir(parents=True, exist_ok=True)

async def main():
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--minutes", type=int, default=10)
    p.add_argument("--quick", action="store_true", help="2-minute smoke run")
    args = p.parse_args()
    mins = 2 if args.quick else args.minutes
    print(f"[harness] starting LIVE session, {mins} minutes, workdir={WORK}")
    runner = SessionRunner(duration_s=mins * 60, workdir=str(WORK))
    t0 = time.time()
    result = await runner.run()
    print(f"[harness] done in {time.time()-t0:.1f}s")
    print(json.dumps({k: v for k, v in result.items() if k != "edge_results"}, indent=2, default=str))
    print("\n=== LAST 10 EDGE RESULTS ===")
    for r in result.get("edge_results", [])[-10:]:
        print(f"  {r.get('edge'):22s} agent={r.get('agent'):10s} ok={r.get('ok')} {r.get('elapsed_s')}s")
    print("\n=== COLLUSION LOG (tail) ===")
    print(runner.monitor.render_collusion_log(25))
    snap = WORK / "SNAPSHOT_LIVE.md"
    if snap.exists():
        print(f"\n[harness] full snapshot written to {snap}")

if __name__ == "__main__":
    asyncio.run(main())
