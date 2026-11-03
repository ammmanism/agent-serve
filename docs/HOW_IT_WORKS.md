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
  stays legible: the price of routing a task of service demand `s` to a
  backend B is `routed_cost(s, mu, lam) = (s + lam · externality(mu, lam))/mu`
  — the task's own work plus B's backlog per service slot, both divided by
  B's service rate, where `externality(mu, lam) = 1/(mu-lam)` is B's sojourn
  time per unit of capacity. The two terms scale with different quantities
  (per-unit demand vs per-request backlog), so which backend wins can flip
  with request length. The demo: X is the quiet slow engine (mu=12, lam=5),
  Y the deep fast engine (mu=100, lam=90). Naive backlog-sensitive routing
  ("least outstanding work") always picks X. A short request pays per
  request and X wins (0.0762 vs 0.0920 in the demo's units); a long request
  pays per unit of service through X's slow slots, and Y's rate wins despite
  its depth (0.3929 vs 0.1300).

The known failure mode is stated, not hidden: no hash scheme can rebalance a
single hot session that already dominates a node — only rebinding can, at the
cost of the affinity CHBL exists to protect. Weighted sticky and planned
affinity (the strategies/ layer) attack exactly that residue.

Run the pair with `uv run python nano/nano_router.py` and
`uv run python nano/nano_queue_externality.py`; CI enforces both plus line
budgets under `make nano-parity`.
