# agent-robust report (hypothesis falsification campaign)

- run: https://github.com/doitupsolutions810-crow/avrone-daemon/actions/runs/46349195841
- campaign exit: 1 (nonzero = at least one contract falsified: a DISCOVERY)

```text
>       assert gs.heat(p) == 0.0
E       assert 0.25 == 0.0
>       assert gs.heat(p) == gs.heat(1 - p)
E       assert 0.20845108696677525 == 0.20845108696677522
    assert gs.cascade_lambda(n) == gs.PHI ** (-n)
        assert n is not None and n >= 1
>       assert 1 - (1 - p) ** n >= a - 1e-9
E       assert (1 - ((1 - 0.5) ** 1)) >= (0.75 - 1e-09)
>           assert gs.runs_to_detect(p1) <= gs.runs_to_detect(p2)
E           assert 11 <= 5
FAILED tools/agent_robust_fuzz.py::test_heat_clamps_outside_unit_interval - assert 0.25 == 0.0
FAILED tools/agent_robust_fuzz.py::test_heat_orientation_blind_exact - assert 0.20845108696677525 == 0.20845108696677522
FAILED tools/agent_robust_fuzz.py::test_cascade_lambda_matches_phi_power - OverflowError: (34, 'Numerical result out of range')
FAILED tools/agent_robust_fuzz.py::test_runs_to_detect_detects_at_alpha - assert (1 - ((1 - 0.5) ** 1)) >= (0.75 - 1e-09)
FAILED tools/agent_robust_fuzz.py::test_runs_to_detect_monotone - assert 11 <= 5
 +    where <function runs_to_detect at 0x7f5ba48d4b80> = gs.runs_to_detect
Failing test case: test_runs_to_detect_monotone(
    p1=0.25,
    p2=0.5,
)

You can reproduce this test case by temporarily adding @reproduce_failure('6.170.24', b'ACg/0AAAAAAAACg/4AAAAAAAAA==') as a decorator on your test function
5 failed, 11 passed in 3.41s
```
NECESSARY: agent-robust falsified a pure contract (see falsifying examples above); fix the implementation or document the bound
