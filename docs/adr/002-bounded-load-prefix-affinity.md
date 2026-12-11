# ADR 002 — Bounded-load prefix affinity for KV cache reuse

- Status: Accepted (implemented in PR #23, `src/agent_serve/routing/prefix_affinity.py`)
- Date: 2026-12-11

## Context

Multi-turn agents resend a growing conversation each turn. The shared
system/tool prefix is identical across turns and across sessions of the
same cohort, so routing a session to the worker that already holds its
prefix in KV cache avoids recomputing that prefix. But pure hash
stickiness has a failure mode: bursty hotspot cohorts concentrate on
their ring owners (the classic consistent-hashing hot-set problem),
trading token savings for queueing collapse on a few workers.

Artifact convention in this repo: `bench/data/` or `bench/baselines/`
for benchmark artifacts. This decision's simulation artifact is
`benchmarks/results/prefix_affinity.csv` (regenerate:
`python benchmarks/sim_prefix_affinity.py`).

## Decision

Route by a normalized Prefix Key — sha256 over the system prompt, the
sorted tool schemas, and the optional session prefix — onto a
consistent-hashing ring, with **bounded-load spillover** (the Google
CHBL scheme already frozen in `agent_serve/consistent_hash.py`):
route to the primary ring owner unless its in-flight load exceeds
`ceil(max_load_factor * total_in_flight / healthy_workers)`
(default factor 1.25), then walk clockwise to the first under-loaded
healthy worker. Sessions additionally pin to their first worker in a
bounded LRU+TTL affinity store; member health is explicit
(`HEALTHY` / `DRAINING` / `UNHEALTHY`) with graceful drain (existing
pins finish in place, no new assignments) and hard removal (pins
dropped). In-flight slots are held through `lease`/`release` context
managers so counters cannot leak on errors.

## Measured tradeoff (simulator, PR #23 artifact)

Identical traffic (500 multi-turn trajectories, 6 workers, bounded LRU
KV caches, hotspot cohort) under four strategies:

| policy | kv_prefix_hit_rate_pct | p95_worker_load_imbalance |
| ------ | ---------------------- | ------------------------- |
| round_robin | 29.3952 | 1.0008 |
| least_connections | 28.6686 | 1.0098 |
| consistent_hash_unbounded | 43.3182 | 3.2236 |
| agent_serve_prefix_affinity | 86.5862 | 1.3350 |

- Round-robin and least-connections balance load by construction but
  scatter each session across workers, so warm prefixes are rarely
  resident where a turn lands.
- Unbounded hashing buys cache locality with imbalance: under the
  hotspot cohort the primary owners absorb the herd
  (imbalance 3.2236 is the worst of the four).
- Bounded-load affinity keeps most of the locality while capping the
  herd's effect: highest hit rate of the four with imbalance contained
  near the load-balanced policies' range, at the cost of occasionally
  spilling a turn to a colder worker.

## Consequences

- Positive: hot cohorts degrade into spillover, not overload; worker
  add/drain remaps only the affected arc (chaos-tested); session pins
  give turn-to-turn determinism even as the ring breathes.
- Costs: spillover turns pay a cold-prefix recompute; the affinity
  store is state that must be bounded (LRU+TTL, by contract in
  AGENTS.md); the load bound is a heuristic — the factor is tunable,
  and the right value depends on queueing costs the simulator models
  only approximately.
- The frozen production ring in `agent_serve/consistent_hash.py` keeps
  its byte-identical CHBL walk; the new router mirrors the algorithm
  with configurable vnodes and health states rather than editing the
  frozen region.

## Alternatives considered

- **Round-robin / least-connections:** simplest, load-fair, cache-blind;
  rejected as the primary policy (still the right fallback shape for
  prefix-free traffic).
- **Unbounded consistent hashing:** cache-friendly per session but
  hotspot-fragile, as measured above; rejected.
- **Power-of-two-choices on prefix hash:** spreads hot keys across two
  candidates — reasonable, but abandons the single-owner determinism
  that session pinning and drain semantics rely on; not adopted.

## Evidence

- Implementation: `src/agent_serve/routing/prefix_affinity.py`;
  simulator `benchmarks/sim_prefix_affinity.py`; figure
  `assets/prefix_cache_hit_rate.png`.
- Tests: `tests/test_prefix_affinity.py` (stickiness, spillover,
  remapping, accounting) and chaos scenarios 2–3 in
  `tests/chaos/test_agent_chaos.py` (worker crash, thundering herd).
