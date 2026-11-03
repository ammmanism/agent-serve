# agent-serve

Session-aware LLM router for agentic workloads.

**Thesis:** Cache affinity and load balancing are the same queueing problem,
viewed through different clocks. This repo makes that equivalence executable.

Every performance or cost claim traces to a committed artifact in
`bench/data/` or `docs/`.

## Prefix index (RFC 002)

`agent_serve/prefix_index.py` — per-instance radix tree with longest-prefix
lookup, per-instance LRU token budgets, and epoch invalidation. Its block-hash
replication is tested byte-identical against the pinned engine
(`vllm==0.20.2`, extra `apc`) — see `rfc/002-prefix-index.md`, including the
*open contradiction* on vLLM's default hash algo: the pinned source defaults
to pickle-`sha256`, not the sha256_cbor the brief assumed, and
`tests/test_apc_compat.py` pins the source's default over the brief's claim.