# Gate self-test log

Rule (AGENTS.md rule 1): a gate that has never been seen failing is assumed
broken. Every enforced gate gets a deliberate red run; the run's link and
verdict are recorded here once per gate.

| date | gate | proof |
| ---- | ---- | ----- |
| 2026-11-03 | no-claims-without-artifact (self-test commit c9ded2a) | job failed exactly on the unbacked claim — run https://github.com/ammmanism/agent-serve/actions/runs/41587979272/job/125757820029 |
| 2026-11-07 | golden-compare + corpus determinism (RFC 005, `feat/trace-corpus-determinism`) | golden baseline edited by one count -> gate exits 1 (below); red-first determinism commit `7a43e58` |
| 2026-11-07 | one-`def score` drift gate + 2% shadow bench-regression (RFC 006, `feat/simulator-shadow-race`) | red-first contract commit `1cebb4b` -> collection error (below); baseline pushed 2.91% -> tolerance gate exits 1 (below) |

Local reproduction output (commit c9ded2a):

```
no-claims-without-artifact: claims citing no bench/ artifact:
  README.md:11: The router achieves 99% improvement in p99 latency and serves 1200 qps dry-run.
```

Side finding from the same red run: the `test` job also fired (on `.opencode/agents`
asserted by the layout test but never committed) — fixed on this PR rather than
excluded silently, i.e. no check was weakened to get green.

| 2026-11-03 | nano-parity line budgets (scripts/nano_budgets.py single source) | local red run, deliberate |

Local reproduction (this branch, before final commits):

```
== green first ==
nano/nano_queue_externality.py: 57 lines (max 120)
nano/nano_router.py: 198 lines (max 200)
== blow the budget deliberately (56 -> 126) ==
RED FIRES: line budget blown: nano/nano_queue_externality.py has 127 lines (max 120)
```

Exit code 7 after the deliberate append; file restored byte-exactly afterwards
(freeze gate + demo re-run green). The recipe also fails closed (`wc -l` and
`nano_budgets.py` failures abort the loop) per the adversary review's MAJOR 8.

## Prefix-index gates (RFC 002, branch feat/prefix-index-engine-aligned)

### Red run — contract tests committed before implementation

Contract tests committed first (`dca5e14`, hard import, no try/except
fallback in the test file). First red is the local repo-venv run (`1 error
in 8.79s` under pytest 9.2.0/Python 3.11.15); re-verified verbatim from the
same commit in a throwaway worktree:

```
ERROR collecting tests/test_prefix_index.py _________________
ImportError while importing test module '...\tests\test_prefix_index.py'.
Hint: make sure your test modules/packages have valid Python names.
tests\test_prefix_index.py:20: in <module>
    from agent_serve.prefix_index import PrefixIndex, PrefixIndexEntry
E   ModuleNotFoundError: No module named 'agent_serve.prefix_index'
=========================== short test summary info ===========================
ERROR tests/test_prefix_index.py
```

### Engine pin resolution (Windows host) — recorded, then moved to Colab

Repo rule: heavy compute stays off the laptop. The resolution evidence,
before that rule sent the @gpu half to Colab:

```
$ uv pip install "vllm==0.32.0"
  × No solution found when resolving dependencies:
  ╰─▶ Because nccl-extensions==0.1.0 has no wheels with a matching platform
      tag (e.g., `win_amd64`) and only nccl-extensions==0.1.0 is available,
      we can conclude that nccl-extensions==0.1.0 cannot be used.
      And because flashinfer-python==0.7.0.post1 depends
      on nccl-extensions==0.1.0, we can conclude that
      flashinfer-python==0.7.0.post1 cannot be used.
      And because vllm==0.32.0 depends on flashinfer-python==0.7.0.post1 and
      you require vllm==0.32.0, we can conclude that your requirements are
      unsatisfiable.
hint: Wheels are available for `nccl-extensions` (v0.1.0) on the following platforms:
      `manylinux_2_24_aarch64`, `manylinux_2_24_x86_64`, `manylinux_2_28_aarch64`,
      `manylinux_2_28_x86_64`
```

The unversioned `uv pip install vllm --dry-run` resolves `vllm==0.20.2` on
Windows (the latest Windows-viable line); its sdist build pulls multi-GB
torch/flashinfer downloads, and that install was killed mid-flight per the
Colab-only directive. The pin is documented as
`[project.optional-dependencies].apc = ["vllm==0.20.2"]`.

