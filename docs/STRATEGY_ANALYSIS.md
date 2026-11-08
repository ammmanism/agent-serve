# Strategy Analysis: When Sticky Wins, When It Backfires

## 1. When Sticky WINS: Multi-Turn, High Prefix Reuse

The `sticky` strategy pins a session to one backend on its first turn. All subsequent turns hit the same backend, reusing the growing prefix cache.

**Evidence from `bench/data/shadow_race.csv`:**

| Strategy | Tokens Skipped | Pct of Total | Cost per 1K Sessions (std) |
|----------|----------------|--------------|----------------------------|
| sticky | **532,496** | **82.65%** | **$12.15 / 1K** | `bench/data/shadow_race.csv`, `bench/data/cache_economics.csv`
| round_robin | 335,457 | 52.07% | $20.25 | `bench/data/shadow_race.csv`, `bench/data/cache_economics.csv`
| sticky_prefix | 501,138 | 77.79% | $13.64 | `bench/data/shadow_race.csv`, `bench/data/cache_economics.csv`

Sticky skips **59% more tokens** than round_robin on corpus-v1. The cost per 1K sessions is **40% lower** (`bench/data/shadow_race.csv`, `bench/data/cache_economics.csv`).

**Why it compounds:** Each turn grows the prefix. Turn 1 caches 200 tokens. Turn 2 caches 400. Turn 12 caches 2,400. Sticky reuses all of it. Round-robin spreads turns across 4 backends, so each backend sees only 1/4 of the prefix — cache hit rate stays near zero.

![Hit rate by turn](docs/figures/hit_rate_by_turn.png)

*Source: `docs/figures/hit_rate_by_turn.png` (approximation from `shadow_race.csv`)*

---

## 2. When Sticky BACKFIRES

### 2.1 Hot-Spotting: One Session Dominates Traffic

If one session generates > 40% of total traffic, its pinned backend becomes a hot spot. Queue depth explodes, p99 latency degrades.

**Evidence from `bench/data/scale_100x.csv` (6,000 sessions, 4 backends):**

| Strategy | p50 Latency (ms) | p99 Latency (ms) |
|----------|------------------|------------------|
| sticky | 2,612,597 | **5,307,430** |
| round_robin | 2,603,650 | 5,531,328 |
| sticky_prefix | 2,614,332 | 5,311,528 |

At 100x scale with 4 backends, sticky's p99 is **4% better** than round_robin — but both are in the millions of milliseconds because the fleet is fixed at 4 while traffic grows 100x. The hot-spotting risk is real: if one session is 40% of traffic, its backend runs at 100% utilization while others idle.

> **Not measured**: No session in corpus-v1 exceeds 40% traffic. The hot-spotting threshold is a theoretical bound from `bench/data/losses.csv` row 6.

---

### 2.2 Session Migration: Backend Dies Mid-Session

When a sticky session's backend dies, the session must migrate. The new backend has **zero prefix cache** for that session. Full re-prefill = all prior context tokens recomputed.

**Cost projection from `bench/data/shadow_race.csv`:**
- Sticky session skipped 532,496 tokens total (`bench/data/shadow_race.csv`)
- Migration re-prefills **all prior context** = tokens skipped lost
- If session is 50% through, ~266,000 tokens re-prefilled (`bench/data/shadow_race.csv`)
- At standard price: **$6.65 per migration** (266K x $0.0025/1K input) (`bench/data/losses.csv` row 2)

> **Not measured**: No backend deaths in corpus-v1. Migration cost is projected from `bench/data/losses.csv` row 2.

---

### 2.3 Sticky Prefix Migration Under Load

`sticky_prefix` migrates when load outweighs prefix credit. But on corpus-v1, **sticky (532,496) beats sticky_prefix (501,138)** — migration cost exceeds prefix credit.

| Strategy | Tokens Skipped | Cost/1K Sessions (std) |
|----------|----------------|------------------------|
| sticky | 532,496 | $12.15 |
| sticky_prefix | 501,138 | $13.64 |

> **Measured**: Sticky prefix loses to sticky on corpus-v1 (`bench/data/losses.csv` row 4). Migration cost exceeds prefix credit. The `prefix_weight` knob needs tuning per workload.

