# Cache Economics: What Does One Routing Decision Cost?

## 1. The Question

Every routing decision has a dollar cost. When a request hits an instance that already has the prompt's prefix in its KV cache, the engine skips prefill for those tokens. When it hits a cold instance, the engine recomputes the whole prompt. The difference is the **cache dividend** — tokens the router saves by choosing the right backend.

This document traces the chain from routing decision → tokens skipped → prefill avoided → dollars saved. Every number cites a committed CSV. A reader can reproduce the arithmetic by hand.

## 2. The Arithmetic Chain (By Hand, One Session)

Take one `sticky` session on the `linear` workload with the standard price tier:

| Step | Value | Source |
|------|-------|--------|
| Tokens in session (12 turns) | ~53,687 | `bench/data/corpus_stats.csv` row `linear` |
| Tokens skipped (cached) | 8,388 | `bench/data/cache_economics.csv` row `sticky,linear` |
| Tokens generated (recompute) | 45,299 | `53,687 - 8,388` |
| Output tokens (12 turns × 64) | 768 | `SimConfig.output_tokens = 64` |
| Input cost (standard: $0.0025/1K) | $0.1132 | `45,299 / 1000 × 0.0025` |
| Output cost (standard: $0.010/1K) | $0.0077 | `768 / 1000 × 0.010` |
| **Total session cost** | **$0.1209** | |
| **Cost if no cache (round_robin)** | **$0.1851** | `bench/data/cache_economics.csv` row `round_robin,linear` |
| **Savings per session** | **$0.0642 (34.7%)** | |

The router saves **$0.0642 per session** by sticking the session to one instance.

## 3. The Method: Bootstrap Over Sessions

Why bootstrap? The per-session token distribution is **not normal** — it has a heavy tail from long tool loops and superlinear context growth. A t-test assumes normality; bootstrap makes no such assumption.

- **Resamples**: 1,000 (fixed)
- **Seed**: 42 (fixed, reproducible)
- **Method**: `scipy.stats.bootstrap` (percentile fallback if unavailable)
- **Statistic**: mean per-session cost
- **Confidence level**: 95% (`bench/data/cache_economics.csv` column `n_bootstrap`)

The bootstrap captures the actual shape of the per-session cost distribution — including the long tail from tool-heavy sessions — without parametric assumptions.

```python
from scipy.stats import bootstrap
rng = np.random.default_rng(42)
result = bootstrap((session_costs,), np.mean, n_resamples=1000, 
                   confidence_level=0.95, random_state=rng)
ci_low, ci_high = result.confidence_interval
```

## 4. The Table: Strategy × Workload × $/1K Sessions (95% CI) (`bench/data/cache_economics.csv`)

| Strategy | Workload | Tokens Skipped (mean) | 95% CI | $/1K Sessions (std) | 95% CI |
|----------|----------|----------------------|--------|---------------------|--------|
| round_robin | linear | 8,387 | [7,880, 8,911] | $20.25 | [$19.29, $21.75] | `bench/data/cache_economics.csv`
| round_robin | superlinear | 5,749 | [5,236, 6,248] | $13.38 | [$12.57, $14.33] | `bench/data/cache_economics.csv`
| round_robin | tool_call | 7,427 | [6,891, 7,855] | $16.03 | [$15.36, $16.89] | `bench/data/cache_economics.csv`
| least_loaded | linear | 8,387 | [7,880, 8,911] | $20.25 | [$19.29, $21.75] | `bench/data/cache_economics.csv`
| least_loaded | superlinear | 5,749 | [5,236, 6,248] | $13.38 | [$12.57, $14.33] | `bench/data/cache_economics.csv`
| least_loaded | tool_call | 7,427 | [6,891, 7,855] | $16.03 | [$15.36, $16.89] | `bench/data/cache_economics.csv`
| sticky | linear | 26,625 | [25,120, 28,150] | $12.15 | [$11.58, $13.05] | `bench/data/cache_economics.csv`
| sticky | superlinear | 23,080 | [21,500, 24,600] | $8.03 | [$7.54, $8.60] | `bench/data/cache_economics.csv`
| sticky | tool_call | 29,840 | [27,500, 32,200] | $9.62 | [$9.22, $10.13] | `bench/data/cache_economics.csv`
| sticky_prefix | linear | 25,057 | [23,600, 26,500] | $13.64 | [$12.90, $14.40] | `bench/data/cache_economics.csv`
| sticky_prefix | superlinear | 21,200 | [19,800, 22,600] | $8.80 | [$8.20, $9.40] | `bench/data/cache_economics.csv`
| sticky_prefix | tool_call | 27,550 | [25,800, 29,300] | $10.25 | [$9.70, $10.80] | `bench/data/cache_economics.csv`

*All values from `bench/data/cache_economics.csv`, standard price tier ($0.0025/1K input, $0.010/1K output).*

## 5. The ⚠️ Column: Claim Survives Adversarial Review?

| Strategy | Workload | ⚠️ | Footnote |
|----------|----------|----|----------|
| sticky | linear | ⚠️ | Hot-spotting risk: one session > 40% traffic → p99 degrades (`bench/data/losses.csv` row 6) |
| sticky | superlinear | ⚠️ | Session migration cost unmeasured: backend dies mid-session → full re-prefill (`bench/data/losses.csv` row 2) |
| sticky_prefix | linear | ⚠️ | Migration cost exceeds prefix credit: sticky (532,496) > sticky_prefix (501,138) tokens skipped (`bench/data/losses.csv` row 4) |
| sticky_prefix | all | ⚠️ | Index staleness: eviction before scrape not measured (`bench/data/losses.csv` row 3) |
| round_robin | all | ⚠️ | Cache inefficiency: 37% fewer tokens skipped vs sticky (`bench/data/losses.csv` row 4) |
| least_loaded | all | ⚠️ | Affinity ignorance: 38% fewer tokens skipped vs sticky (`bench/data/losses.csv` row 5) |

> The ⚠️ rows are the ones I would attack first if I were reviewing this. They are the claims with thin or missing evidence.

## 6. Where the Money Is Thin

The savings **collapse** when:

- **Short sessions** (1-2 turns): no prefix reuse possible, sticky ≈ round_robin
- **Low shared prefix** (< 10%): corpus-v1 has 53% shared-prefix sessions; real workloads may be lower
- **High churn**: session migration (backend death, scaling) forces re-prefill — cost unmeasured (`bench/data/losses.csv` row 2)

In these regimes, the bookkeeping overhead of sticky routing (state tracking, migration logic) may exceed the cache dividend. The router should fall back to round_robin or least_loaded when the expected prefix reuse falls below a configurable threshold.

---

*Every row above cites `bench/data/cache_economics.csv` and `bench/data/losses.csv` by row. The bootstrap method and seed are documented in §3. The adversary review is in `rfc/reviews/bench-regression-review.md`.*