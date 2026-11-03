# RFC 001 — nano router: one idea per file

Frozen snapshot of agent_serve/router.py @ 4121e83.
Regenerate via scripts/freeze_nano.py. Do not hand-edit.

Status: accepted · Tier: router-core · Date: 2026-11-03

## 1. Context

The first file a reviewer opens decides whether they keep reading. nanoGPT
works because the whole system fits in one sitting; the routing equivalent
should meet the same bar. At the same time the nano layer must stay honest
about scope: Karpathy's nano files each do ONE thing. A file that carries the
whole scorer is a compressed core wearing nano's clothes.

## 2. Decision

The routing thesis ships as two single-idea files:

1. `nano/nano_router.py` (<200 lines, stdlib only) — consistent hashing with
   bounded load (`add_node`, `remove_node`, `assign(key, load_map)`), the
   session affinity map (`get`, `set`, `invalidate`, explicit invalidation,
   never TTL), and the pure `score(state, *, alpha, beta, gamma)` with three
   terms: cache hits minus queue depth minus KV pressure.
2. `nano/nano_queue_externality.py` (<120 lines, stdlib only) — the fourth
   scorer term isolated on purpose: `externality(mu, lam) = 1 / (mu - lam)`
   and `routed_cost(service_demand, mu, lam) = demand * externality(...)`.

The queue-externality file makes the insight legible instead of buried, and
keeps file 1 readable in one sitting.

## 3. Hard constraints

- Stdlib only; dataclasses and plain functions; no inheritance.
- Every WHY comment earns its place: the 1.25 load factor (Google's empirical
  value; below one is impossible for a hash scheme under skew), sha256 over
  crc32 (cross-run determinism), 128 vnodes per node, explicit invalidation
  (a TTL hides the bug the invalidation surfaces), and the overflow walk's
  documented limitation (a single hot key bound to a node cannot be
  rebalanced by any hash scheme without rebinding, which defeats stickiness).
- Line budgets enforced by `make nano-parity` (a count check), not by reviewer
  patience.
- Measured claims only: the demo output pasted into the PR body is the first
  proof artifact; no other number appears in the diff.

## 4. Rejected alternatives

- One file with four scorer terms: the queue externality sinks below the
  reading bar and a hypothetical reader cannot reuse the idea.
- Behavior kept as a module reference: a frozen snapshot must be runnable
  (`uv run python nano/...`), otherwise documentation becomes archaeology.
- Publishing as a package: the nano layer is teaching code, not a library
  surface; the core lives in `agent_serve/`.

## 5. Verification gate

```
uv run python nano/nano_router.py
uv run python nano/nano_queue_externality.py
wc -l nano/nano_router.py nano/nano_queue_externality.py
make verify
```

## 6. Review

Recorded in `rfc/reviews/` when the PR opens, per the router-review skill
(adversary from a different model family; write scope `rfc/reviews/**` only).
