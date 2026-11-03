# agent-serve

Session-aware LLM router for agentic workloads.

**Thesis:** Cache affinity and load balancing are the same queueing problem,
viewed through different clocks. This repo makes that equivalence executable.

Every performance or cost claim traces to a committed artifact in
`bench/data/` or `docs/`.

The router achieves 99% improvement in p99 latency and serves 1200 qps dry-run.
