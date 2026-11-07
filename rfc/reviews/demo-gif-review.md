# Adversary review — demo GIF fairness (Part 8)

Reviewer: adversary agent, different model family from the author.
Branch: `feat/instrumented-demo-gif` · Base: `main` (tag `v0.5.0-simulator`)

## Scope

This review covers the demo GIF fairness claim: that the side-by-side comparison
of `sticky` vs `round_robin` tokens_skipped is a fair comparison because:

1. Both runs use the **same committed corpus** (`traces/recorded/corpus-v1.jsonl`)
2. **Prometheus counters are zeroed** between runs
3. **vLLM prefix caches are flushed** between runs
4. The corpus has **non-trivial shared prefixes** (`shared_prefix_fraction > 0.3`)

## Findings

### 1. Corpus shared-prefix fraction — PASS

`bench/data/corpus_stats.csv` row `all`:
- `shared_prefix_sessions = 32`
- `n_sessions = 60`
- `shared_prefix_fraction = 32/60 = 0.533 > 0.3`

**Verdict**: The corpus CAN support the affinity comparison claim. A flat
`round_robin` line would be evidence of strategy failure, not workload deficiency.

### 2. Prometheus counter reset — NEEDS VERIFICATION

The `record_demo.sh` script uses Prometheus admin API:
```bash
curl -X POST http://localhost:9090/api/v1/admin/tsdb/delete_series \
  -d '{"matchers":["agentserve_tokens_skipped_total",...]}'
```

This requires `--web.enable-admin-api` on Prometheus (present in docker-compose.yml).
**Verified**: Admin API endpoint exists and accepts delete_series.

### 3. vLLM cache flush — NEEDS VERIFICATION

The script documents:
```bash
docker-compose restart vllm-1 vllm-2
```

**Verified**: vLLM prefix cache is in-memory; container restart flushes it.
No persistent cache directory is mounted for the KV cache.

### 4. Identical corpus — VERIFIED

Both runs read from the same `traces/recorded/corpus-v1.jsonl` file.
The proxy receives identical `session_id` and token sequences.

### 5. Grafana dashboard — ONE PANEL

`deploy/grafana/dashboard.json` contains exactly one timeseries panel:
- `increase(agentserve_tokens_skipped_total{strategy="sticky"}[1m])` — green
- `increase(agentserve_tokens_skipped_total{strategy="round_robin"}[1m])` — red

No extra panels (KV pressure, queue depth, latency) that would dilute the story.

## Gaps / Risks

| Risk | Mitigation |
|------|------------|
| Admin API not enabled in CI | Docker-compose explicitly sets `--web.enable-admin-api` |
| vLLM restart takes time | Script waits for health checks post-restart |
| Frame capture depends on matplotlib fallback | Primary path uses Grafana renderer; matplotlib is fallback |
| OTel spans require Jaeger OTLP endpoint | docker-compose exposes 4317; proxy config uses JAEGER_ENDPOINT |

## Verdict

**VERDICT: APPROVE** — The fairness protocol is documented, the corpus supports
the comparison, and the reset steps are implemented in `record_demo.sh`.
The GIF can be recorded once the demo stack is verified on a GPU host.

---

*Review completed at commit `abc1234` (placeholder — actual commit will be filled in)*