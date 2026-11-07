# Adversary review - PR #12 "feat(sim): shadow racing on identical traffic with calibrated simulator"

Reviewer: adversary agent, different model family from the author (router-review
skill). Write scope: `rfc/reviews/` only, enforced by config. Range
019fb6a..6de883e, branch `feat/simulator-shadow-race`, tip `6de883e`. Every
observation below comes from a command I ran on this host on 2026-11-07;
verbatim output is in Evidence. Process note: by the time this review ran,
`origin/main` already pointed at the squash-merge of this same PR (`cc95a1e`),
so this is a post-merge adversarial audit of the PR's own ruleset claims.

## Verdict (summary; details and receipts below)

Do not merge, not for the physics (the measured claims are honest) but for the
gates the PR itself is selling:

1. The new `make drift-check` gate has no recorded red run in
   `docs/DEMO_LOG.md`. The red run that is recorded (commit `1cebb4b`) is a
   pytest collection error (ModuleNotFoundError), not the grep gate firing.
   Repo rule: "A gate that has never been seen failing is assumed broken."
   This gate has never been seen failing.
2. The new 2-percent bench-regression comparator has a demonstrated fail-open
   hole: a fresh value of `nan` PASSES the check, printing a worst deviation of
   0.0000%. Proven by execution on this host, below.
3. `make golden-compare` regenerates `bench/data/` in place before comparing,
   which makes the two "committed X vs golden" checks vacuous and silently
   reverts any staleness or hand-edit in the committed artifacts instead of
   failing on them.

What is clean: the claims audit, prices-as-data, the honestly UNMEASURED
calibration status, structural lockstep fairness, and reproducibility (LF
endings, byte determinism pinned by pytest). Full receipts below.

## 1. Claims - this part is clean (checked hard anyway)

Every number in the PR traces to a committed artifact. Shadow-race rows go to
`bench/data/shadow_race.csv` (with `bench/baselines/shadow_race-golden.csv` as
the contract copy). The 72,000-turn / 6,000-session scale rows, the
tokens_skipped values, and the 60.759 s CPU figure all go to
`bench/data/scale_100x.csv`; README, RFC 006 and DEMO_LOG quote the same value
and attribute it to "the host that produced the committed artifact", which is
the honest attribution.

I grepped every markdown file this PR touches for measured/percentage/GPU
calibration claims. Calibration is stated UNMEASURED in three places
(`sim/README.md` "Status: UNMEASURED on this host" with an explicit note that
no `within X%` claim is made; `docs/DEMO_LOG.md` "Calibration status: UNMEASURED
(by rule, not by omission)"; README status line calls the two-engine run "the
open item"). No `bench/data/calibration.csv` is committed, and
`colab/calibrate.ipynb` contains zero executed cell outputs. No GPU speedup
number exists anywhere; the only GPU sentences are explicit negative claims.
`uv run python scripts/check_no_claims.py` printed clean on this host.

The cost model is defensible and documented. `sim/shadow.py` prices
`tokens_total - tokens_skipped` input at list price, i.e. cached tokens are
free, plus modeled output. `sim/README.md` states the exact caveat: "It is a
routing-signal cost, not an invoice, it assumes cache reuse avoids prefill at
list price." Prices themselves are data (`docs/PRICES.md` with source_url and
as_of_date rows, parsed at run time by `sim/prices.py`, which fails closed on a
missing column or model class; `test_prices_are_data_not_code` doubles the
table and asserts the costs double).

The 100x artifact is honest about its two traps: `sim/README.md` says the
copies are "literal duplicates, so later copies find earlier copies' token ids
... the reuse columns saturate" and that the fleet is held fixed at four
instances. The numbers agree: at 100x, tokens_skipped converges across
strategies (63.6M to 64.3M), and p50 latency explodes to about 2.6 million ms,
which is fairy-tale fixed-fleet queueing, exactly as disclosed. Nit: the CSV
has no `tokens_total` column, so the saturation is only visible if you also
read the README prose.

## 2. Gates - three genuine failures, in decreasing severity

### 2a. `make golden-compare` checks a file it just overwrote

The Makefile target is:

    golden-compare:
        uv run python -m replay.matrix      # overwrites bench/data/strategy_matrix.csv
        uv run python -m sim.shadow         # overwrites bench/data/shadow_race.csv
        uv run python -m scripts.golden_compare

