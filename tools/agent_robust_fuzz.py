"""agent-robust: hypothesis-driven edge-case campaign over the platform's pure contracts.

DISCOVERY PROTOCOL: every falsified property below is a DISCOVERY to be fixed or documented,
never silently weakened. Runs offline: no network, no model calls, no real sockets.

Campaign 46349195841 corrections: the detection guarantee is against 1-alpha (alpha is the
MISS probability), monotonicity of runs_to_detect is NON-INCREASING in p (a bigger defect needs
fewer runs), heat's orientation-blindness holds to ~1 ulp in floats (pinned as such), and
cascade_lambda's documented domain is |n| <= 1024 (guarded in the implementation).
"""
from __future__ import annotations

import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from avrone import greatscale as gs
from avrone.bridge import safe_run_id
from avrone.jobqueue import _id_ok

finite = st.floats(allow_nan=False, allow_infinity=False, width=64)
prob = st.floats(min_value=0.0, max_value=1.0, allow_nan=False, width=64)
p_open = st.floats(min_value=1e-9, max_value=1 - 1e-9, allow_nan=False, width=64)
alpha = st.floats(min_value=0.02, max_value=0.98, allow_nan=False, width=64)


@given(p=prob)
def test_heat_bounded_on_unit_interval(p):
    assert -1e-12 <= gs.heat(p) <= 0.25 + 1e-12


@given(p=st.floats(min_value=-5, max_value=5, allow_nan=False))
def test_heat_clamps_outside_unit_interval(p):
    if p <= 0 or p >= 1:
        assert gs.heat(p) == 0.0
    else:
        assert 0.0 <= gs.heat(p) <= 0.25 + 1e-12


@given(p=prob)
def test_heat_orientation_blind_to_one_ulp(p):
    # float reality: 1-(1-p) can double-round; the twin contract pins a tolerance, not identity
    assert abs(gs.heat(p) - gs.heat(1 - p)) <= 4 * math.ulp(0.25)


def test_heat_nan_passthrough():
    assert math.isnan(gs.heat(float("nan")))


@given(s=st.floats(min_value=0, max_value=1, allow_nan=False))
def test_psi_on_or_above_cone(s):
    assert gs.psi(s) >= gs.CONE - 1e-15


@given(s=finite)
def test_psi_exact_affine(s):
    assert gs.psi(s) == gs.CONE + s


@given(s=finite)
def test_log_coordinate_exact(s):
    assert gs.log_coordinate(s) == 4 * s


@given(n=st.floats(min_value=-1024, max_value=1024, allow_nan=False))
def test_cascade_lambda_matches_phi_power(n):
    assert gs.cascade_lambda(n) == gs.PHI ** (-n)


@given(n=st.one_of(st.floats(min_value=-1e6, max_value=-1025),
                   st.floats(min_value=1025, max_value=1e6)))
def test_cascade_lambda_raises_outside_documented_domain(n):
    with pytest.raises(ValueError):
        gs.cascade_lambda(n)


def test_cascade_lambda_rejects_nan():
    with pytest.raises(ValueError):
        gs.cascade_lambda(float("nan"))


@given(p=p_open, a=alpha)
@settings(max_examples=300, deadline=None)
def test_runs_to_detect_detects_at_alpha(p, a):
    n = gs.runs_to_detect(p, a)
    assert n is not None and n >= 1
    # alpha is the MISS probability: after n runs the miss chance is (1-p)^n <= alpha
    # Use the stable complement: 1 - (1-p)**n loses significant digits when p is rare.
    detected = -math.expm1(n * math.log1p(-p))
    assert detected >= (1 - a) - 1e-12
    if n > 1:
        prior = -math.expm1((n - 1) * math.log1p(-p))
        assert prior < (1 - a) + 1e-12


@given(p1=p_open, p2=p_open)
@settings(max_examples=200, deadline=None)
def test_runs_to_detect_tiny_probability_regression():
    # The original direct-power oracle loses ~1e-8 here even though the stable
    # probability is above 0.5. The chosen run count is the conservative ceiling.
    assert gs.runs_to_detect(1e-9, 0.5) == 693147181


@given(p1=p_open, p2=p_open)
@settings(max_examples=200, deadline=None)
def test_runs_to_detect_non_increasing_in_p(p1, p2):
    # a bigger defect needs FEWER runs (campaign 46349195841 falsified the wrong direction)
    if p1 <= p2:
        assert gs.runs_to_detect(p1) >= gs.runs_to_detect(p2)


@given(tau=st.floats(min_value=0, max_value=1, allow_nan=False))
def test_topological_saturation_identity(tau):
    snap = gs.from_topological_saturation(tau)
    assert abs(snap["S"] - (1 - tau * tau) / 4) < 1e-12
    assert snap["coneOk"] is True


@given(f=st.integers(min_value=0, max_value=500), r=st.integers(min_value=1, max_value=500))
@settings(max_examples=300, deadline=None)
def test_evidence_snapshot_invariants(f, r):
    if f > r:
        return
    snap = gs.evidence_snapshot(f, r)
    assert snap["orientation"] == ("pass" if f == 0 else ("fail" if f == r else "mixed"))
    assert 0 <= snap["S"] <= 0.25 + 1e-12
    p = f / r
    if 0 < p < 1:
        assert abs(snap["detectInRuns"] - (-math.expm1(r * math.log1p(-p)))) < 1e-6
        assert snap["runsFor95"] == gs.runs_to_detect(p)


SAFE = "abcdefghijklmnopqrstuvwxyz0123456789._-"
safe_ids = st.text(alphabet=SAFE, min_size=1, max_size=40).filter(
    lambda s: not s.startswith(".") and not s.endswith("-wave1"))


@given(s=safe_ids)
def test_safe_run_id_unchanged_for_already_safe_ids(s):
    assert safe_run_id(s) == s


@given(s=st.text(min_size=1, max_size=80))
def test_safe_run_id_idempotent_and_bounded(s):
    once = safe_run_id(s)
    assert once != ""
    assert len(once) <= 92
    assert safe_run_id(once) == once


def test_jobqueue_id_ok_contract():
    assert _id_ok("run-8") is True
    assert _id_ok("\ud800") is False  # lone surrogate: sqlite cannot bind it
    assert _id_ok(None) is False
    assert _id_ok(123) is False


@given(j=st.text(alphabet=st.characters(min_codepoint=0xD800, max_codepoint=0xDFFF), min_size=1))
def test_jobqueue_id_ok_rejects_every_lone_surrogate(j):
    assert _id_ok(j) is False