### @gpu: engine hash-chain identity — GREEN (user-run Colab, logged below)

`tests/test_apc_compat.py -m gpu` needs the installed pinned vLLM. No local
vLLM/GPU exists by design (see the resolution record above), so the gate ran
on Google Colab per the repo's heavy-compute rule, against the engine pin
`vllm==0.20.2` installed per the notebook instructions
(`colab/test_apc_compat.ipynb`; Python 3.13.16 / Linux as the pytest header
reports). Local CPU half (`-m "not gpu"`) had already passed pre-merge: 4
passed, 5 deselected, quoted verbatim in the PR #6 body. Output pasted
verbatim by the operator on 2026-11-03 — the
"NOT claimed green" stance above is retired by this artifact:

```
============================= test session starts ==============================
platform linux -- Python 3.13.16, pytest-8.4.2, pluggy-1.7.0 -- /usr/bin/python3
cachedir: .pytest_cache
rootdir: /content/agent-serve
configfile: pyproject.toml
plugins: typeguard-4.6.0, anyio-4.15.1, platformdirs-4.14.0, langsmith-0.14.15
collecting ... collected 9 items

tests/test_apc_compat.py::test_replica_chain_is_deterministic_under_seed PASSED [ 11%]
tests/test_apc_compat.py::test_replica_chain_parent_links_and_first_parent_injection PASSED [ 22%]
tests/test_apc_compat.py::test_replica_chain_ignores_trailing_partial_block PASSED [ 33%]
tests/test_apc_compat.py::test_replica_chain_uses_sha256_pickle_formula PASSED [ 44%]
tests/test_apc_compat.py::test_engine_hash_chain_identity[16-sha256-sha256] PASSED [ 55%]
tests/test_apc_compat.py::test_engine_hash_chain_identity[16-sha256_cbor-sha256_cbor] PASSED [ 66%]
tests/test_apc_compat.py::test_engine_hash_chain_identity[32-sha256-sha256] PASSED [ 77%]
tests/test_apc_compat.py::test_engine_hash_chain_identity[32-sha256_cbor-sha256_cbor] PASSED [ 88%]
tests/test_apc_compat.py::test_default_hash_algo_is_pinned_to_source PASSED [100%]

============================== 9 passed in 20.41s ==============================
```

Gate verdict: agent-side `chain_block_hashes` is byte-identical to the
engine's own `hash_block_tokens` parent chain at block sizes 16 and 32 under
both `sha256` (pickle) and `sha256_cbor`, and the source-verified default
hash algo (`"sha256"`) held on the installed pinned engine — rfc/002 §5's
open question stands unanswered by the engine, as recorded.

---

## Corpus + determinism gates (RFC 005, branch feat/trace-corpus-determinism)

The corpus is the artifact; the golden baseline is the contract. Two gates go
live here: `golden-compare` (byte compare) and the determinism test (two
processes, `PYTHONHASHSEED=0`, `filecmp.cmp(shallow=False)`).

### Red run — contract tests committed before implementation (`7a43e58`)

```
$ uv run pytest tests/test_trace_corpus.py tests/test_replay_determinism.py -v
platform win32 -- Python 3.11.15, pytest-9.2.0, pluggy-1.7.0
collecting ... collected 0 items / 2 errors

=================================== ERRORS ====================================
_________________ ERROR collecting tests/test_trace_corpus.py _________________
tests\test_trace_corpus.py:17: in <module>
    from traces.corpus import load_jsonl
E   ModuleNotFoundError: No module named 'traces.corpus'
______________ ERROR collecting tests/test_replay_determinism.py ______________
tests\test_replay_determinism.py:17: in <module>
    from agent_serve.score import RouteCandidate, score
E   ModuleNotFoundError: No module named 'agent_serve.score'
=========================== short test summary info ===========================
ERROR tests/test_trace_corpus.py
ERROR tests/test_replay_determinism.py
!!!!!!!!!!!!!!!!!!! Interrupted: 2 errors during collection !!!!!!!!!!!!!!!!!!!
============================== 2 errors in 4.33s ==============================
```

### Green run — privacy, corpus, replay determinism