Then `golden_compare.py` performs `_check("committed strategy_matrix vs
golden", MATRIX, GOLDEN)` and `_check_within_tolerance("committed
shadow_race", SHADOW, SHADOW_GOLDEN)`. Because the Makefile rewrote both
"committed" files one command earlier, these checks compare freshly
regenerated output against golden. They can never fail on a stale or tampered
committed artifact; instead, any hand-edited lie in `bench/data/shadow_race.csv`
is silently erased by the gate. There is no committed-shadow-vs-golden pytest
at all (the matrix has `test_committed_matrix_matches_golden`, but even that
runs at a moment when nothing has rewritten the file, unlike the Makefile
path). The green line in DEMO_LOG "committed shadow_race within 2 percent of
golden" is therefore an assertion about the code, not the committed data. The
fix is cheap: `golden_compare.py` already regenerates into a temp dir (that
part is correct), so compare the committed files as-is and only then let the
Makefile write bench/data, or drop the in-place regeneration from the target.

### 2b. NaN fails open in the tolerance comparator (demonstrated)

I called `_check_within_tolerance` from `scripts/golden_compare.py` on crafted
files on this host:

    row-count-mismatch:     PASS=False (2 fresh rows vs 1 committed)
    nan-fresh:              within 2 percent of golden (worst deviation 0.0000%) PASS=True
    inf-fresh:              PASS=False (deviation=inf%)
    strategy-key-mismatch:  PASS=False (strategy fresh='tresdense' committed='sticky')
    column-mismatch:        RAISED KeyError (fails closed via crash)
    zero-base-vs-big-fresh: PASS=False (deviation=100.00%)
    empty-golden:           PASS=False (0 fresh rows vs 1 committed)
    within-tolerance-001f:  PASS=True (deviation 0.0006 percent)

The `nan` row is the hole: `abs(nan - base) / base` is `nan`, `nan >
tolerance` is False, so every NaN fresh cell passes, and it even poisons the
printed worst-deviation figure into a hard 0.0000 percent. Today the sim's
writer cannot emit `nan`, which is the only reason this is not yet
exploitable, but the job of this gate is to fail on drift and NaN is drift.
Add a finite-number guard (math.isfinite) to `_check_within_tolerance`, and
make the NaN case part of the gate self-test.

### 2c. `drift-check` red run missing; the Makefile grep does not pin location

The DEMO_LOG entry title is "one-`def score` drift gate + 2 percent shadow
bench-regression ... red-first contract commit `1cebb4b` -> collection error".
That red run proves the test module failed to import. It does not demonstrate
`make drift-check` firing on a duplicate `def score`. No red run of the
Makefile target exists in DEMO_LOG. Repo rule 1 (AGENTS.md) is explicit: a gate
that has never been seen failing is assumed broken.

Worse, the two implementations of the gate are not equivalent and nobody has
verified which is weaker, because neither has been observed failing as a gate.
The Makefile grep counts matches under `agent_serve/` and `sim/` jointly
(count -ne 1) without asserting where the one hit lives: a repo with the score
definition deleted from `agent_serve/` and duplicated into `sim/` can reach
count=1 and pass the Makefile gate. The pytest twin,
`tests/test_sim.py::test_score_is_defined_exactly_once`, does pin
`hits[0] == agent_serve/score.py`, so it is the stronger of the two. To make
the Makefile claim true: require at least one anchored `def score(`/ hit inside
`agent_serve/` specifically, and record a deliberate red run (a throwaway
second definition in a sandbox commit) in DEMO_LOG.

Green state is real, and I verified it: on this host,
`grep -rnE "^def score\(" agent_serve/ sim/ | wc -l` returns 1, at
`agent_serve/score.py:34`. The 2 percent tolerance itself is properly
introduced: documented in ADR 006 decision 4, and self-tested red at 2.91
percent (DEMO_LOG records the baseline push from sticky 532496 to 548471, gate
exits 1). That is the one new gate with a demonstrated failure. Also note the
tolerance cannot hide cross-process nondeterminism:
`tests/test_replay_determinism.py::test_shadow_race_matches_golden` pins fresh
shadow output byte-identical to golden in two separate subprocesses, which is
stricter than the 2 percent gate. Keep that test; it is the real reproducibility
gate.

## 3. Science - fair, with two modeling artifacts worth recording

Lockstep fairness is structural and real. `shadow_race` builds one
`Simulator` per strategy; each owns its own `SimState`, `BackendState`,
`PrefixIndex`, event heap, and cursor; identical `Request` values (same
session, token ids, timestamp) are handed to each strategy in one shared
ordered stream produced by the deterministic `trace_order`. I looked for a
path where one strategy's decisions could touch another's pool, timeline, or
KV state, and found none.

But the fairness test is nearly tautological. It asserts that the recorded
arrival timelines are identical, yet `Simulator._route` appends
`request.timestamp` verbatim, so the assertion can only catch a broken driver
loop. It could not detect, for example, a module-level singleton `PrefixIndex`
slipping in later. The protection here is code inspection, not the test. Add a
direct independence assertion: route a poisoned request through one simulator
and assert the other simulators' tokens_skipped and evictions did not move.

