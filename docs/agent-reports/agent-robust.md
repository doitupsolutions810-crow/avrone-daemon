# agent-robust report (hypothesis falsification campaign)

- run: https://github.com/doitupsolutions810-crow/avrone-daemon/actions/runs/51733480223
- campaign exit: 1 (nonzero = at least one contract falsified: a DISCOVERY)

```text
        assert n is not None and n >= 1
>       assert 1 - (1 - p) ** n >= (1 - a) - 1e-9
E       assert (1 - ((1 - 1e-09) ** 693147181)) >= ((1 - 0.5) - 1e-09)
FAILED tools/agent_robust_fuzz.py::test_runs_to_detect_detects_at_alpha - assert (1 - ((1 - 1e-09) ** 693147181)) >= ((1 - 0.5) - 1e-09)
FAILED tools/agent_robust_fuzz.py::test_runs_to_detect_detects_at_alpha - assert (1 - ((1 - 1e-09) ** 693147181)) >= ((1 - 0.5) - 1e-09)
Failing test case: test_runs_to_detect_detects_at_alpha(
    p=1e-09,
    a=0.5,
)

You can reproduce this test case by temporarily adding @reproduce_failure('6.179.0', b'ACg+ES4L6CbWlSg/4AAAAAAAAA==') as a decorator on your test function
1 failed, 17 passed in 2.34s
```
NECESSARY: agent-robust falsified a pure contract (see falsifying examples above); fix the implementation or document the bound