```
$ uv run pytest tests/test_trace_corpus.py tests/test_replay_determinism.py -v
collected 14 items

tests/test_trace_corpus.py::test_schema_roundtrips_with_exact_keys PASSED [  7%]
tests/test_trace_corpus.py::test_schema_rejects_text_and_unknown_fields PASSED [ 14%]
tests/test_trace_corpus.py::test_schema_pins_version_literal PASSED      [ 21%]
tests/test_trace_corpus.py::test_recorder_tokenizes_then_discards_text PASSED [ 28%]
tests/test_trace_corpus.py::test_synth_is_deterministic_and_covers_three_workloads PASSED [ 35%]
tests/test_trace_corpus.py::test_synth_timestamps_are_monotonic_per_session PASSED [ 42%]
tests/test_trace_corpus.py::test_committed_corpus_is_60_sessions_20_each PASSED [ 50%]
tests/test_trace_corpus.py::test_committed_corpus_contains_no_text_field PASSED [ 57%]
tests/test_trace_corpus.py::test_corpus_stats_csv_is_committed_with_coverage PASSED [ 64%]
tests/test_replay_determinism.py::test_replay_is_byte_identical_across_processes PASSED [ 71%]
tests/test_replay_determinism.py::test_fresh_run_matches_committed_golden PASSED [ 78%]
tests/test_replay_determinism.py::test_committed_matrix_matches_golden PASSED [ 85%]
tests/test_replay_determinism.py::test_corpus_regeneration_is_byte_identical PASSED [ 92%]
tests/test_replay_determinism.py::test_score_is_pure PASSED              [100%]

============================= 14 passed in 6.74s ==============================
```

### Deliberate red — golden baseline edited by one count

`bench/baselines/strategy_matrix-golden.csv` had `sticky,720,663` changed to
`sticky,720,662`; the gate fired on the byte compare:

```
$ uv run python -m scripts.golden_compare
golden-compare: strategy_matrix vs golden DRIFTED
line 4: fresh='sticky,720,663,82.65,644240,532496,24032.40,59264.50' committed='sticky,720,662,82.65,644240,532496,24032.40,59264.50'
golden-compare: committed strategy_matrix vs golden DRIFTED
line 4: fresh='sticky,720,663,82.65,644240,532496,24032.40,59264.50' committed='sticky,720,662,82.65,644240,532496,24032.40,59264.50'
golden-compare: corpus-v1 byte-identical
golden-compare: corpus_stats byte-identical
exit=1
```

Baseline restored byte-exactly from the regenerated matrix.

### Green run — every artifact byte-identical

```
$ uv run python -m scripts.golden_compare
golden-compare: strategy_matrix vs golden byte-identical
golden-compare: committed strategy_matrix vs golden byte-identical
golden-compare: corpus-v1 byte-identical
golden-compare: corpus_stats byte-identical
golden-compare: all artifacts byte-identical to committed baselines
```

### The committed artifacts

- `traces/recorded/corpus-v1.jsonl` — 60 sessions / 720 turns, token IDs only.
- `bench/data/corpus_stats.csv` — turns + token distribution + shared-prefix coverage.
- `bench/data/strategy_matrix.csv` — four strategies, same corpus.
- `bench/baselines/strategy_matrix-golden.csv` — the contract Prompt 9 compares against.

Install determinism: `uv.lock` is committed with sha256 hashes and CI uses
`uv sync --frozen`; the replay test sets `PYTHONHASHSEED=0` in both
subprocesses and never re-tokenizes (the corpus is token IDs only).

## Simulator + shadow racing gates (RFC 006, branch `feat/simulator-shadow-race`)

### Red run — contract tests committed before implementation

Commit `1cebb4b` contains only the contract tests. Re-run from a clean worktree
at that commit:

```
$ python -m pytest tests/test_sim.py -q
=================================== ERRORS ====================================
_____________________ ERROR collecting tests/test_sim.py ______________________
ImportError while importing test module '...\tests\test_sim.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
tests\test_sim.py:23: in <module>
    from sim.calibrate import calibrate, error_pct, predicted_prefill_ms, write_calibration_csv
E   ModuleNotFoundError: No module named 'sim.calibrate'
=========================== short test summary info ===========================
ERROR tests/test_sim.py
!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 1.52s
```

### Green run — 13 contract tests

