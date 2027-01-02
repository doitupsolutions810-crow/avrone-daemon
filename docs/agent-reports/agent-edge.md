# agent-edge report (ordering + integration edges)

- run: https://github.com/doitupsolutions810-crow/avrone-daemon/actions/runs/53299584403
- seeded run A exit: 1, seeded run B exit: 1, integration exit: 0

## edge_a.log
```text
FAILED tests/test_master_prompt.py::test_committed_prompt_is_current - AssertionError: run: python tools/make_master_prompt.py (clean build differs at char 2537: committed 'container.py        Persistent, per-agent containers ("agent' vs clean '_profiles.py        User-defined agent profiles and durable ')
FAILED tests/test_round58_api_and_pack_loop_stalls.py::test_agent_pack_tools_keep_the_loop_responsive - AssertionError: (0.3041992849999815, 0.4766587139999956)
FAILED tests/test_round58_api_and_pack_loop_stalls.py::test_agent_pack_tools_keep_the_loop_responsive - AssertionError: (0.3041992849999815, 0.4766587139999956)
assert False
 +  where False = _stall_ok(0.3041992849999815, 0.4766587139999956)
2 failed, 11962 passed, 318 skipped, 64 warnings in 435.85s (0:07:15)
```
NECESSARY: order/integration edge exposed in edge_a.log (see FAILED lines above)

## edge_b.log
```text
FAILED tests/test_master_prompt.py::test_committed_prompt_is_current - AssertionError: run: python tools/make_master_prompt.py (clean build differs at char 2537: committed 'container.py        Persistent, per-agent containers ("agent' vs clean '_profiles.py        User-defined agent profiles and durable ')
-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
=========================== short test summary info ============================
FAILED tests/test_master_prompt.py::test_committed_prompt_is_current - AssertionError: run: python tools/make_master_prompt.py (clean build differs at char 2537: committed 'container.py        Persistent, per-agent containers ("agent' vs clean '_profiles.py        User-defined agent profiles and durable ')
1 failed, 11963 passed, 318 skipped, 21 warnings in 418.17s (0:06:58)
```
NECESSARY: order/integration edge exposed in edge_b.log (see FAILED lines above)

## edge_int.log
```text
    from starlette.testclient import TestClient as TestClient  # noqa

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
46 passed, 316 skipped, 11920 deselected, 1 warning in 21.08s
```

