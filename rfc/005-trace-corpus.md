# RFC 005 — Corpus v1, deterministic replay, golden baseline

Status: accepted · Branch: `feat/trace-corpus-determinism` · Tag: `v0.4.0-corpus-v1`

## 1. Problem

Every earlier metric in this repo was produced by code that only the author
could run. A reviewer could read the numbers, not reproduce them. Worse, the
usual fix — commit prompts as text and re-tokenize at replay time — hides two
failure modes:

1. **Privacy:** text is reversible; a corpus of prompts leaks whatever users
   typed into it.
2. **Silent corruption:** tokenizer version drift changes token boundaries, so
   the same text produces different IDs and the replay stops measuring the
   thing it was pinned to.

The corpus is therefore the artifact, and determinism is part of the contract.

## 2. Privacy by construction

A record is:

```
{version, session_id, turn, token_ids, timestamp, workload_type}
```

- **No text field.** `traces/schema.py` sets `extra="forbid"`, so adding one is
  a validation error, not a silent leak.
- Token IDs without the vocabulary are not reversible. The synthetic vocabulary
  is a 32k abstract space, not a shipped tokenizer, so even a matching
  tokenizer version cannot decode the corpus.
- `traces/recorder.py` is the only place original text exists. It tokenizes in
  the `record()` frame and keeps no reference: the text is dropped when the
  frame returns.
- Tests pin all three properties (`test_schema_rejects_text_and_unknown_fields`,
  `test_recorder_tokenizes_then_discards_text`,
  `test_committed_corpus_contains_no_text_field`).

## 3. Determinism contract

| Source of nondeterminism | Control |
| --- | --- |
| dependency resolution | `uv.lock` committed with sha256 hashes; CI uses `uv sync --frozen` |
| Python hash randomization | replay subprocesses run with `PYTHONHASHSEED=0` |
| iteration order | all dict/set traversal that reaches output is sorted; seeds come from `sha256`, never `hash()` |
| clock | virtual time only (integer milliseconds → seconds); no wall clock in replay |
| line endings | `.gitattributes` pins `*.csv`/`*.jsonl` to LF on every platform |
| tokenizer drift | replay reads committed token IDs and never tokenizes |
| scoring drift | `sim/` imports `agent_serve.score`; `make drift-check` fails duplication |
| baseline drift | fresh artifacts are byte-compared with `filecmp.cmp(shallow=False)` |

The gate is `tests/test_replay_determinism.py`: two separate processes, same
seed, then `filecmp.cmp(shallow=False)`. The same test regenerates the corpus
and compares it byte-for-byte with the committed file.

## 4. Corpus v1

`traces/recorded/corpus-v1.jsonl`: 3 workload types × 20 sessions × 12 turns.

| workload | shape |
| --- | --- |
| `linear` | prompt grows linearly with the turn index |
| `superlinear` | context-bloat: new tokens grow quadratically |
| `tool_call` | short assistant turns alternating with long tool results |

Prompts are **cumulative**: turn *t*'s `token_ids` is the whole conversation so
far, so within-session prefix reuse is measurable. `shared_prefix_fraction` of
sessions begin with the same 200-token system prompt (multi-tenant sharing).
Timestamps are seeded integer-millisecond gaps; `burstiness` compresses them.

Committed coverage: `bench/data/corpus_stats.csv`.

## 5. Strategies

`replay/matrix.py` replays the corpus through `sim/`:

- `round_robin` — next instance in sorted order.
- `least_loaded` — `score()` with zero prefix credit; ties break on instance id.
- `sticky` — first request of a session pins it to an instance round-robin.
- `sticky_prefix` — every turn takes the minimum `score()`, with prefix credit.

The stub is deliberately small: FIFO per instance, service time linear in
prompt tokens, prefix reuse measured with `agent_serve.prefix_index`. It is the
seed of the next PR's event loop, not the event loop itself.

## 6. Result

`bench/data/strategy_matrix.csv`, copied to
`bench/baselines/strategy_matrix-golden.csv`:

| strategy | skipped tokens | latency (synthetic) |
| --- | --- | --- |
| `round_robin` | 335457 | comparable |
| `least_loaded` | 331978 | comparable |
| `sticky` | 532496 | comparable |
| `sticky_prefix` | 501138 | comparable |

The interesting result is not that affinity wins; it is that **strict session
pinning beat prefix-scored routing** on this corpus. Prefix scoring migrates a
session when load outweighs the prefix credit, and each migration loses the
session's tail. That is a real tension, not a bug: `prefix_weight` is the knob.

Latency is *not* a hardware claim. It comes from a stub service model with a
fixed tokens/second constant; only the cache-reuse columns are structural.

## 7. Rejected alternatives

- **Commit text + re-tokenize.** Rejected: privacy leak and tokenizer drift.
- **Commit the tokenizer vocabulary.** Rejected: turns IDs back into text and
  re-introduces drift when the tokenizer changes.
- **Commit only the seed.** Rejected: the generator can change; the artifact
  must survive refactors.
- **Float-format the CSV at compare time.** Rejected: formatting rules become
  part of the contract silently; byte equality is simpler and stricter.

## 8. Open questions

- Should `prefix_weight` be swept and committed as a second matrix (the
  crossover between purity of affinity and load balance)?
- Should the corpus include a cold-start session family (no shared prefix,
  single turn) to calibrate the load-only baselines?
- The stub's `least_loaded` tie-break is instance id; a production router would
  randomize among equal-load instances, but that would make the baseline
  nondeterministic unless the RNG is seeded per request.
