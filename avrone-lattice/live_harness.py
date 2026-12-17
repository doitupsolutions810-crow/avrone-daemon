#!/usr/bin/env python3
"""End-to-end live harness: provision lattice, run live session, snapshot, report.
Replaces simulation with real shell/research execution.
Bootstrap: resolves lattice dir from this file, normalizes cwd, guarantees
import paths and output locations regardless of where the runner starts."""
from __future__ import annotations
import asyncio, json, os, sys, time
from pathlib import Path

# --- bootstrap: make this file location-independent ---
HERE = Path(__file__).resolve().parent
LATTICE_DIR = HERE  # avrone-lattice/
REPO_ROOT = HERE.parent

# guarantee the lattice package is importable no matter the invocation cwd
if str(LATTICE_DIR) not in sys.path:
    sys.path.insert(0, str(LATTICE_DIR))

# normalize process cwd to the lattice dir so relative writes land predictably
os.makedirs(LATTICE_DIR, exist_ok=True)
os.makedirs(REPO_ROOT, exist_ok=True)
try:
    os.chdir(LATTICE_DIR)
except Exception:
    pass

from session_runner import SessionRunner  # noqa: E402

WORK = Path(os.environ.get("AVRONE_WORK_DIR", "/tmp/avrone-lattice"))
WORK.mkdir(parents=True, exist_ok=True)

# where artifacts must land for the Actions upload step (repo root)
ARTIFACT_DIR = REPO_ROOT


async def main():
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--minutes", type=int, default=10)
    p.add_argument("--duration", type=int, default=None, help="seconds override")
    p.add_argument("--quick", action="store_true", help="2-minute smoke run")
    p.add_argument("--smoke", action="store_true", help="alias for --quick")
    args = p.parse_args()
    if args.duration:
        mins = max(1, args.duration // 60)
    elif args.quick or args.smoke:
        mins = 2
    else:
        mins = args.minutes
    print(f"[harness] starting LIVE session, {mins} minutes, workdir={WORK}")
    print(f"[harness] lattice_dir={LATTICE_DIR} repo_root={REPO_ROOT} cwd={os.getcwd()}")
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

    # materialize artifacts at repo root for the Actions upload step
    snap_src = WORK / "SNAPSHOT_LIVE.md"
    if snap_src.exists():
        (ARTIFACT_DIR / "snapshot.md").write_text(snap_src.read_text())
        print(f"\n[harness] snapshot copied to {ARTIFACT_DIR / 'snapshot.md'}")
    collusion = {
        "duration_s": result.get("duration_s"),
        "eureka_count": result.get("eureka_log_count"),
        "edge_count": result.get("edge_cases_injected"),
        "agents": result.get("agents_created"),
        "edge_results": result.get("edge_results", [])[-20:],
        "collusion_tail": runner.monitor.render_collusion_log(40),
    }
    (ARTIFACT_DIR / "collusion_log.json").write_text(json.dumps(collusion, indent=2, default=str))
    print(f"[harness] collusion log written to {ARTIFACT_DIR / 'collusion_log.json'}")
    # also mirror thinking logs
    tdir = ARTIFACT_DIR / "thinking_logs"
    tdir.mkdir(exist_ok=True)
    for node in runner.monitor.nodes.values():
        (tdir / f"{node.name}.json").write_text(json.dumps(list(node.thinking_log), indent=2, default=str))


if __name__ == "__main__":
    asyncio.run(main())
