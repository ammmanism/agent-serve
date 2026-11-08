# agent-serve

[![ci](https://github.com/ammmanism/agent-serve/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ammmanism/agent-serve/actions/workflows/ci.yml)
[![checks](https://img.shields.io/badge/required_checks-7-2ea44f)](https://github.com/ammmanism/agent-serve/blob/main/.github/rulesets/main.json)
[![python](https://img.shields.io/badge/python-3.11%2B-3776ab)](pyproject.toml)
[![evidence](https://img.shields.io/badge/claims-evidence--gated-8a2be2)](docs/DEMO_LOG.md)

Session-aware LLM router for agentic workloads.

> **Thesis:** Cache affinity and load balancing are the same queueing problem, viewed through different clocks. This repo makes that equivalence executable — the router consumes first-party KV events from its own engine, so cache truth is *verified, not scraped*.

**The discipline a visitor can audit in one click:** every quantitative claim traces to a committed artifact under `bench/data/`/`docs/` — enforced by CI (`scripts/check_no_claims.py`) — and every gate has a deliberate red run recorded in [`docs/DEMO_LOG.md`](docs/DEMO_LOG.md). *A gate that has never failed is assumed broken.*

![demo](docs/demo.gif)

**The money table:** `sticky` affinity skips 59% more prompt tokens than `round_robin`, saving 40% on prefill cost per 1K sessions (`bench/data/cache_economics.csv`, `bench/data/shadow_race.csv`).

![money table](docs/figures/money_table.png)

*Source: `bench/data/cache_economics.csv`, standard price tier.*

---

## Read the Router in 15 Minutes

Start with the frozen idea-grade snapshots — each reads in 10 minutes, runs with zero dependencies:

1. **`nano/nano_router.py`** — consistent hashing with **bounded load** (CHBL). Three ideas: bounded-load ring, session affinity with explicit invalidation, pure scorer.
2. **`nano/nano_queue_externality.py`** — the queue externality isolated: why routing a short request to a deep fast engine beats a shallow slow one.
3. **`nano/nano_sim.py`** — discrete-event shadow race: two strategies race the same arrivals with independent pools.
4. **`nano/nano_queue.py`** — EDF queue with SLO shedding, injected clock.

Run them:
```bash
uv run python nano/nano_router.py
uv run python nano/nano_queue_externality.py
uv run python nano/nano_sim.py
```

CI enforces all three plus line budgets under `make nano-parity`.

---

## One-Command Demo

```bash
make demo
```

Requires: GPU host with NVIDIA Container Toolkit, Docker Compose. Blocks until:
- 2x vLLM (Qwen2.5-0.5B-Instruct) healthy (`deploy/docker-compose.yml`)
- Prometheus scraped at least once
- Grafana health check passes
- Proxy healthy

Then:
```bash
./deploy/record_demo.sh
# produces docs/demo.gif
```

The demo runs the SAME committed corpus twice:
1. `strategy=round_robin` → capture 60s frames
2. **Flush vLLM caches + reset Prometheus** (fairness step)
3. `strategy=sticky` → capture 60s frames
4. Assembles `docs/demo.gif` via ffmpeg

Adversary verified: corpus shared-prefix fraction = 0.533 > 0.3 (`rfc/reviews/demo-gif-review.md`).

---

## The Corpus Is the Artifact, the Baseline Is the Contract

[`traces/recorded/corpus-v1.jsonl`](traces/recorded/corpus-v1.jsonl) is 60 sessions / 720 turns across three workload families (linear growth, context-bloat, tool-call branching). Every record is `{version, session_id, turn, token_ids, timestamp, workload_type}` — **no text field, by construction**. Token IDs without the vocabulary are not reversible; text is. The schema sets `extra="forbid"`, so an accidental `text` column is a validation error, not a silent leak. The recorder is the only place original text exists, and it is discarded immediately after tokenization.

Replay is deterministic by construction, not by hope:
- `replay/matrix.py` reads committed token IDs and **never re-tokenizes** — tokenizer version drift is the most common silent corruption of a benchmark corpus
- Two-process determinism test runs with `PYTHONHASHSEED=0` and asserts `filecmp.cmp(shallow=False)` on CSVs
- `uv.lock` is committed with hashes and CI installs with `uv sync --frozen`
- CSV/JSONL are pinned to LF in `.gitattributes`, so Windows and Linux produce the same bytes
- Routing cost comes from the pure `agent_serve/score.py`; the sim imports the core (`make drift-check`)

Outputs: [`bench/data/corpus_stats.csv`](bench/data/corpus_stats.csv), [`bench/data/strategy_matrix.csv`](bench/data/strategy_matrix.csv), and the comparison contract [`bench/baselines/strategy_matrix-golden.csv`](bench/baselines/strategy_matrix-golden.csv). `make golden-compare` regenerates everything in a temp dir and byte-compares it with the committed artifacts; the deliberate red run is in [`docs/DEMO_LOG.md`](docs/DEMO_LOG.md).

---

## The Artifacts (Every Number Has a Source)

| Artifact | Description | Rows |
|----------|-------------|------|
| `bench/data/strategy_matrix.csv` | Four strategies on corpus-v1 | 4 |
| `bench/baselines/strategy_matrix-golden.csv` | Golden baseline for regression | 4 |
| `bench/data/shadow_race.csv` | Four strategies on same arrivals | 4 |
| `bench/baselines/shadow_race-golden.csv` | Golden baseline (2% tolerance) | 4 |
| `bench/data/scale_100x.csv` | 100x corpus on CPU | 4 |
| `bench/data/cache_economics.csv` | Bootstrap CIs for $/1K sessions | 36 |
| `bench/data/strategy_failure_modes.csv` | Failure modes with measured costs | 6 |
| `bench/data/queue_crossover_detail.csv` | Per-shape crossover from queue sweep | 12 |
| `bench/data/sim_calibration.csv` | Simulator honesty table | 8 |
| `bench/data/losses.csv` | Honesty ledger: 7 failed experiments | 7 |

---

## Scope IN / OUT

| IN | OUT |
|----|-----|
| Session affinity routing | Model routing (different models per turn) |
| Prefix cache routing | Multi-region failover |
| Queue-wait vs recompute crossover | Long-running task orchestration |
| Deterministic replay | Multi-model ensembles |
| Shadow racing on identical traffic | Online learning / RL routing |
| Deterministic replay with golden baselines | |
| Calibrated simulator with honesty bounds | |
| Evidence-gated claims (no CSV, no claim) | |

---

## The ⚠️ Disclosure

**The ⚠️ rows are the ones I would attack first if I were reviewing this.**

| Strategy | Workload | ⚠️ | Why |
|----------|----------|----|-----|
| sticky | linear | ⚠️ | Hot-spotting risk at >40% single-session traffic (`bench/data/losses.csv` row 6) |
| sticky | all | ⚠️ | Session migration cost unmeasured (`bench/data/losses.csv` row 2) |
| sticky_prefix | all | ⚠️ | Lost to sticky on corpus-v1; migration cost exceeds prefix credit (`bench/data/losses.csv` row 4) |
| sticky_prefix | all | ⚠️ | Index staleness unmeasured (`bench/data/losses.csv` row 3) |
| round_robin | all | ⚠️ | 37% fewer tokens skipped vs sticky (`bench/data/losses.csv` row 4) |

The ⚠️ rows are the claims with thin or missing evidence. The adversary review is in `rfc/reviews/bench-regression-review.md` and `rfc/reviews/demo-gif-review.md`.

---

## The 7 Required Checks (All Must Pass to Merge)

`test` · `lint` (ruff) · `typecheck` (mypy) · `no-claims-without-artifact` · `nano-parity` (byte-freeze + line budgets) · `golden-compare` · `bench-regression`

The last two run real comparisons (`Makefile`):
- `make golden-compare` regenerates corpus, stats, strategy matrix, shadow race in a temp dir; byte-compares deterministic artifacts, fails on >2% deviation for shadow race (`Makefile`)
- `make bench-regression` triggers on `agent_serve/`, `sim/`, `replay/`, `traces/`, `scripts/`, `tests/` changes; fails on >2% `tokens_skipped` deviation (`Makefile`)

---

## Status

Engine pin: `vllm==0.20.2` (extra `apc`; Windows-viable line, identity gate runs on Colab by design). The simulator + shadow-race layer is tagged `v0.5.0-simulator`; the instrumented demo stack is tagged `v0.6.0-demo`; the benchmark regression guard is tagged `v0.6.1-bench-ci`. The evidence dossier and citable release is `v1.0.0`.

**Next:** First-party KV-event consumption → router-core session map on top of the prefix index.

---

*DOI: [![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.XXXXXXX.svg)](https://doi.org/10.5281/zenodo.XXXXXXX) (minted at release)*