# HOW IT WORKS

## 1. The routing thesis in two runnable files

Open these in order; each reads in ten minutes and runs with no dependencies:

- `nano/nano_router.py` — consistent hashing with **bounded load** (CHBL).
  Three ideas, each one paragraph of code away from the WHY:
  1. **Bounded-load ring.** A new assignment walks the hash ring clockwise
     past nodes already at their load bound. Bound = average per node times
     1.25 (Google's empirical value — the docstring says why not 1.0 or
     1.5). Hashing is sha256-keyed so two runs agree byte for byte; the
     demo proves it: same seed, same assignments, every time.
  2. **Session affinity with explicit invalidation.** No TTL. A TTL turns a
     routing bug into background cache churn; explicit invalidation turns it
     into a crash-or-fix event. This is the same principle as the core
     router's epoch invalidation, at teaching scale.
  3. **The pure scorer.** `score = hit - queue - kv pressure`; frozen input
     dataclass, no I/O, no hidden state. A purely functional scorer can be
     replayed from traces, unit-tested against Hypothesis, and — in the
     production core — imported by the simulator rather than copied.
- `nano/nano_queue_externality.py` — the missing scorer term, isolated so it
  stays legible: the cost of routing to a backend is the *increase in
  service demand that backend will experience, weighted by its current
  congestion*. Backend X with the shallower queue but near-saturation arrival
  rate loses to backend Y with a deeper queue and slack — for a long
  request. The demo prints it: X costs 4 units, Y costs less than 1, purely
  because Y has slack and X has none.

The known failure mode is stated, not hidden: no hash scheme can rebalance a
single hot session that already dominates a node — only rebinding can, at the
cost of the affinity CHBL exists to protect. Weighted sticky and planned
affinity (the strategies/ layer) attack exactly that residue.

Run the pair with `uv run python nano/nano_router.py` and
`uv run python nano/nano_queue_externality.py`; CI enforces both plus line
budgets under `make nano-parity`.
