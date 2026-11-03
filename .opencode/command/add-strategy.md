---
description: Scaffold a new routing strategy — new file, unit tests, wiring, and one matrix row — following the repo's single-idea and evidence rules.
---

Scaffold a new routing strategy end to end:

1. Create `strategies/<name>.py` with a pure strategy function (no I/O, no
   globals, no hidden mutable state) and a docstring that names the ONE idea
   the strategy embodies.
2. Create `tests/property/test_<name>.py` using hypothesis: the property that
   must hold for every input (e.g. affinity stability under no-invalidation,
   bound preservation under skew) is pinned before wiring.
3. Wire the strategy into the router selection point and add exactly one row
   to the strategy matrix (`make bench` must pick it up on the next run).
4. Update the strategy matrix row coverage in `.opencode/command/run-matrix.md`
   and the README's list of strategies.

Rules the scaffold cannot violate: no third-party deps, no edits outside
strategies/ + tests/ + the one wiring file, and every number appearing in the
PR body must point at a committed artifact under `bench/data/`.
