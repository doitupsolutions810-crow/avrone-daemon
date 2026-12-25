# agent-edge report (ordering + integration edges)

- run: https://github.com/doitupsolutions810-crow/avrone-daemon/actions/runs/51728065017
- seeded run A exit: 1, seeded run B exit: 1, integration exit: 0

## edge_a.log
```text
FAILED tests/test_master_prompt.py::test_committed_prompt_is_current - AssertionError: run: python tools/make_master_prompt.py (clean build differs at char 4195: committed 'txspawn.py              Context-rich sub-agent spawning (ctx' vs clean 'ontracts.py             AVRONE adapter for the shared execut')
-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ============================
FAILED tests/test_master_prompt.py::test_committed_prompt_is_current - AssertionError: run: python tools/make_master_prompt.py (clean build differs at char 4195: committed 'txspawn.py              Context-rich sub-agent spawning (ctx' vs clean 'ontracts.py             AVRONE adapter for the shared execut')
1 failed, 11843 passed, 318 skipped, 64 warnings in 347.78s (0:05:47)
```
NECESSARY: order/integration edge exposed in edge_a.log (see FAILED lines above)

## edge_b.log
```text
FAILED tests/test_master_prompt.py::test_committed_prompt_is_current - AssertionError: run: python tools/make_master_prompt.py (clean build differs at char 4195: committed 'txspawn.py              Context-rich sub-agent spawning (ctx' vs clean 'ontracts.py             AVRONE adapter for the shared execut')
-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ============================
FAILED tests/test_master_prompt.py::test_committed_prompt_is_current - AssertionError: run: python tools/make_master_prompt.py (clean build differs at char 4195: committed 'txspawn.py              Context-rich sub-agent spawning (ctx' vs clean 'ontracts.py             AVRONE adapter for the shared execut')
1 failed, 11843 passed, 318 skipped, 21 warnings in 340.74s (0:05:40)
```
NECESSARY: order/integration edge exposed in edge_b.log (see FAILED lines above)

## edge_int.log
```text
    from starlette.testclient import TestClient as TestClient  # noqa

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
46 passed, 316 skipped, 11800 deselected, 1 warning in 18.58s
```