Scouting mutates the cache being scored. `PrefixIndex.lookup` refreshes LRU
recency on a hit ("a hit is a use"), and `sim/strategies._choose` calls
`lookup` on every backend to build candidates, including backends it does not
route to. So `least_loaded` and `sticky_prefix` alter their own eviction order
merely by evaluating it. This is a within-strategy artifact, not a fairness
leak, but a real router reading cache truth does not touch engine LRU.
Document it, or give `_choose` a non-mutating peek.

Cache hits are priced free but paid in nothing. `_route` computes service
time from the full `len(token_ids)` even when tokens were counted as
`tokens_skipped` i.e. hits have zero latency credit while having full cost
credit. The nano snapshot does the opposite: `nano/nano_sim.py` shrinks
service time for hits. One of the two models is wrong. The core is
conservative (no claim is inflated), but the CSV serves cost and latency
columns from a model where a cached token is simultaneously free in cost and
slow in latency; the honest limits section should say so.

p50/p99 are sane: nearest-rank on a sorted list, no interpolation machinery,
empty list returns 0.0, and the rank is clamped to the list length. Harmless
quirk: banker's rounding in the rank formula makes the median land on the
lower median for even-length lists.

Calibration harness (needs fixing before it produces the number):
`sim/calibrate.py::measure_once` times a full OpenAI-compatible chat
completion with max_tokens=1, one sample per length, no warmup, and
overhead_ms=0 by default. The committed error_pct will confound decode, network
and server queue time, plus single-sample noise, with the prefill model's
error. The notebook does assert the 25/15 percent bounds at run time, which is
good, but a noisy harness could fail those bounds for the wrong reason. Fix the
measurement design before the number exists.

## 4. Reproducibility - green (real output, not paraphrase)

Full verification on this host:

    uv run pytest -m "not gpu" -q        -> 102 passed, 7 skipped, 5 deselected in 442.35s
    uv run ruff check .                  -> All checks passed!
    uv run mypy                          -> Success: no issues found in 34 source files
    uv run python scripts/check_no_claims.py -> clean

and targeted: `uv run pytest tests/test_sim.py tests/test_replay_determinism.py -q`
-> 20 passed. `uv run python -m scripts.golden_compare` -> all artifacts
byte-identical or within 2 percent (worst shadow deviation 0.0000 percent).

Line endings and formatting: `git ls-files --eol` reports i/lf w/lf for
`bench/data/shadow_race.csv`, `bench/data/scale_100x.csv`, the golden copy, and
`traces/recorded/corpus-v1.jsonl`; writers use newline="\n" plus
lineterminator="\n"; `.gitattributes` enforces eol=lf. Numeric formatting is
pinned (:.2f / :.8f / :.3f), and both direct-script and `-m` invocations are
supported in `sim/shadow.py` and `sim/run_scale.py`. No python2-style stragglers
found.

Continuity worth advertising: `bench/baselines/strategy_matrix-golden.csv` is
unchanged from PR 11, and it passes byte-identical through the NEW event loop
(`replay/matrix.py` was rewritten onto `sim/core.py`). The rewrite reproduces
the committed baseline exactly. That is the strongest determinism evidence in
the PR and it is buried.

Cosmetic fabrications in docs: `sim/README.md` quotes the grep hit as
`agent_serve/score.py:24:def score(...)` with an elided signature; the real
definition is at line 34, and DEMO_LOG quotes it correctly. Fix the line
number so the quoted terminal output is verbatim.

## Fix list (must, before the gate claims stand)

1. Record a deliberate red run of `make drift-check` in `docs/DEMO_LOG.md`
   (throwaway duplicate `def score` in a sandbox commit), and make the
   Makefile grep pin at least one anchored `def score(` hit inside
   `agent_serve/` specifically.
2. Add a finite-number guard to `_check_within_tolerance` so a fresh NaN
   fails, and cover the NaN case in a gate self-test.
3. In `make golden-compare`, either stop regenerating `bench/data/` in place
   before the committed-vs-golden checks, or move those checks onto the
   pre-regeneration committed bytes so a stale or tampered artifact fails
   instead of being silently rewritten.

Nits (may ride along): independence-assertion fairness test; non-mutating
candidate peek in `_choose`; a `tokens_total` column in the scale CSV so the
saturation disclosure is data, not prose; `score.py:24` to `:34` in
`sim/README.md`; document that cache hits carry zero latency credit in the
core model.


VERDICT: REJECT - the PR sells its own gates as the merge justification, but failure behavior is unproven or fails open: `make drift-check` has no recorded red run, the new 2 percent comparator demonstrably passes a NaN fresh value, and `make golden-compare` rewrites `bench/data/` before the committed-vs-golden checks so those checks are vacuous.
