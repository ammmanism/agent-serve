# sim — discrete-event simulator and shadow racing

The simulator exists to answer one question: **given the same traffic, which
routing strategy would win?** It answers it without a GPU, without a network,
and without a second implementation of the routing score.

- Event loop: [`sim/core.py`](core.py) — `heapq`, injected `ManualClock`, no
  sleeps, no wall clock, no I/O.
- Strategies: [`sim/strategies.py`](strategies.py) — thin `fn(state, request)`
  wrappers around the production score.
- Shadow race: [`sim/shadow.py`](shadow.py) — every strategy races the same
  arrivals with its own backend pool.
- Prices: [`docs/PRICES.md`](../docs/PRICES.md) — data, read at run time.
- Calibration harness: [`sim/calibrate.py`](calibrate.py) plus the Colab
  runbook [`colab/calibrate.ipynb`](../colab/calibrate.ipynb).

## Zero duplication: one `def score`

Routing cost is not reimplemented here. Every strategy builds a frozen
`RouteCandidate` and calls `agent_serve.score.score`. The gate is literal:

```
$ grep -rn "def score" agent_serve/ sim/
agent_serve/score.py:24:def score(candidate: RouteCandidate, ...) -> float:
```

Exactly one hit. `make drift-check` and
`tests/test_sim.py::test_score_is_defined_exactly_once` fail if a second
definition appears under `agent_serve/` or `sim/`. **That is the answer to
"how do you know sim and prod don't diverge?"** — the sim does not have its own
scoring logic to drift. A second implementation would fail CI, not code review.

## Shadow racing is fair by construction

`shadow_race(records)` creates one `Simulator` per strategy, then drives them in
lockstep: for each arrival, every strategy's `handle()` is called with the same
`Request` (same session id, the same token ids, the same timestamp). Each
simulator owns an independent backend pool and prefix index, so strategies
cannot see or poison each other's cache state. The test asserts that the
recorded arrival timelines are identical across strategies.

Output columns (`bench/data/shadow_race.csv`):

| column | meaning |
| --- | --- |
| `strategy` | registered strategy name |
| `tokens_skipped` | prompt tokens served from the per-instance prefix cache |
| `p50_latency_ms`, `p99_latency_ms` | queued service time (synthetic model, see limits) |
| `cost_per_session_usd_budget` | dollars per session at the `budget` price point |
| `cost_per_session_usd_standard` | dollars per session at the `standard` price point |
| `cost_per_session_usd_premium` | dollars per session at the `premium` price point |

The artifact is [`bench/data/shadow_race.csv`](../bench/data/shadow_race.csv);
the contract copy is
[`bench/baselines/shadow_race-golden.csv`](../bench/baselines/shadow_race-golden.csv).
`make golden-compare` regenerates the race and fails when any number deviates
from the golden baseline by more than 2% (key columns must match exactly).

## Prices are data, not code

[`docs/PRICES.md`](../docs/PRICES.md) is the only place dollar values live.
`sim/prices.py` parses that table; `sim/shadow.py` calls it at run time. Change
a price, re-run `python -m sim.shadow`, get a new CSV. There are no price constants
in code — the loader fails closed on a missing column or model class,
so a half-edited table cannot silently produce a cost number.

The cost model prices the tokens the router avoids: `tokens_total -
tokens_skipped` input tokens plus modeled output tokens, divided by sessions.
It is a **routing-signal cost**, not an invoice — it assumes cache reuse avoids
prefill at list price. The provenance table records where each list price came
from and when.

## Calibration: bounds before numbers

> A simulator without calibration error bounds is a video game, not a
> benchmark.

The prefill model is deliberately linear:
`predicted_prefill_ms = overhead_ms + prompt_tokens / tokens_per_second * 1000`.
`sim/calibrate.py` measures a live OpenAI-compatible endpoint (vLLM, SGLang, or
any compatible server) at several prompt lengths and writes:

```
engine,model,prompt_tokens,measured_prefill_ms,predicted_prefill_ms,error_pct
```

to `bench/data/calibration.csv`. The runbook is
[`colab/calibrate.ipynb`](../colab/calibrate.ipynb): it starts a vLLM server and
an SGLang server on the same GPU, runs the harness against both, and commits the
CSV.

### Acceptance bounds

| metric | bound |
| --- | --- |
| per-point absolute relative error | <= 25% |
| mean absolute error across points | <= 15% |
| engines | at least two (vLLM and SGLang, or vLLM and an OpenAI-compatible API) |

### Status: **UNMEASURED on this host**

No calibration row has been committed yet, so no "within X%" claim is made
here. This machine has no GPU and no vLLM/SGLang install (heavy compute policy:
Colab only), and rule 1 of this repo forbids a number without an artifact. Run
the Colab notebook, commit `bench/data/calibration.csv`, and replace this
paragraph with the measured table — the harness and the bounds already exist so
the measurement is a run, not a redesign.

What *is* verified locally: the harness itself, against a deterministic mock
engine
(`tests/test_sim.py::test_calibration_harness_against_openai_compat`), and the
error math (`test_calibration_error_math`). The mock proves the round trip, not
the accuracy of a real engine.

## 100x scale on CPU

[`sim/run_scale.py`](run_scale.py) replays corpus-v1 multiplied to 100x
sessions (72,000 turns) with synthetic time offsets. The measured CPU seconds
are committed in [`bench/data/scale_100x.csv`](../bench/data/scale_100x.csv);
the race of all four strategies took 60.759 s on the host that produced the
committed artifact. No GPU timing is claimed, because none was measured.

The scale artifact is for **CPU cost**, not cache conclusions: copies are
literal duplicates, so later copies find earlier copies' token ids in the prefix
index and the reuse columns saturate. The fleet is held fixed at four instances
to stress the same routing decision under 100x load, which is why p50/p99 grow
with the queue rather than staying flat.

## Honest limits

- Latency is a service-model output (`tokens_per_second`, output tokens per
  request), not a hardware measurement. Compare strategies to each other; do
  not quote the milliseconds as a machine claim.
- The prefix index models whole-instance cache flushes via a generation bump;
  `PrefixIndex` performs LRU victim selection inside the token budget.
- The synthetic corpus is cumulative by design. Real traffic has cache misses
  that this corpus cannot represent.
- Calibration is pending a real engine run (see status above). Until then, the
  simulator is a fair strategy comparator, not a calibrated performance oracle.

## Reproduce

```bash
uv run python -m sim.shadow       # bench/data/shadow_race.csv
uv run python -m sim.run_scale    # bench/data/scale_100x.csv (~61 s CPU)
uv run python -m replay.plot      # docs/assets/shadow_race_tokens.png
uv run pytest tests/test_sim.py tests/test_replay_determinism.py -q
```
