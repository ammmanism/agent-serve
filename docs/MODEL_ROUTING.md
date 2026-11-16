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

Race: four strategies over identical held-out traffic, five bars.

| quality_bar | strategy | pass_rate | $/1K_sessions | p99_ttft_ms | model_mix | misses |
|-------------|----------|-----------|---------------|-------------|-----------|--------|
| 0.50 | always_cheap | 0.4792 | $0.59 | 2037.67 | 1.00:0.00:0.00 | 0 |
| 0.50 | always_mid | 0.5486 | $5.04 | 38645.17 | 0.00:1.00:0.00 | 0 |
| 0.50 | always_strong | 0.5486 | $12.51 | 234954.00 | 0.00:0.00:1.00 | 0 |
| 0.50 | quality_aware | 0.5278 | $6.13 | 52963.67 | 0.69:0.16:0.15 | 22 |
| 0.70 | always_cheap | 0.4792 | $0.59 | 2037.67 | 1.00:0.00:0.00 | 0 |
| 0.70 | always_mid | 0.5486 | $5.04 | 38645.17 | 0.00:1.00:0.00 | 0 |
| 0.70 | always_strong | 0.5486 | $12.51 | 234954.00 | 0.00:0.00:1.00 | 0 |
| 0.70 | quality_aware | 0.5347 | $7.43 | 83842.33 | 0.53:0.17:0.31 | 43 |
| 0.80 | quality_aware | 0.5347 | $8.59 | 117832.33 | 0.47:0.04:0.49 | 70 |
| 0.90 | quality_aware | 0.5486 | $11.04 | 187105.67 | 0.20:0.01:0.79 | 113 |
| 0.95 | quality_aware | 0.5486 | $12.01 | 218962.33 | 0.06:0.00:0.94 | 135 |

Source: `bench/data/model_routing_matrix.csv`. The `misses` column is
`quality_floor_misses` — turns where no tier's prediction cleared the bar
and the router fell back to strong — counted on held-out turns.

## 5. What the Data Actually Shows

There is **no quality-aware win** in this study.

- The ceiling is 0.5486 pass rate (`always_strong`, `always_mid`, and `quality_aware@0.90` all achieve it).
- `always_mid` achieves the ceiling at **$5.04/1K sessions** — 2.5× cheaper than `quality_aware@0.90` ($11.04) and 2.5× cheaper than `always_strong` ($12.51).
- `quality_aware` at bars 0.50–0.80 is *strictly dominated* by `always_mid`: it has lower pass rate AND higher cost.
- At bars 0.90/0.95, `quality_aware` matches the ceiling but at 2.2× the cost of `always_mid`.

Figure: `docs/figures/cost_quality_pareto.png` — the Pareto frontier is formed by `always_cheap` (lowest cost, lowest quality) and `always_mid` (highest quality at practical cost). `quality_aware` never reaches the frontier.

> Literature anchor, not a claim about this artifact: HyDRA reports
> 54.1 percent cost savings on SWE-Bench Verified at 0.3 QR points below
> always-strong, described by its authors as not statistically significant
> — and that gap is *in-distribution*. This repo claims only what its
> committed labels support, which on this corpus means `always_mid` dominates.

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

## 7. Reading The Heatmap

`docs/figures/routing_decision_heatmap.png` shows per-turn tier choices at
the headline bar 0.90. The pattern the data actually shows: the router
stays on strong for most turns (mix 0.20:0.01:0.79) and leaves it only in
superlinear mid-session pockets — the region where the fitted predictor is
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