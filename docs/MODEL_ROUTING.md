# Multi-Model Cost-Quality Routing (v1.1)

## 1. The Question

**What does one quality point cost?**

Prefix-aware routing (v1.0) optimizes *within* a model: which backend holds
the cache. This layer adds the dimension *above* it: for each turn, which
**model** is the cheapest one that will still clear a configurable quality
bar. The answer is a tradeoff curve, and the curve is the deliverable.

## 2. The Two-Stage Decision

```
route(turn, state, quality_bar) -> (model_id, backend_id)

Stage 1 (model):   cheapest tier whose PREDICTED pass rate >= quality_bar.
                   If none clears it: strongest tier, and the explicit
                   ModelState.quality_floor_misses counter increments.
Stage 2 (backend): inside that tier's pool, the existing sticky-prefix
                   policy via the single agent_serve.score.score.
```

Stage 1 optimizes $/quality; stage 2 optimizes tokens_skipped. They compose
because model choice is per-turn and cache affinity is per-session. The
decision is pure: no I/O, no clock, no hidden globals — the same inputs
produce the same `(model_id, backend_id)` on every call
(`tests/test_model_router.py::test_route_performs_no_io` patches `open` to
raise, and routing still works).

## 3. The Honest Framing (read before any number)

The corpus is token IDs only — no text, by construction — so there is **no
measured model-quality signal**. The pass rates below are **simulated
outcomes**: a deterministic rubric over corpus features plus a documented
capability model (`docs/MODELS.md` §4). They measure the router's *decision
quality against its own labels*, not engine accuracy. The predictor is
fitted on 80 percent of sessions and the entire race runs on the held-out
20 percent only — 12 sessions, 144 turns — so no strategy is scored on data
the predictor saw.

## 4. The Matrix

Race: three strategies over identical held-out traffic, five bars.

| quality_bar | strategy | pass_rate | $/1K_sessions | p99_ttft_ms | model_mix | misses |
|-------------|----------|-----------|---------------|-------------|-----------|--------|
| 0.50 | always_cheap | 0.4792 | $16.40 | 2037.67 | 1.00:0.00:0.00 | 0 |
| 0.50 | always_strong | 0.5486 | $12505.00 | 234954.00 | 0.00:0.00:1.00 | 0 |
| 0.50 | quality_aware | 0.5278 | $4466.43 | 52963.67 | 0.69:0.16:0.15 | 22 |
| 0.70 | quality_aware | 0.5347 | $6005.90 | 83842.33 | 0.53:0.17:0.31 | 43 |
| 0.80 | quality_aware | 0.5347 | $7661.97 | 117832.33 | 0.47:0.04:0.49 | 70 |
| 0.90 | quality_aware | 0.5486 | $10832.34 | 187105.67 | 0.20:0.01:0.79 | 113 |
| 0.95 | quality_aware | 0.5486 | $11949.05 | 218962.33 | 0.06:0.00:0.94 | 135 |

Source: `bench/data/model_routing_matrix.csv` (rows for `always_strong`
above bar 0.50 are omitted for space; they are identical). The `misses`
column is `quality_floor_misses` — turns where no tier's prediction cleared
the bar and the router fell back to strong — counted on held-out turns.

## 5. The Headline Row

Headline rule (same rule in the harness and the figure script): the bar
where `quality_aware` matches `always_strong`'s pass rate within 1 point
while cutting $/1K sessions the most.

- **Bar 0.90**: pass rate 0.5486 — identical to always_strong's 0.5486, a
  gap of 0.0000 — at $10832.34 per 1K sessions vs $12505.00
  (`bench/data/model_routing_matrix.csv` rows `0.90` and `0.95`,
  `strategy=quality_aware|always_strong`). That is a 13.4 percent cost cut
  at equal rubric pass rate, with 113 floor misses disclosed.
- The tradeoff end: at bar 0.50 the router spends $4466.43 — 64.3 percent
  less than always_strong — and gives up 0.0208 of pass rate
  (`bench/data/model_routing_matrix.csv` row `0.50,quality_aware`).
- always_cheap shows what pure cost-minimization buys: pass rate 0.4792 at
  $16.40 (`bench/data/model_routing_matrix.csv` row `0.50,always_cheap`).

Figure: `docs/figures/cost_quality_pareto.png` — the Pareto frontier over
all (strategy, bar) points, always_strong annotated. The frontier is the
slide.

## 6. The OOD Limitation (the honest bit)

Three limitations, stated plainly:

1. **The predictor leans on dense features.** On this synthetic corpus the
   hashed n-gram content is noise, so the fitted weights live on turn
   index, the previous turn's observed signal, context length and workload
   one-hots. The n-gram scaffold exists because it is what carries content
   signal on a real (text-derived) corpus; here it is scaffolding. The
   practical consequence: the predictor is strong *in-distribution* and
   degrades on out-of-distribution queries — and the
   `quality_floor_misses` counter is the tripwire that climbs when it does.
   It misses on 113 of 144 held-out turns at bar 0.90 — visible in
   `bench/data/model_routing_matrix.csv` row `0.90,quality_aware` — which
   is exactly why the bar-0.90 mix still sends 79 percent of turns to
   strong.
2. **The capability thresholds are assumptions**, not measurements
   (`docs/MODELS.md` §4). A different deployment's thresholds are one
   edit in `traces/quality_labels.py` plus a re-run.
3. **Single-endpoint serialization inflates strong-tier latency.** The
   strong pool is one endpoint (fleet: `bench/data/model_fleet.csv`), so
   its p99 latency reflects queueing serialization, not model speed. Do
   not read the p99 column as a claim about the named models.

> Literature anchor, not a claim about this artifact: HyDRA reports
> 54.1 percent cost savings on SWE-Bench Verified at 0.3 QR points below
> always-strong, described by its authors as not statistically significant
> — and that gap is *in-distribution*. This repo claims only what its
> committed labels support, which is less.

## 7. Reading The Heatmap

`docs/figures/routing_decision_heatmap.png` shows per-turn tier choices at
the headline bar 0.90. The pattern the data actually shows: the router
stays on strong for most turns (mix 0.20:0.01:0.79) and leaves it only in
superlinear mid-session pockets — the region where the fitted model is
confident the per-turn delta stays moderate. Early turns are NOT uniformly
cheap at this bar; that story belongs to lower bars (mix 0.69:0.16:0.15 at
bar 0.50). The figure title says what the CSV shows, not what the pitch
would like it to show
(`bench/data/model_routing_decisions.csv`, rows `quality_bar=0.90`).

## 8. Reproduce

```bash
uv run pytest tests/test_model_router.py -v     # composition is pure (17 tests)
uv run python bench/run_model_matrix.py          # matrix + decisions + fleet CSVs
uv run python scripts/plot_model_routing.py      # Pareto + heatmap PNGs
```

All three consume committed artifacts deterministically; re-running
produces byte-identical outputs.
