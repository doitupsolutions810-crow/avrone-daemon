# Agent collusion synthesis

Cross-references of the squad's discoveries; drives the long-horizon implementation.

## agent-edge
- seeded run A exit: 1, seeded run B exit: 1, integration exit: 0

## agent-robust
- campaign exit: 1 (nonzero = at least one contract falsified: a DISCOVERY)

## Necessary changes (collated)

- [agent-edge] order/integration edge exposed in edge_a.log (see FAILED lines above)
- [agent-edge] order/integration edge exposed in edge_b.log (see FAILED lines above)
- [agent-robust] agent-robust falsified a pure contract (see falsifying examples above); fix the implementation or document the bound

Next: the lead implements the collated necessary changes coherently, one PR per concern, re-running this campaign after each.