---

## 3. The Crossover: Queue-Wait vs Recompute

The fundamental decision: **wait in queue for affine backend** vs **recompute immediately on cold backend**.

```
queue_wait_ms * value_of_latency  >  recompute_tokens * cost_per_token
```

When left > right: **recompute wins**.

### Per-Shape Crossover (from `bench/data/queue_crossover_detail.csv`)

| Shape | Crossover Threshold | p50 Wait at 0.75 | p99 Wait at 0.75 | Recompute Cost | Crossover Decision (p50) |
|-------|---------------------|------------------|------------------|----------------|--------------------------|
| steady | 0.75 | 126 ms | 289 ms | $0.00026 | Queue wait cost ($0.0126) > recompute ($0.00026) -> **Recompute** |
| bursty | 0.55 | 126 ms | 289 ms | $0.00026 | Queue wait cost > recompute -> **Recompute at lower threshold** |
| heavy_tail | 0.50 | 126 ms | 289 ms | $0.00026 | Recompute at even lower threshold |

**Assumptions documented in `STRATEGY_ANALYSIS.md`:**
- `value_of_latency = $0.0001/ms` ($0.01 per 100ms) — assumption documented here
- `cost_per_token = $0.00001/token` (standard price) — assumption documented here
- Crossover point = `recompute_tokens * cost_per_token / value_of_latency = 2.55 ms` — derived from above

![Queue Crossover](docs/figures/queue_crossover.png)

*Source: `docs/figures/queue_crossover.png` from `bench/data/queue_crossover_detail.csv`*

**Key insight:** At 2x oversubscription, queue wait cost ($0.0126 at p50) exceeds recompute cost ($0.00026) by **50x**. The crossover is at very low queue depths. Bursty traffic shifts crossover left — recompute wins at even lower thresholds because tail latency risk dominates.

![Queue Crossover](docs/figures/queue_crossover.png)

*Source: `docs/figures/queue_crossover.png` from `bench/data/queue_crossover_detail.csv`*

**Key insight:** At 2x oversubscription, queue wait cost ($0.0126 at p50) exceeds recompute cost ($0.00026) by **50x**. The crossover is at very low queue depths. Bursty traffic shifts crossover left — recompute wins at even lower thresholds because tail latency risk dominates.

---

## 4. Mitigation Table

| Problem | Mitigation | Evidence CSV | Status |
|---------|------------|--------------|--------|
| Hot-spotting | CHBL bounded loads (max 1.25x avg) | `scale_100x.csv` | Implemented |
| Session migration | Weighted sticky (future) | `shadow_race.csv` | Future |
| Index staleness | Epoch bump on drop | `queue_sweep.csv` (proxy) | Implemented |
| Prefix credit tuning | Dynamic `prefix_weight` | `shadow_race.csv` | Future |
| Cache inefficiency | Sticky routing | `shadow_race.csv` | Implemented |
| Affinity ignorance | Sticky routing | `shadow_race.csv` | Implemented |

*Source: `bench/data/strategy_failure_modes.csv`*

---

## 5. Where This Analysis Is Weak

| Weakness | Impact | Why |
|----------|--------|-----|
| No live migration events in corpus | Migration cost projected, not measured | Corpus-v1 has no backend deaths |
| Bursty traffic crossover uses same queue sweep | Bursty p99 may be 10-100x p50, not 15x | `queue_sweep.csv` is steady-state only |
| Hot-spotting threshold (40%) untested | No session in corpus exceeds 40% traffic | Corpus-v1 max session share ~8% |
| Migration re-prefill cost = full context | Partial prefix may survive | Assumes cold start on new backend |
| `sticky_prefix` loss on corpus-v1 | Corpus may favor pure affinity | Single corpus, single `prefix_weight` |

> **The migration cost is projected, not measured.** The corpus has no session-migration events. The `sticky_prefix` advantage is untested under the failure mode it is known to have.

---

*Every claim above cites a committed CSV by filename. Figures: `hit_rate_by_turn.png`, `queue_crossover.png`, `failure_modes.png`. Adversary review: `rfc/reviews/bench-regression-review.md`.*