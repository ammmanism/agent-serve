# RFC 006 — Discrete-event simulator, shadow racing, calibration

Status: accepted · Branch: `feat/simulator-shadow-race` · Tags: `v0.5.0-simulator`

## 1. Problem

The repo can replay one strategy at a time on a fixed corpus
(`replay/matrix.py`). That answers "what did strategy X do?" but not the
question a traffic team actually asks: **given identical arrivals, which
strategy wins on reuse, tail latency, and cost?**

Two failure modes must be designed out:

1. **Unfair comparison.** If strategy A sees different arrival timestamps, a
   warmed cache, or another strategy's evictions, the comparison is a
   measurement of the harness, not the strategy.
2. **Simulator drift.** If `sim/` reimplements routing cost, the simulator can
   disagree with production forever without anyone noticing.

## 2. One source of truth for scoring

`sim/strategies.py` imports `agent_serve.score.score` and builds a frozen
`RouteCandidate` per backend. There is no scoring formula in `sim/`.

```
$ grep -rn "def score" agent_serve/ sim/
agent_serve/score.py:24:def score(candidate: RouteCandidate, ...) -> float:
```

The gate is both a test (`test_score_is_defined_exactly_once`) and a Makefile
target (`make drift-check`). A second definition fails CI. This is the direct
answer to "how do you know sim and prod don't diverge?": the sim has nothing to
diverge *with*; it calls the production function.

## 3. Event loop

`sim/core.py` is a discrete-event loop:

- a `heapq` of `(timestamp, kind_order, sequence)` events;
- `arrival`, `completion`, and `eviction` events;
- an injected `ManualClock` that moves backward-proof and only to event
  timestamps;
- no wall clock, no `sleep`, no threads, no I/O.

At equal timestamps, completions are dispatched before arrivals so capacity is
released before the next routing decision; eviction runs last. The
`sequence` field breaks remaining ties deterministically.

Each backend owns a `PrefixIndex` (token budget + LRU) and a `free_at` FIFO
service model. Cache eviction at the engine level is modeled as a generation
bump; the index still performs victim selection inside its token budget.

## 4. Fairness by construction

`sim/shadow.py` creates one `Simulator` per strategy and drives them in
lockstep:

```python
for request in requests:          # one shared arrival stream
    for name in names:
        sims[name].handle(request)
```

Every strategy receives the same `Request` object values (session, token ids,
timestamp) and owns an independent backend pool. The test asserts the recorded
timelines are identical across strategies. The fairness claim is therefore
structural: there is no scheduling decision that could give one strategy a
different arrival time.

## 5. Prices are data

`docs/PRICES.md` is a markdown table with `provider`, `model_class`,
`$/1K_input_tokens`, `$/1K_output_tokens`, `source_url`, `as_of_date`.
`sim/prices.py` parses it at run time and fails closed on missing columns or
model classes. There are no dollar constants in Python. Change a row, rerun the
race, and the artifact changes — the provenance and the number cannot separate.

The cost column prices the tokens the router avoids
(`tokens_total - tokens_skipped` input plus modeled output), divided by
sessions. It is a routing-signal cost, not an invoice.

## 6. Calibration, or it is a video game

The prefill model is linear:
`predicted_prefill_ms = overhead_ms + prompt_tokens / tokens_per_second * 1000`.
`sim/calibrate.py` measures any OpenAI-compatible endpoint (vLLM, SGLang, or a
compatible API) at several prompt lengths and writes
`bench/data/calibration.csv`.

Acceptance bounds:

| metric | bound |
| --- | --- |
| per-point absolute relative error | <= 25% |
| mean absolute error | <= 15% |
| engines | at least two |

The runbook is `colab/calibrate.ipynb`: vLLM and SGLang on the same GPU, same
model, same prompt lengths, merged into one CSV. Until that artifact is
committed, `sim/README.md` reports **UNMEASURED** and makes no accuracy claim.
The harness and error math are tested against a mock engine locally; the mock
proves the round trip, not real-engine accuracy.

## 7. Scale artifact

`sim/run_scale.py` multiplies corpus-v1 to 100x sessions (72,000 turns) and
races all strategies on CPU. `bench/data/scale_100x.csv` records the measured
CPU seconds (60.759 s on the host that produced the committed artifact). No GPU
speedup is claimed: the GPU number was not measured, so it does not exist in
this repo.

## 8. Rejected alternatives

- **Reimplement score in `sim/` for speed.** Rejected: that is the drift the
  grep gate exists to prevent.
- **Run strategies sequentially on the same trace object.** Rejected: shared
  mutable prefix state contaminates the comparison; each strategy gets its own
  pool.
- **Hard-code prices in `shadow.py`.** Rejected: unprovable `$/session` and a
  silent stale number after a provider price change.
- **Commit invented calibration bounds.** Rejected by rule 1: a bound without a
  CSV is a hallucination. The repo ships the harness and the acceptance
  criteria instead.
- **Scale instances with sessions at 100x.** Rejected for the committed
  artifact: holding the fleet fixed stresses the routing decision; scaling the
  fleet would hide saturation. The CSV documents the choice.

## 9. Open questions

- Should the 100x run scale fleet size proportionally to report per-instance
  queueing instead of saturation?
- Should calibration fit `tokens_per_second` and `overhead_ms` per engine
  instead of comparing against one global constant?
- Should shadow racing include a randomized tie-break variant to measure how
  much of the affinity win depends on deterministic pinning?