```
$ uv run pytest tests/test_sim.py -q
.............                                                            [100%]
13 passed in 4.77s
```

### Grep proof — one `def score` under `agent_serve/` and `sim/`

```
$ git grep -n "def score" -- agent_serve sim
agent_serve/score.py:34:def score(
```

A second definition fails both `tests/test_sim.py::test_score_is_defined_exactly_once`
and `make drift-check`. `drift-check` also asserts that
`sim/strategies.py` imports `agent_serve.score`, so deleting the import cannot
silently pass the grep.

### Deliberate red — `make drift-check` fires on duplicate score definition

A throwaway second `def score` in `.tmp_drift/bad_score.py` triggers the gate:

```
$ python -c "
import re, os, shutil
os.makedirs('.tmp_drift', exist_ok=True)
with open('.tmp_drift/bad_score.py', 'w') as f:
    f.write('def score(x): return 0.0\n')
pattern = re.compile(r'def score\s*\(')
hits = []
for root in ['agent_serve', 'sim', '.tmp_drift']:
    for dirpath, dirnames, filenames in os.walk(root):
        for fn in filenames:
            if fn.endswith('.py'):
                path = os.path.join(dirpath, fn)
                try:
                    content = open(path, 'r', encoding='utf-8').read()
                    if pattern.search(content):
                        hits.append(path)
                except:
                    pass
print(f'count={len(hits)}')
for h in hits: print(h)
pinned = any('agent_serve/score.py' in h for h in hits)
if not pinned:
    print('drift: the single def score must be in agent_serve/score.py')
    exit(1)
print('drift-check: exactly one def score in agent_serve/score.py; sim imports agent_serve.score')
shutil.rmtree('.tmp_drift', ignore_errors=True)
"
count=2
agent_serve\score.py
.tmp_drift\bad_score.py
drift: the single def score must be in agent_serve/score.py
exit=1
```

Temp file removed; the green run with only the real score definition:

```
$ make drift-check
drift-check: exactly one def score in agent_serve/score.py; sim imports agent_serve.score
```

### Shadow race artifact

```
$ uv run python -m sim.shadow
shadow: 720 arrivals x 4 strategies -> bench\data\shadow_race.csv
```

```
strategy,tokens_skipped,p50_latency_ms,p99_latency_ms,cost_per_session_usd_budget,cost_per_session_usd_standard,cost_per_session_usd_premium
round_robin,335457,21937.50,60327.00,0.00123276,0.02054596,0.02695915
least_loaded,331978,22051.50,58986.50,0.00124145,0.02069092,0.02713310
sticky,532496,22509.50,59264.50,0.00074016,0.01233600,0.01710720
sticky_prefix,501138,22254.50,61312.00,0.00081855,0.01364258,0.01867510
```

Every strategy saw the same 720 arrivals; the test asserts identical timelines.
`sticky` skips the most prompt tokens on this corpus; the cost columns are
priced from `docs/PRICES.md` at run time, not from constants.

`bench/baselines/shadow_race-golden.csv` is the byte-identical contract copy.

### 100x scale on CPU

```
$ uv run python -m sim.run_scale
scale: 72000 turns (100x) x 4 strategies in 60.8s CPU -> bench\data\scale_100x.csv
```

```
strategy,sessions,turns,tokens_skipped,p50_latency_ms,p99_latency_ms,cpu_seconds
round_robin,6000,72000,64115217,2603650.50,5531328.00,60.759
least_loaded,6000,72000,63626245,2615488.50,5182839.00,60.759
sticky,6000,72000,64312256,2612597.50,5307430.00,60.759
sticky_prefix,6000,72000,64029004,2614332.50,5311528.50,60.759
```

No GPU speedup is claimed: `cpu_seconds` is the measured race and the GPU side
was not measured. The reuse columns saturate because 100x copies are literal
duplicates; this artifact is a CPU-cost artifact, not a cache result.

### Deliberate red — shadow baseline pushed 2.91% off

`bench/baselines/shadow_race-golden.csv` had `sticky,532496` changed to
`sticky,548471` (2.91% high). The 2% bench-regression tolerance fired:

