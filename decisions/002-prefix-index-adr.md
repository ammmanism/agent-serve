# ADR 0002 — Radix prefix index with LRU budget and epoch invalidation

Date: 2026-11-03 · RFC: `rfc/002-prefix-index.md` · Implements the
"engine-aligned prefix index" task.

## Context

Agent sessions to the same instance share large prefixes (system prompt,
tool schemas, task heads). A flat hash-index duplicates that shared head per
session inside a fixed per-instance token budget; the engine (vLLM 0.20.2
APC) computes parent-chained block hashes so shared structure is keyed once.
The agent router must match the engine's truth model or its routing decisions
are fiction.

## Decision

1. `agent_serve/prefix_index.py` is a per-instance radix tree:
   longest-prefix lookup, values only at insert terminals, mid-span ends
   never reusable (block-atomic reuse discipline).
2. Per-instance LRU eviction on a token budget; eviction is real deletion
   (value stripped, childless nodes pruned) so a re-lookup misses, never
   stale-hits.
3. Epoch invalidation (`bump`) supersedes TTL: synchronous, off-by-one-testable,
   discarded on the bump, stale inserts refused.
4. `chain_block_hashes` replicates the engine's `hash_block_tokens` formula
   exactly (input tuple `(parent, tuple(block), extra_keys)`, truthiness
   `not parent` → `NONE_HASH`, full blocks only) in both engine algos
   (`sha256` pickle and `sha256_cbor`), enabling byte-identity tests against
   the installed engine at block sizes 16 and 32.

## Consequences

- Direct import of the pinned vLLM is a test-only dependency
  (`optional-dependencies.apc`); production code stays engine-free and pure.
- The module defaults to `algo="sha256"` because the pinned source does —
  contradicting the task brief's sha256_cbor claim; the contradiction is an
  RFC 002 open question, pinned by a test that fails if the default changes.
- The @gpu identity gate cannot run on the dev host (no GPU, no vLLM): it
  runs on Colab via `colab/test_apc_compat.ipynb`, output logged in
  `docs/DEMO_LOG.md`.
- Scope guard: one core file per task held (`prefix_index.py` only, <300
  lines); the radix tree is the whole module.
