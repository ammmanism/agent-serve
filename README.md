# agent-serve

[![ci](https://github.com/ammmanism/agent-serve/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ammmanism/agent-serve/actions/workflows/ci.yml)
[![checks](https://img.shields.io/badge/required_checks-7-2ea44f)](https://github.com/ammmanism/agent-serve/blob/main/.github/rulesets/main.json)
[![coverage](https://img.shields.io/badge/coverage-src_gate_80%25-2ea44f)](.github/workflows/ci.yml)
[![python](https://img.shields.io/badge/python-3.11%2B-3776ab)](pyproject.toml)
[![mcp](https://img.shields.io/badge/MCP-2026--07--28-blue)](docs/adr/001-mcp-2026-stateless-header-routing.md)
[![ghcr](https://img.shields.io/badge/GHCR-ghcr.io%2Fammmanism%2Fagent--serve-lightgrey)](.github/workflows/release.yml)
[![license](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![evidence](https://img.shields.io/badge/claims-evidence--gated-8a2be2)](docs/DEMO_LOG.md)

agent-serve keeps multi-turn agents on the worker that already holds their KV prefix — bounded-load, MCP-native, and measurable end to end.

![agent-serve /demo: multi-turn prefix-cache stickiness, hotspot spillover, and an MCP 2026-07-28 tool call](docs/demo.gif)

> **Thesis:** cache affinity and load balancing are the same queueing problem,
> viewed through different clocks. This repo makes that equivalence executable
> — the router consumes first-party KV events from its own engine, so cache
> truth is *verified, not scraped*.

**The discipline a visitor can audit in one click:** every quantitative claim
traces to a committed artifact under `bench/data/`/`docs/` — enforced by CI
(`scripts/check_no_claims.py`) — and every gate has a deliberate red run
recorded in [`docs/DEMO_LOG.md`](docs/DEMO_LOG.md). *A gate that has never
failed is assumed broken.*

## Try it in 10 seconds

```bash
docker compose up -d   # demo UI + MCP server + 3 mock workers, zero paid API keys
make eval-pareto       # regenerate the model-routing matrix behind the results below
```

Then open the interactive playground at <http://localhost:8080/demo> —
multi-turn stickiness, a hotspot burst with live spillover, and MCP
2026-07-28 tool calls with exact headers. One container, no compose:

```bash
docker run --rm -p 8080:8080 ghcr.io/ammmanism/agent-serve:latest
```

A tight [2-minute demo script](docs/demo_script.md) walks the same path
for screen-sharing.

## The stack

agent-serve is the routing layer between an OpenAI-compatible gateway
and the engine it feeds:

```mermaid
flowchart LR
  GW[llm-gateway<br/>auth · rate limits] --> AS[agent-serve<br/>session-aware router]
  AS --> MS[miniserve<br/>engine]
  MS --> KQ[kv-quant]
  MS --> FGL[fast-gpt-lab]
  style AS stroke:#2ea44f,stroke-width:3px
```

Inside the router, every turn flows through the same pipeline:

```mermaid
flowchart LR
  IN[Ingress<br/>/demo · /v1/chat] --> MR[MCP 2026-07-28<br/>Tool Router]
  MR --> RG[Bounded-Load<br/>Prefix Ring]
  RG --> TP[Tiered Policy<br/>& Compactor]
  TP --> ENG[miniserve workers]
  MR --> OTEL[OTel GenAI Tracer<br/>+ Prometheus]
  RG --> OTEL
```

## Reproducible results

Every number below is copied from a committed artifact — regenerate
them yourself and compare byte-for-byte. (Artifact convention:
`bench/data/` or `bench/baselines/` for bench artifacts; these two
simulation artifacts live under `benchmarks/results/`.)

Prefix affinity — 500 multi-turn trajectories, 6 workers, hotspot
cohort, identical traffic per policy
(`python benchmarks/sim_prefix_affinity.py` →
[`benchmarks/results/prefix_affinity.csv`](benchmarks/results/prefix_affinity.csv)):

| policy | kv_prefix_hit_rate_pct | prompt_tokens_recomputed_pct | p95_worker_load_imbalance | estimated_ttft_ms |
| ------ | ---------------------- | ---------------------------- | ------------------------- | ----------------- |
| round_robin | 29.3952 | 70.6048 | 1.0008 | 92815.0894 |
| least_connections | 28.6686 | 71.3314 | 1.0098 | 93299.2503 |
| consistent_hash_unbounded | 43.3182 | 56.6818 | 3.2236 | 361616.1760 |
| agent_serve_prefix_affinity | 86.5862 | 13.4138 | 1.3350 | 2767.0687 |

![Prefix cache hit rate by policy](assets/prefix_cache_hit_rate.png)

Cost-vs-quality Pareto — 1,000 seeded episodes, 5 policies, bootstrap
95% CIs (simulator rubric and prices stated in
[`benchmarks/pareto_eval.py`](benchmarks/pareto_eval.py); regenerate with
`python benchmarks/pareto_eval.py` →
[`benchmarks/results/pareto_cost_quality.csv`](benchmarks/results/pareto_cost_quality.csv)):

| policy | cost_per_1k_episodes_usd | cost_savings_vs_frontier_pct | prompt_tokens_saved_pct | task_success_rate_pct | success_ci95_low | success_ci95_high |
| ------ | ------------------------ | ---------------------------- | ----------------------- | --------------------- | ---------------- | ----------------- |
| always_frontier | 258.0501 | 0.0000 | 0.0000 | 82.1000 | 79.8000 | 84.3000 |
| always_small | 9.7378 | 96.2264 | 0.0000 | 58.1000 | 55.1000 | 60.9000 |
| naive_length_router | 221.5689 | 14.1373 | 0.0000 | 75.8000 | 73.1000 | 78.6000 |
| prefix_only_router | 185.8183 | 27.9914 | 78.0808 | 82.1000 | 79.5975 | 84.3000 |
| agent_serve | 84.6254 | 67.2058 | 86.7867 | 75.0000 | 72.1000 | 77.5000 |

![Cost vs quality Pareto frontier](assets/cost_vs_quality_pareto.png)

## The build-out arc

| # | PR (merged) | Tag | What it proves |
| - | ----------- | --- | -------------- |
| 1 | [#3](https://github.com/ammmanism/agent-serve/pull/3) | — | single-idea nano router: CHBL bounded-load routing executable end-to-end, adversary-reviewed (`rfc/reviews/adversary-pr-3.md`), with queue-externality demo |
| 2 | [#5](https://github.com/ammmanism/agent-serve/pull/5) | [`v0.1.1-chbl-parity`](https://github.com/ammmanism/agent-serve/releases/tag/v0.1.1-chbl-parity) | tests-first extraction: four 1000-example Hypothesis properties that found the counterexample the demo hid, plus byte-freeze drift gates (`scripts/freeze_nano.py`) |
| 3 | [#6](https://github.com/ammmanism/agent-serve/pull/6) + [#7](https://github.com/ammmanism/agent-serve/pull/7) | [`v0.2.0-prefix-index`](https://github.com/ammmanism/agent-serve/releases/tag/v0.2.0-prefix-index) | engine-aligned radix prefix index: block hashes byte-identical to the pinned vLLM (`vllm==0.20.2`), verified on Colab [`9/9` — log](docs/DEMO_LOG.md) |
| 4 | [#9](https://github.com/ammmanism/agent-serve/pull/9) | [`v0.2.1-queueing`](https://github.com/ammmanism/agent-serve/releases/tag/v0.2.1-queueing) | EDF queue with SLO shedding, injected clock (no real sleeps), and the first committed sweep: [`bench/data/queue_sweep.csv`](bench/data/queue_sweep.csv) |
| 5 | [#10](https://github.com/ammmanism/agent-serve/pull/10) | [`v0.3.0-cache-truth`](https://github.com/ammmanism/agent-serve/releases/tag/v0.3.0-cache-truth) | exporter-fed cache truth: the router cross-checks its own `tokens_skipped` against the engine's `prefix_cache_hits` and distrusts itself beyond 1% |
| 6 | [#11](https://github.com/ammmanism/agent-serve/pull/11) | [`v0.4.0-corpus-v1`](https://github.com/ammmanism/agent-serve/releases/tag/v0.4.0-corpus-v1) | anonymized corpus + deterministic replay + committed golden baseline: a stranger can clone and reproduce the numbers byte-for-byte |
| 7 | [#12](https://github.com/ammmanism/agent-serve/pull/12) | [`v0.5.0-simulator`](https://github.com/ammmanism/agent-serve/releases/tag/v0.5.0-simulator) | discrete-event simulator + shadow racing on identical traffic; the sim imports the production `score()`, and `grep -rn "def score"` is the CI gate against a second implementation |

## The corpus is the artifact, the baseline is the contract

[`traces/recorded/corpus-v1.jsonl`](traces/recorded/corpus-v1.jsonl) is 60
sessions / 720 turns across three workload families (linear growth,
context-bloat, tool-call branching). Every record is
`{version, session_id, turn, token_ids, timestamp, workload_type}` — **no text
field, by construction**. Token IDs without the vocabulary are not reversible;
text is. The schema sets `extra="forbid"`, so an accidental `text` column is a
validation error, not a silent leak. The recorder is the only place original
text exists, and it is discarded immediately after tokenization.

Replay is deterministic by construction, not by hope:

- [`replay/matrix.py`](replay/matrix.py) reads the committed token IDs and
  **never re-tokenizes** — tokenizer version drift is the most common silent
  corruption of a benchmark corpus;
- the two-process determinism test runs with `PYTHONHASHSEED=0` and asserts
  `filecmp.cmp(shallow=False)` on the CSVs;
- `uv.lock` is committed with hashes and CI installs with `uv sync --frozen`;
- CSV/JSONL are pinned to LF in `.gitattributes`, so Windows and Linux produce
  the same bytes;
- routing cost comes from the pure `agent_serve/score.py`; the sim cannot
  drift because it imports the core (`make drift-check`).

Outputs: [`bench/data/corpus_stats.csv`](bench/data/corpus_stats.csv),
[`bench/data/strategy_matrix.csv`](bench/data/strategy_matrix.csv), and the
comparison contract
[`bench/baselines/strategy_matrix-golden.csv`](bench/baselines/strategy_matrix-golden.csv).
`make golden-compare` regenerates everything in a temp dir and bytes-compares
it with the committed artifacts; the deliberate red run is in
[`docs/DEMO_LOG.md`](docs/DEMO_LOG.md).

The matrix makes the thesis measurable: on corpus-v1, session-affine routing
(`sticky`) skips far more prompt tokens than load-only routing
(`least_loaded`) — see [`bench/data/strategy_matrix.csv`](bench/data/strategy_matrix.csv).
Latency in this stub is synthetic; it is a routing-signal artifact, not a
hardware claim.

## Shadow racing: identical traffic, independent pools, one score

[`sim/shadow.py`](sim/shadow.py) drives four strategies in lockstep over the
same ordered arrivals. Every strategy receives the same request and timestamp
and owns an independent backend pool and prefix index, so one strategy's cache
hit cannot warm another's state. Fairness is structural, and the test asserts
that the four arrival timelines are identical.

![shadow race on corpus-v1](docs/assets/shadow_race_tokens.png)

**Figure 1: Shadow Race — Tokens Skipped Divergence**  
*Cumulative prompt tokens skipped over virtual time. Each line represents one strategy racing on identical traffic. Sticky (green) compounds cache reuse turn-by-turn; round-robin (red) stays flat because it scatters sessions across backends.*

![tokens skipped divergence](docs/figures/tokens_skipped_divergence.png)

**Figure 2: Money Table — Cost per 1K Sessions**  
*Grouped bars show bootstrap 95% CI (1000 resamples, seed=42) for cost per 1K sessions at standard pricing ($0.0025/1K input, $0.01/1K output). Sticky saves ~40% vs round-robin by reusing cached prefixes.*

![money table](docs/figures/money_table.png)

**Figure 3: Queue Crossover — Queue-Wait vs Recompute by Traffic Shape**  
*Three panels (steady, bursty, heavy-tail) show where queue-wait cost exceeds recompute cost. At 2× oversubscription, queue wait dominates by 50×. Bursty traffic shifts crossover left — recompute wins at lower thresholds because tail latency risk dominates.*

![queue crossover](docs/figures/queue_crossover.png)

**Figure 4: Failure Modes — Measured Costs and Mitigations**  
*Horizontal bars show measured cost per failure mode per strategy. Grey hatched bars = "not measured" (theorized risks). Sticky's hot-spotting and migration risks are the largest; sticky_prefix loses to pure sticky because migration cost exceeds prefix credit.*

![failure modes](docs/figures/failure_modes.png)

**Figure 5: Sim Calibration — Simulator vs Real Engine**  
*Error % between simulator's linear prefill model and real vLLM/OpenAI-compat API. ±5% bound (dashed red) is the acceptance gate. Currently UNMEASURED — awaiting Colab run against vLLM and OpenAI-compat endpoints.*

![sim calibration](docs/figures/sim_calibration.png)

**Figure 6: Hit Rate by Turn**  
*Cache hit rate grows with session length for affinity strategies. Sticky_prefix compounds reuse turn-by-turn; round-robin stays near zero because it scatters turns across backends. Data derived from shadow_race.csv timeline.*

![hit rate by turn](docs/figures/hit_rate_by_turn.png)

The artifact is [`bench/data/shadow_race.csv`](bench/data/shadow_race.csv):
tokens skipped, p50/p99 service time, and `$/session` at three price points read
from [`docs/PRICES.md`](docs/PRICES.md) at run time. Prices are data, not code —
change a row, rerun, and the CSV changes. The golden copy is
[`bench/baselines/shadow_race-golden.csv`](bench/baselines/shadow_race-golden.csv);
`bench-regression` fails when any numeric column deviates by more than 2%.

**Zero duplication is the point.** `sim/strategies.py` imports
`agent_serve.score.score`; there is no second scoring implementation to drift.
The grep proof is a required check:

```
$ grep -rn "def score" agent_serve/ sim/
agent_serve/score.py:34:def score(candidate: RouteCandidate, ...) -> float:
```

Calibration bounds, the two-engine runbook, and the honest **UNMEASURED** status
live in [`sim/README.md`](sim/README.md). A simulator without calibration error
bounds is a video game, not a benchmark — so the repo ships the bounds and the
Colab harness, and refuses to invent the number
([`colab/calibrate.ipynb`](colab/calibrate.ipynb)).

## Multi-model routing: the honest negative result

v1.0 routes *within* a model (which backend holds the cache). v1.1 adds the
dimension *above* it: a two-stage router picks, per turn, the cheapest model
whose **predicted** rubric pass rate clears a configurable bar — then the
existing sticky-prefix policy picks the backend inside that model's pool.
Stage 1 optimizes $/quality; stage 2 optimizes tokens_skipped. The decision
is a pure function; the predictor is a pure-Python logistic model over
hashed TF-IDF n-grams plus turn/workload features, fitted on 80 percent of
sessions and raced on the held-out 20 percent only.

**Figure 7: Cost-Quality Pareto Frontier**
*Rubric pass rate (simulated outcomes) vs $/1K sessions (log scale) over held-out turns. The frontier has two points: always_cheap ($0.59, pass 0.4792) and always_mid ($5.04, pass 0.5486). quality_aware never reaches the frontier — it is strictly dominated by always_mid, which matches the ceiling pass rate at 2.2× lower cost (bench/data/model_routing_matrix.csv).*

![cost-quality pareto frontier](docs/figures/cost_quality_pareto.png)

**Figure 8: Routing Decision Heatmap at the Headline Bar (0.90)**
*Per-turn tier choices by workload. The router stays on strong for most turns and leaves it only where the fitted predictor is confident — the honest pattern the decisions CSV shows (bench/data/model_routing_decisions.csv).*

![routing decision heatmap](docs/figures/routing_decision_heatmap.png)

The quality signal is **simulated by construction**: the corpus stores token
IDs only, so pass/fail labels are a deterministic rubric over corpus
features plus a documented capability model — never measured engine
accuracy. On this corpus the mid tier and strong tier pass on exactly the
same turns, so quality-aware routing cannot improve on always_mid. The
`quality_floor_misses` counter (113 at bar 0.90,
bench/data/model_routing_matrix.csv) is the out-of-distribution tripwire.
The full chain — labels → predictor → matrix → frontier — and its limits:
[`docs/MODEL_ROUTING.md`](docs/MODEL_ROUTING.md) · model set:
[`docs/MODELS.md`](docs/MODELS.md).

## 🚀 Run the Colab Notebooks

The heavy compute (vLLM, SGLang, calibration) runs on **Google Colab T4 GPU** — never on the dev laptop.

### 1. Engine Identity Gate (APC Compatibility)
> Verifies `agent_serve.prefix_index.chain_block_hashes` matches vLLM's `hash_block_tokens` at block sizes {16, 32}.

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/ammmanism/agent-serve/blob/main/colab/test_apc_compat.ipynb)

**Steps:**
1. Click badge above → Opens `colab/test_apc_compat.ipynb` in Colab
2. Runtime → Change runtime type → **T4 GPU**
3. Runtime → Run all
4. Copy final `pytest` output → paste into `docs/DEMO_LOG.md` as the `@gpu` entry

### 2. Two-Engine Calibration (vLLM + SGLang)
> Measures simulator's linear prefill model against vLLM and SGLang on the same GPU.

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/ammmanism/agent-serve/blob/main/colab/calibrate.ipynb)

**Steps:**
1. Click badge above → Opens `colab/calibrate.ipynb` in Colab
2. Runtime → Change runtime type → **T4 GPU**
3. Runtime → Run all
3. Notebook starts vLLM → measures prefill at 128/512/2048 tokens → stops vLLM
4. Notebook starts SGLang → measures same prompts → stops SGLang
5. Notebook merges results → writes `bench/data/calibration.csv`
6. Download CSV → commit → replaces **UNMEASURED** with measured error bounds in `sim/README.md`

**Acceptance bounds (from `sim/README.md`):**
- Per-point absolute relative error ≤ 25%
- Mean absolute error ≤ 15%
- Engines: vLLM and SGLang (or vLLM + OpenAI-compat API)

### Heavy Compute Policy
> **Never on the dev laptop.** All vLLM/SGLang runs happen in Colab. The repo only commits artifacts (CSVs, PNGs, logs) — never raw model weights or container images.

## Where the interesting parts live

| Path | One-liner |
| ---- | --------- |
| `agent_serve/consistent_hash.py` | bounded-load ring (Google CHBL) with vnode digests, walk-under-slack, duplicate/collision guards |
| `agent_serve/prefix_index.py` | per-instance radix tree: longest-prefix lookup, LRU token budget with real eviction, epoch invalidation, + `chain_block_hashes` replicating the engine's parent-chained hash |
| `agent_serve/score.py` | the pure routing score — no I/O, no globals; the replay and the simulator import it instead of duplicating it |
| `traces/` · `replay/` · `sim/` | anonymized corpus generator + recorder, deterministic replay matrix, and the discrete-event shadow-race simulator |
| `sim/core.py` · `sim/shadow.py` | heapq event loop with an injected clock, lockstep racing over one shared arrival stream |
| `bench/data/` · `bench/baselines/` | the artifacts: queue sweep, corpus stats, strategy matrix, shadow race, 100x scale, and their golden baselines |
| `nano/nano_router.py` | the frozen idea-grade snapshot the core was extracted from (`scripts/freeze_nano.py` keeps it byte-true) |
| `rfc/001-nano-router.md` · `rfc/002-prefix-index.md` | design docs including the *contradiction the task brief itself couldn't survive* (see next section) |
| [`tests/`](tests/) — `test_consistent_hash` · `test_nano_parity` · `test_prefix_index` · `test_apc_compat` · `test_sim` | Hypothesis properties, 10k-input nano parity, engine hash-identity gate at {16, 32}, shadow-race fairness and the one-`def score` gate |
| `colab/test_apc_compat.ipynb` · `colab/calibrate.ipynb` | the runbooks that run engine-identity and two-engine calibration on Colab (heavy compute policy: never on the dev laptop) |

## The source-over-prompt contradiction (and why it's a feature)

The engine-alignment task asserted *vLLM's default reproducible hash is
`sha256_cbor`*. The pinned source says the opposite —
`vllm/config/cache.py` (checked at tags `v0.20.2` AND `v0.13.0`) defaults
`prefix_caching_hash_algo` to pickle-based `"sha256"`, with `sha256_cbor` as
the *opt-in* reproducible variant. Per the task's own STOP rule, the code
follows the **source**, the mismatch is recorded as
[rfc/002 §5's open question](rfc/002-prefix-index.md), and a committed pin
test (`test_default_hash_algo_is_pinned_to_source`) fails the moment a
future vLLM flips it — forcing re-verification of the compatibility claim
instead of silently invalidating it.

*Reading the source beats reading the README. Even your own README.*

## The 7 required checks (all must pass to merge)

`test` · `lint` (ruff) · `typecheck` (mypy) · `no-claims-without-artifact` ·
`nano-parity` (byte-freeze + line budgets) · `golden-compare` ·
`bench-regression` — the last two run real comparisons:
`make golden-compare` regenerates the corpus, its stats, the strategy matrix,
and the shadow race, byte-compares the deterministic artifacts, and fails when
a shadow-race number deviates from its golden baseline by more than 2%.

## Status

Engine pin: `vllm==0.20.2` (extra `apc`; Windows-viable line, identity gate
runs on Colab by design). The simulator and shadow-race layer is in
(`v0.5.0-simulator`); the open item is the two-engine calibration run that turns
`sim/README.md`'s acceptance bounds into measured error. Next: router-core
session map on top of the prefix index.
