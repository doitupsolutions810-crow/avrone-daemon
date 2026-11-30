# agent-edge report (ordering + integration edges)

- run: https://github.com/doitupsolutions810-crow/avrone-daemon/actions/runs/46349195841
- seeded run A exit: 1, seeded run B exit: 1, integration exit: 0

## edge_a.log
```text
FAILED tests/test_master_prompt.py::test_committed_prompt_is_current - AssertionError: run: python tools/make_master_prompt.py (clean build differs at char 9939: committed 'make_master_prompt.py\n│   ├── model_bench.py\n├── plugins/\n│ ' vs clean 'agent_robust_fuzz.py\n│   ├── make_master_prompt.py\n│   ├── m')
-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ============================
FAILED tests/test_master_prompt.py::test_committed_prompt_is_current - AssertionError: run: python tools/make_master_prompt.py (clean build differs at char 9939: committed 'make_master_prompt.py\n│   ├── model_bench.py\n├── plugins/\n│ ' vs clean 'agent_robust_fuzz.py\n│   ├── make_master_prompt.py\n│   ├── m')
1 failed, 11820 passed, 318 skipped, 64 warnings in 359.49s (0:05:59)
```
NECESSARY: order/integration edge exposed in edge_a.log (see FAILED lines above)

## edge_b.log
```text
FAILED tests/test_master_prompt.py::test_committed_prompt_is_current - AssertionError: run: python tools/make_master_prompt.py (clean build differs at char 9939: committed 'make_master_prompt.py\n│   ├── model_bench.py\n├── plugins/\n│ ' vs clean 'agent_robust_fuzz.py\n│   ├── make_master_prompt.py\n│   ├── m')
-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ============================
FAILED tests/test_master_prompt.py::test_committed_prompt_is_current - AssertionError: run: python tools/make_master_prompt.py (clean build differs at char 9939: committed 'make_master_prompt.py\n│   ├── model_bench.py\n├── plugins/\n│ ' vs clean 'agent_robust_fuzz.py\n│   ├── make_master_prompt.py\n│   ├── m')
1 failed, 11820 passed, 318 skipped, 21 warnings in 345.38s (0:05:45)
```
NECESSARY: order/integration edge exposed in edge_b.log (see FAILED lines above)

## edge_int.log
```text
    from starlette.testclient import TestClient as TestClient  # noqa

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
46 passed, 316 skipped, 11777 deselected, 1 warning in 17.57s
```

