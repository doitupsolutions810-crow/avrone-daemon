"""Great Scale bridge: AVRONE peer of doitupsolutions810-crow/great-scale (public/residual.cjs).

A faithful Python port of the shared residual coordinate (same constants, same functions),
plus one additive channel that maps AVRONE's own verification evidence into it.

Descent CV finding (AVRONE v0.21): the Great Scale heat law heat(h) = h(1 - h) is exactly the
variance of a Bernoulli trial with success probability h. Take h = the observed failure
probability p of a check (a test, a gate, a concurrent operation) over N independent runs:

    S      = heat(p) = p(1 - p)          outcome variance of the check ("residual heat")
    4S     = 4p(1 - p) in [0, 1]         the logarithmic cascade coordinate (normalised variance)
    Psi    = CONE + S >= CONE = phi^-2   cone floor reached only by a deterministic check (p = 0 or 1)

So a deterministic suite sits exactly on the cone floor, and a flaky one carries residual heat that
peaks at p = 1/2 (S = 1/4, Psi = CONE + 1/4). A single green run cannot see that heat: the chance
one run exposes a defect of rate p is p itself, and N runs expose it with probability
1 - (1 - p)^N, so detecting it with confidence 1 - alpha needs N >= ln(alpha) / ln(1 - p).
This is why AVRONE's robustness lanes use repeated-iteration hammer tests rather than one run.

Two corollaries from the v0.21 measurements. (1) Heat is orientation-blind: heat(p) = heat(1 - p), so a
check that ALWAYS fails also sits on the cone floor (the container-reaper race was 200/200). As in the
upstream QGT descents, the local scalar cannot carry the sign; the snapshot adds a separate
`orientation` channel (pass / fail / mixed). (2) The rarest defects carry the least heat and cost the
most runs: p = 1/200 gives S ~ 0.005 (Psi within 0.005 of the floor) yet needs 598 runs for 95%.

Like the upstream repository, this is a mathematical embedding of measured evidence, not a
physical or empirical claim.
"""
from __future__ import annotations

import json
import math
from decimal import Decimal
import numbers
import operator
from typing import TYPE_CHECKING, Any

from .tools import Tool

if TYPE_CHECKING:  # pragma: no cover
    from .trinity import AgentContext

PHI = (1 + math.sqrt(5)) / 2
PHI_INV = PHI - 1
CONE = PHI_INV * PHI_INV  # phi^-2 ~ 0.381966
FIXED = 4.5
RESIDUAL_PARTITION = (4, 3, 1)
DUAL_ATLAS = {4: "Watch", 3: "Observer", 1: "Forward"}
MAX_RUNS = 10**9


def heat(h: float) -> float:
    """Residual heat p*(1-p), clamped to [0, 1]; NaN passes through.

    Orientation-blind only up to 1 ulp in binary floats: 1-(1-p) can double-round, so
    heat(p) == heat(1-p) exactly is a real-number statement, not a float one (agent-robust
    discovery, campaign 46349195841).
    """
    x = float(h)
    if math.isnan(x):  # round 55: min/max turned NaN into 1.0, i.e. "on the cone floor"; JS gives NaN
        return math.nan
    x = max(0.0, min(1.0, x))
    # Work from the shortest round-trippable decimal representation so values
    # such as 0.005 and 0.995 share the same complement exactly. This preserves
    # the orientation-blind Bernoulli variance without float-subtraction drift.
    probability = Decimal(str(x))
    complement = Decimal(1) - probability
    lower = min(probability, complement)
    return float(lower * (Decimal(1) - lower))


def residual_count(s: float) -> float:
    return 8 - 4 * s


def cascade_lambda(n: float) -> float:
    """phi^-n: the cascade decay per residual unit.

    |n| <= 1024: beyond that the double result is not representable, so raise a documented
    ValueError instead of a raw OverflowError (the JS twin yields Infinity there; the daemon
    is the reference, guards are documented defect fixes).
    """
    x = float(n)
    if not (abs(x) <= 1024):
        raise ValueError("cascade exponent |n| must be <= 1024")
    return PHI ** (-x)


def log_coordinate(s: float) -> float:
    return 4 * s


def psi(s: float) -> float:
    return CONE + s


def cone_compliant(s: float) -> bool:
    return psi(s) >= CONE - 1e-12


def atlas_role(block: int) -> str | None:
    return DUAL_ATLAS.get(block)


def from_topological_saturation(tau: float) -> dict[str, Any]:
    s = (1 - tau * tau) / 4
    return {"S": s, "n": residual_count(s), "lambda": cascade_lambda(residual_count(s)),
            "logCoord": log_coordinate(s), "psi": psi(s), "coneOk": cone_compliant(s), "tau": tau}


def soft_contract(x: float, k: float = 0.5) -> float:
    m = ((x % 9) + 9) % 9
    return FIXED + k * (m - FIXED)


