# ADR 005 — Corpus as a token-ID artifact with a byte-compared golden baseline

Status: accepted · Date: 2026-11-07 · Supersedes: none

## Context

The repo's numbers have to be reproducible by a stranger, and the corpus must
not leak the text it was recorded from. The usual corpus practice (commit
prompts, re-tokenize on replay) fails both tests. Separately, `bench-regression`
and `golden-compare` were placeholder gates; a gate that has never failed is
assumed broken.

## Decision

1. Commit the corpus as token IDs only (`traces/recorded/corpus-v1.jsonl`), with
   a version-literal schema that forbids extra fields, so text cannot enter by
   accident.
2. Replay from token IDs only. No tokenizer is imported by the replay path.
3. Make determinism structural: hashed `uv.lock` + `uv sync --frozen`,
   `PYTHONHASHSEED=0` in the determinism test, LF-pinned artifacts, virtual
   clock, sorted iteration, `sha256`-derived seeds.
4. Treat `bench/baselines/strategy_matrix-golden.csv` as a contract: both
   `golden-compare` and `bench-regression` regenerate the artifacts and
   byte-compare them with the baseline.
5. Route through the pure `agent_serve.score`; `sim/` imports it and
   `drift-check` fails duplicated scoring logic.

## Consequences

- A stranger can clone the repo and reproduce the matrix bytes exactly.
- The corpus is citable: it can be referenced without republishing prompts.
- Any intentional change to the corpus or routing model requires a new corpus
  version and a new baseline, which is the point — the diff is the review.
- The stub sim's latency numbers are synthetic and must never be quoted as
  hardware performance. Only token-reuse columns are structural.
- Adding a text field is a test failure, not a policy violation someone has to
  notice in review.