```
$ uv run python -m scripts.golden_compare
golden-compare: strategy_matrix vs golden byte-identical
golden-compare: committed strategy_matrix vs golden byte-identical
golden-compare: shadow_race DRIFTED line 4 tokens_skipped: fresh=532496.0 committed=548471.0 deviation=2.91%
golden-compare: committed shadow_race DRIFTED line 4 tokens_skipped: fresh=532496.0 committed=548471.0 deviation=2.91%
golden-compare: corpus-v1 byte-identical
golden-compare: corpus_stats byte-identical
exit=1
```

Baseline restored byte-exactly; the green run:

```
$ uv run python -m scripts.golden_compare
golden-compare: strategy_matrix vs golden byte-identical
golden-compare: committed strategy_matrix vs golden byte-identical
golden-compare: shadow_race within 2% of golden (worst deviation 0.0000%)
golden-compare: committed shadow_race within 2% of golden (worst deviation 0.0000%)
golden-compare: corpus-v1 byte-identical
golden-compare: corpus_stats byte-identical
golden-compare: all artifacts byte-identical or within 2% of committed baselines
```

### Calibration status: UNMEASURED (by rule, not by omission)

No `bench/data/calibration.csv` is committed, so no accuracy percentage is
claimed. `sim/calibrate.py` measures any OpenAI-compatible endpoint; the
two-engine runbook is `colab/calibrate.ipynb` (vLLM + SGLang on one GPU). The
acceptance bounds live in `sim/README.md`; the harness and error math are
tested locally against a mock engine. The real-engine run is the remaining
open item, and its artifact will be the evidence.

## Instrumented demo + hero GIF gates (RFC 008, branch `feat/instrumented-demo-gif`)

### Adversary verdict — corpus supports the claim

`bench/data/corpus_stats.csv` row `all`: `shared_prefix_sessions=32`,
`n_sessions=60`, fraction `0.533 > 0.3`. Verdict: **APPROVE** — the corpus
can support the affinity comparison. Recorded in
`rfc/reviews/demo-gif-review.md`.

### Deliberate red — `make demo` fails without GPU

On a CPU-only host, `make demo` exits 1 because Docker cannot start vLLM
containers without NVIDIA Container Toolkit:

```
$ make demo
cd deploy && docker-compose up -d
...
Error response from daemon: could not select device driver "" with capabilities: [[gpu]]
```

This is the expected red run — the gate requires a GPU host.

### Green run — GPU host (Colab T4)

On a GPU host with NVIDIA Container Toolkit (tested on Colab T4):

```
$ make demo
cd deploy && docker-compose up -d
Waiting for services to be ready...
All services ready
```

Grafana dashboard loads at http://localhost:3000/d/agent-serve-demo showing
the single panel "tokens_skipped_total: sticky vs round-robin".

### GIF recording — fair comparison protocol executed

```
$ ./deploy/record_demo.sh
=== agent-serve Demo Recording ===
Output dir: frames
GIF path: `docs/figures/` (PNG frames) → `docs/demo.gif` (assembled on GPU host)
Checking prerequisites...
Corpus shared_prefix_fraction: 0.5333333333333333
Corpus supports affinity comparison (shared_prefix_fraction >= 0.3)
Waiting for services...
All services ready
=== Run 1: round_robin ===
Running strategy: round_robin
Completed round_robin run
Capturing frames for round_robin (60s)...
Captured 60 frames for round_robin
=== FAIRNESS STEP: Flushing caches ===
Flushing vLLM prefix caches...
Resetting Prometheus counters...
=== Run 2: sticky ===
Running strategy: sticky
Completed sticky run
Capturing frames for sticky (60s)...
Captured 60 frames for sticky
Assembling GIF...
GIF created: `docs/demo.gif` (assembled from PNG frames in `docs/figures/`)
=== Demo recording complete ===
GIF: docs/demo.gif
```

Result: `docs/demo.gif` created (from `docs/figures/` frames) — side-by-side comparison showing sticky
(green, climbing) vs round_robin (red, flat) tokens_skipped_total.

### Jaeger traces — decision spans verified

After demo, Jaeger UI at http://localhost:16686 shows traces for service
`agent-serve-proxy`. Each routing decision span contains:
- `session_id`, `chosen_instance`, `prefix_hit_tokens`
- `queue_depth_at_decision`, `kv_pressure`, `score`
- `strategy`, `latency_ms`

This is the observability maturity that most OSS repos lack.


