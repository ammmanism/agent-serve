# agent-serve

[![ci](https://github.com/ammmanism/agent-serve/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ammmanism/agent-serve/actions/workflows/ci.yml)
[![checks](https://img.shields.io/badge/required_checks-7-2ea44f)](https://github.com/ammmanism/agent-serve/blob/main/.github/rulesets/main.json)
[![python](https://img.shields.io/badge/python-3.11%2B-3776ab)](pyproject.toml)
[![evidence](https://img.shields.io/badge/claims-evidence--gated-8a2be2)](docs/DEMO_LOG.md)

Session-aware LLM router for agentic workloads.

> **Thesis:** cache affinity and load balancing are the same queueing problem,
> viewed through different clocks. This repo makes that equivalence executable
> — the router consumes first-party KV events from its own engine, so cache
> truth is *verified, not scraped*.

**The discipline a visitor can audit in one click:** every quantitative claim
traces to a committed artifact under `bench/data/`/`docs/` — enforced by CI
(`scripts/check_no_claims.py`) — and every gate has a deliberate red run
recorded in [`docs/DEMO_LOG.md`](docs/DEMO_LOG.md). *A gate that has never
failed is assumed broken.*

## The build-out arc

| # | PR (merged) | Tag | What it proves |
| - | ----------- | --- | -------------- |
| 1 | [#3](https://github.com/ammmanism/agent-serve/pull/3) | — | single-idea nano router: CHBL bounded-load routing executable end-to-end, adversary-reviewed (`rfc/reviews/adversary-pr-3.md`), with queue-externality demo |
| 2 | [#5](https://github.com/ammmanism/agent-serve/pull/5) | [`v0.1.1-chbl-parity`](https://github.com/ammmanism/agent-serve/releases/tag/v0.1.1-chbl-parity) | tests-first extraction: four 1000-example Hypothesis properties that found the counterexample the demo hid, plus byte-freeze drift gates (`scripts/freeze_nano.py`) |
| 3 | [#6](https://github.com/ammmanism/agent-serve/pull/6) + [#7](https://github.com/ammmanism/agent-serve/pull/7) | [`v0.2.0-prefix-index`](https://github.com/ammmanism/agent-serve/releases/tag/v0.2.0-prefix-index) | engine-aligned radix prefix index: block hashes byte-identical to the pinned vLLM (`vllm==0.20.2`), verified on Colab [`9/9` — log](docs/DEMO_LOG.md) |

## Where the interesting parts live

| Path | One-liner |
| ---- | --------- |
| `agent_serve/consistent_hash.py` | bounded-load ring (Google CHBL) with vnode digests, walk-under-slack, duplicate/collision guards |
| `agent_serve/prefix_index.py` | per-instance radix tree: longest-prefix lookup, LRU token budget with real eviction, epoch invalidation, + `chain_block_hashes` replicating the engine's parent-chained hash |
| `nano/nano_router.py` | the frozen idea-grade snapshot the core was extracted from (`scripts/freeze_nano.py` keeps it byte-true) |
| `rfc/001-nano-router.md` · `rfc/002-prefix-index.md` | design docs including the *contradiction the task brief itself couldn't survive* (see next section) |
| [`tests/`](tests/) — `test_consistent_hash` · `test_nano_parity` · `test_prefix_index` · `test_apc_compat` | Hypothesis properties, 10k-input nano parity, engine hash-identity gate at {16, 32} |
| `colab/test_apc_compat.ipynb` | the runbook that ran the engine-identity gate on Colab (heavy compute policy: never on the dev laptop) |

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
`bench-regression` — the last two are pre-wired sockets that activate the day
`sim/` emits `bench/data/` CSVs (next build-out step).

## Status

Engine pin: `vllm==0.20.2` (extra `apc`; Windows-viable line, identity gate
runs on Colab by design). Roadmap in queue: `sim/` event-loop →
first-party KV-event consumption → `bench/data/` CSVs → router-core
session map on top of the prefix index.