# ---------------------------------------------------------------- additive evidence channel
def runs_to_detect(p: float, alpha: float = 0.05) -> int | None:
    """Smallest N with 1 - (1 - p)^N >= 1 - alpha. None when p == 0 (nothing to detect)."""
    # round 92: only real numbers; float("0.5") used to let a string through
    if any(isinstance(v, bool) or not isinstance(v, numbers.Real) for v in (p, alpha)):
        raise ValueError("need 0 <= p <= 1 and 0 < alpha < 1")
    try:
        p, alpha = float(p), float(alpha)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("need 0 <= p <= 1 and 0 < alpha < 1") from None
    if not (0 < alpha < 1) or not (0 <= p <= 1):
        raise ValueError("need 0 <= p <= 1 and 0 < alpha < 1")
    if p == 0:
        return None
    if p == 1:
        return 1
    # round 55: log(1 - p) loses most digits for a rare defect (p = 1e-9: 1 - p rounds); log1p is exact
    n = math.log(alpha) / math.log1p(-p)
    # round 92: a subnormal p (5e-324) made n = inf and math.ceil raised a raw OverflowError
    if not math.isfinite(n):
        raise ValueError("p is too small: the runs needed exceed any finite count")
    return max(1, math.ceil(n - 1e-12))


def evidence_snapshot(failures: int, runs: int, alpha: float = 0.05) -> dict[str, Any]:
    """Map `failures` out of `runs` independent executions of one check into the Great Scale."""
    if isinstance(failures, bool) or isinstance(runs, bool):
        raise ValueError("failures and runs must be integers")
    # round 92: int() truncated 2.5 failures to 2 and 10.9 runs to 10, and parsed "3"; only true
    # integers (int, numpy integers: anything operator.index accepts) are counts
    try:
        failures, runs = operator.index(failures), operator.index(runs)
    except TypeError:
        raise ValueError("failures and runs must be integers") from None
    if not (1 <= runs <= MAX_RUNS) or not (0 <= failures <= runs):
        raise ValueError("need 1 <= runs <= 1e9 and 0 <= failures <= runs")
    p = failures / runs
    s = heat(p)
    return {
        "failures": failures, "runs": runs, "p": p,
        "S": s, "variance": s, "logCoord": log_coordinate(s), "psi": psi(s), "cone": CONE,
        "coneOk": cone_compliant(s), "onConeFloor": s == 0.0,
        # heat is orientation-blind (heat(p) == heat(1-p)): an always-failing check sits on the cone
        # floor like an always-passing one, so correctness rides a separate signed channel.
        "orientation": "pass" if failures == 0 else ("fail" if failures == runs else "mixed"),
        "n": residual_count(s), "lambda": cascade_lambda(residual_count(s)),
        "singleRunDetect": p,
        # round 55: 1 - (1 - p)**runs cancels to noise for p near 1e-9; -expm1(runs * log1p(-p)) does not
        "detectInRuns": 1.0 if p == 1 else -math.expm1(runs * math.log1p(-p)),
        "runsFor95": runs_to_detect(p, alpha),
    }


def _fmt(snap: dict[str, Any]) -> str:
    n95 = snap["runsFor95"]
    return "\n".join([
        f"great_scale evidence: {snap['failures']}/{snap['runs']} failed  p={snap['p']:.6g}",
        f"S = heat(p) = p(1-p) = {snap['S']:.6g}   (Bernoulli outcome variance)",
        f"4S = {snap['logCoord']:.6g}   Psi = CONE + S = {snap['psi']:.6g}   CONE = phi^-2 = {CONE:.6f}",
        f"cone floor: {'yes (deterministic ' + snap['orientation'] + ')' if snap['onConeFloor'] else 'no (residual heat present)'}"
        f"   orientation: {snap['orientation']}",
        f"one run exposes it with prob {snap['singleRunDetect']:.4g}; these {snap['runs']} runs: "
        f"{snap['detectInRuns']:.4g}; runs for 95%: {'n/a' if n95 is None else n95}",
    ])


async def t_great_scale(ctx: "AgentContext", args: dict[str, Any]) -> str:
    try:
        if "h" in args and "runs" not in args:
            h = args["h"]
            if isinstance(h, bool) or not isinstance(h, (int, float)) or not math.isfinite(h) or not 0 <= h <= 1:
                return "ERROR: h must be a number in [0, 1]"
            s = heat(h)
            out = {"h": h, "S": s, "logCoord": log_coordinate(s), "psi": psi(s), "coneOk": cone_compliant(s)}
        else:
            alpha = args.get("alpha", 0.05)
            if isinstance(alpha, bool) or not isinstance(alpha, (int, float)) or not math.isfinite(alpha):
                return "ERROR: alpha must be a number in (0, 1)"
            f, r = args.get("failures", 0), args.get("runs")
            if any(isinstance(v, bool) or not isinstance(v, int) for v in (f, r)):
                return 'ERROR: give {"failures": int, "runs": int} or {"h": 0..1}'
            out = evidence_snapshot(f, r, float(alpha))
            fmt = args.get("format", "text")
            if not (isinstance(fmt, str) and fmt.strip().lower() == "json"):
                return _fmt(out)
    except OverflowError:  # h or alpha = a 400-digit int: math.isfinite/float() raised it raw
        return "ERROR: number out of range: h must be in [0, 1], alpha in (0, 1)"
    except ValueError as e:
        return f"ERROR: {e}"
    return json.dumps(out, sort_keys=True)


def register_greatscale_tools(registry) -> None:
    registry.register(Tool(
        "great_scale",
        "Map verification evidence into the Great Scale residual coordinate (peer of the great-scale repo): "
        "S = heat(p) = p(1-p) is the check's Bernoulli outcome variance, Psi = phi^-2 + S, plus how many runs "
        "are needed to expose a defect of that rate. Pure math, read-only.",
        '{"failures": int, "runs": int, "alpha"?: float, "format"?: "text"|"json"} or {"h": float}',
        t_great_scale, source="builtin"))
