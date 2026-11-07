# ADR 006 — Simulator imports the production score; shadow racing is lockstep

Status: accepted · Date: 2026-11-07 · RFC: `rfc/006-simulator-shadow-race.md`

## Context

Part 7 needed a simulator that could evaluate routing strategies on identical
traffic without re-deriving the routing score, plus a benchmark regression that
fails when simulator output drifts from its golden baseline.

## Decisions

1. **Import, do not reimplement.** `sim/strategies.py` calls
   `agent_serve.score.score`. `make drift-check` and
   `test_score_is_defined_exactly_once` fail if `def score` appears more than
   once under `agent_serve/` or `sim/`.
2. **Lockstep shadow racing.** All strategies receive the same ordered
   `Request` values; each owns an independent `Simulator` (backend pool +
   prefix index). Arrival timelines are asserted equal.
3. **Prices are data.** `docs/PRICES.md` is parsed at run time; no dollar
   constants in code.
4. **2% bench-regression tolerance.** `shadow_race.csv` is compared numerically
   to `bench/baselines/shadow_race-golden.csv`; key columns must match exactly,
   every number must stay within 2% relative deviation.
5. **No fabricated calibration.** The harness and acceptance bounds ship; the
   measured number waits for the Colab run and a committed
   `bench/data/calibration.csv`.

## Consequences

- The simulator cannot diverge from production scoring without failing CI.
- A strategy cannot benefit from another strategy's cache state or arrival
  timing.
- Price changes are one-row edits plus an artifact regeneration; stale dollar
  values become visible in `bench/data/shadow_race.csv`.
- The README honestly reports calibration as UNMEASURED until a real engine
  run exists, which is weaker than a quoted percentage but defensible.
- Numeric golden comparison trades byte-exactness for a documented tolerance,
  because latency percentiles can shift with platform floating-point
  formatting; the 2% band is the contract, not an excuse.
