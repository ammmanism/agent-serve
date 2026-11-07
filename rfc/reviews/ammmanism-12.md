# Adversary review — PR #12 `feat/simulator-shadow-race` (HEAD `6de883e`)

Scope: `git diff origin/main...HEAD` at `6de883e` (commits `1cebb4b` +
`6de883e`) plus `sim/core.py`, `sim/shadow.py`, `sim/strategies.py`,
`scripts/golden_compare.py`, `Makefile`, `sim/README.md`. Every output below
is verbatim from this host, 2026-11-07. Process note: the repo moved during
the review — `origin/main` is now `cc95a1e` (#12 squash) followed by
`579e1ee` (#13 gate hardening); this verdict is on `6de883e` as instructed,
and §5 records what #13 already closes.

## 1. Claims — clean (checked, not assumed)

- **Calibration is UNMEASURED and stays that way.** No
  `bench/data/calibration.csv` exists (dir listing: corpus_stats, queue_sweep,
  scale_100x, shadow_race, strategy_matrix only). `sim/README.md` "Status:
  **UNMEASURED on this host**" explicitly makes no "within X%" claim;
  DEMO_LOG says "UNMEASURED (by rule, not by omission)"; README calls the
  two-engine run the open item. `colab/calibrate.ipynb` has zero executed
  cell outputs (`outputs: 0`, all execution_count None) — it is a runbook
  whose asserts enforce the 25%/15% bounds at run time, not a record of
  results. The bounds are acceptance criteria, not measurements.
- **No GPU speedup anywhere.** Only negative statements ("No GPU timing is
  claimed, because none was measured").
- **100x artifact is real and honestly labelled.** I re-ran
  `uv run python -m sim.run_scale` on this host: `62.3s CPU` vs committed
  `60.759` (wall clock), and every deterministic column matches the
  committed `bench/data/scale_100x.csv` byte-for-byte (tokens_skipped
  64115217/63626245/64312256/64029004, identical p50/p99).
  `sim/README.md` states both traps explicitly — duplicate copies saturate
  the reuse columns, fleet held fixed at four instances — and the numbers
  corroborate it (reuse converges 63.6-64.3M across strategies,
  p50 ~ 2.6e6 ms).
- `uv run python scripts/check_no_claims.py` -> `clean`. Caveat: the gate
  exempts an entire file once it cites any `bench/` path, so I audited the
  claim lines by hand as well.

## 2. Gates — three findings at `6de883e`

**(a) The 2% tolerance passes a NaN fresh value (executed).**
Extracted `git show 6de883e:scripts/golden_compare.py` to a temp dir and
called `_check_within_tolerance` on crafted files:

    nan-fresh:       PASS=True   ("within 2% of golden (worst deviation 0.0000%)")
    inf-fresh:       PASS=False  (deviation=inf%)
    key-mismatch:    PASS=False  (strategy fresh='round_robin' committed='sticky')
    row-missing:     PASS=False  (0 fresh rows vs 1 committed)
    col-missing:     RAISED TypeError (fails closed by crash)
    drift-3pct:      PASS=False  (deviation=3.00%)
    zero-base:       fails closed (1e-12 floor makes any nonzero deviation huge)

Root cause: `abs(nan - base)/...` is `nan`, `nan > tolerance` is False, and
`worst = max(0.0, nan)` keeps `0.0` — so a poisoned cell not only passes, it
prints a perfect worst deviation. Row count, strategy keys, zero base and
missing columns are all fail-closed; only non-finite values are not.

**(b) The one-`def score` gate is unproven at this SHA.** The count is 1 and
correct (`agent_serve/score.py:34:def score(`), but the DEMO_LOG entry
titled as the red run for the drift gate is a pytest *collection* error
(`ModuleNotFoundError: sim.calibrate`), not the grep gate firing — AGENTS.md:
"a gate that has never been seen failing is assumed broken". The Makefile
also counts `agent_serve/` and `sim/` jointly without pinning location:
delete the definition from `agent_serve/` and add one under `sim/` and
`count -ne 1` is still satisfied; only the pytest twin
(`hits[0] == agent_serve/score.py`) pins it.

**(c) `make golden-compare` checks files it just overwrote.** The target runs
`python -m replay.matrix` and `python -m sim.shadow` — both write into
`bench/data/` — and only then performs `_check("committed strategy_matrix vs
golden", ...)` and `_check_within_tolerance("committed shadow_race", ...)`.
Those two "committed" comparisons therefore evaluate freshly regenerated
output and can never fail on a stale or hand-edited artifact; the DEMO_LOG
green line "committed shadow_race within 2% of golden" is evidence about the
code, not about the committed bytes. The golden baselines themselves are
never regenerated, so baseline tampering *is* caught — the data copies are
not.

## 3. Shadow race — fair by construction; two modeling nits

- Independent pools are real: one `Simulator` per strategy, each with its own
  `SimState`, `BackendState`, `PrefixIndex`, heap, cursor and `session_pin`;
  shared objects are frozen (`SimConfig`, `Request`) and
  `PrefixIndex.insert` copies tokens into tuples, so no cross-strategy
  mutation path exists. Identical arrivals: one `trace_order` stream, each
  request handed to every strategy via `handle()`.
- The fairness test is weaker than it looks: `_route` records
  `request.timestamp` verbatim, so "timelines identical" only catches a
  broken driver loop — a shared singleton index would sail through. Code
  inspection, not the test, carries the claim; a poisoning assertion
  (mutate one simulator, assert the others' `tokens_skipped`/`evictions`
  unmoved) would make it a real gate.
- Percentile: intent is nearest-rank, but `int(round(p/100*n + 0.5)) - 1` is
  off by one when the exact rank is an integer (banker's rounding): n=10 p50
  -> 6th element (want 5th), n=100 p99 -> max (want 99th). On the committed
  corpus (n=720) p50=360th and p99=713th are correct, and the formula is
  deterministic, so cross-strategy comparison stays apples-to-apples. Worth
  a docstring correction.
- Cost model is sane: `(tokens_total - tokens_skipped)` input at list price
  plus `requests x output_tokens` output, divided by unique sessions; prices
  parsed at run time from `docs/PRICES.md` with fail-closed column/class
  checks; `test_prices_are_data_not_code` doubles the table and asserts the
  costs double. Ordering is plausible (sticky = most skipped = cheapest).
  The caveat is documented ("routing-signal cost, not an invoice").

## 4. Determinism — green (real output)

    uv run python -m scripts.golden_compare        # at 6de883e, and again post-hardening
    golden-compare: strategy_matrix vs golden byte-identical
    golden-compare: committed strategy_matrix vs golden byte-identical
    golden-compare: shadow_race within 2% of golden (worst deviation 0.0000%)
    golden-compare: committed shadow_race within 2% of golden (worst deviation 0.0000%)
    golden-compare: corpus-v1 byte-identical
    golden-compare: corpus_stats byte-identical
    golden-compare: all artifacts byte-identical or within 2% of committed baselines
    EXIT=0

    uv run pytest tests/test_sim.py tests/test_replay_determinism.py -q  -> 20 passed
    uv run pytest -m "not gpu" -q   (at the hardening SHA)  -> 103 passed, 7 skipped, 5 deselected in 823.13s
    uv run python scripts/check_no_claims.py -> clean

Line endings: byte-inspected `shadow_race.csv`, `shadow_race-golden.csv`,
`scale_100x.csv`, `strategy_matrix.csv`, `strategy_matrix-golden.csv`,
`corpus_stats.csv` — 0 CRLF pairs, LF-terminated; writers use
`newline="\n"` + `lineterminator="\n"`; formats pinned (`:.2f`, `:.8f`,
`:.3f`); regenerated corpus and stats are byte-identical. Nit: `rfc/006`
still quotes the grep proof as `score.py:24:def score(...)`; the real hit is
`:34` (root README already corrected).

## 5. Remediation already on main (repo moved mid-review)

`579e1ee` (#13) closes all three findings: `math.isfinite` + column-set and
missing-value guards plus `test_shadow_tolerance_gate_fails_closed` (covers
NaN, key, columns, drift); `scripts/drift_check.py` pins the single score to
`agent_serve/score.py` and DEMO_LOG now records a real red run
(`.tmp_drift/bad_score.py` -> gate exits 1); the golden-compare target no
longer rewrites `bench/data/` first, so the committed-vs-golden checks are
live. The verdict below is on `6de883e` — re-run this checklist against the
merged state before treating #13 as closing it.

VERDICT: REJECT — at 6de883e the PR's headline 2% bench-regression gate fail-opens (a fresh NaN passes and prints "worst deviation 0.0000%", executed above), the one-`def score` gate has no recorded red run of the grep target, and `make golden-compare` rewrites `bench/data/` before its "committed vs golden" checks, making them vacuous.
