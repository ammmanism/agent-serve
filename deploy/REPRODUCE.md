# Demo Reproduction Guide

This document describes how to reproduce the agent-serve demo GIF showing
the cache reuse comparison between `sticky` (affinity) and `round_robin`
(no affinity) routing strategies.

## Prerequisites

- NVIDIA GPU with 8GB+ VRAM (tested on T4/A10G)
- Docker + Docker Compose with NVIDIA Container Toolkit
- 20GB+ free disk space (for vLLM model cache)
- `ffmpeg`, `curl`, `jq`, `python3` on host (for recording script)

## Quick Start

```bash
# 1. Start the demo stack
cd deploy
docker-compose up -d

# 2. Wait for all services (or run make demo from repo root)
make demo

# 3. Record the demo GIF
./record_demo.sh

# 4. View the result
open ../docs/demo.gif
```

## Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                      docker-compose.yml                      │
├──────────────┬──────────────┬─────────────┬────────┬────────┤
│   vLLM-1     │   vLLM-2     │   Proxy     │Prometheus│Grafana│
│  (port 8000) │  (port 8001) │  (port 8080)│ (9090)  │(3000) │
└──────┬───────┴──────┬───────┴──────┬──────┴────┬────┴────┬──┘
       │              │              │          │        │
       └──────────────┴──────────────┴──────────┴────────┘
                            │
                            ▼
                      ┌───────────┐
                      │  Jaeger   │
                      │  (16686)  │
                      └───────────┘
```

- **vLLM-1** and **vLLM-2**: Two independent vLLM instances running `Qwen/Qwen2.5-0.5B-Instruct` with prefix caching enabled
- **Proxy**: agent_serve router exposing `/v1/chat/completions` and `/metrics`
- **Prometheus**: Scrapes proxy + both vLLM instances every 5s
- **Grafana**: Pre-loaded with dashboard showing `tokens_skipped_total` comparison
- **Jaeger**: Receives OTel spans from proxy for routing decision traces

## Fairness Protocol (Critical)

The demo's validity depends on this protocol being followed exactly:

### Between Runs: Reset Everything

```bash
# 1. Reset Prometheus counters
curl -X POST http://localhost:9090/api/v1/admin/tsdb/delete_series \
  -H "Content-Type: application/json" \
  -d '{"matchers":["agentserve_tokens_skipped_total","agentserve_tokens_generated_total"]}'

# 2. Flush vLLM prefix caches (requires container restart)
docker-compose restart vllm-1 vllm-2
# Wait for health checks to pass
```

**Why this matters**: Without cache flushing, the second run inherits the first run's cached prefixes. The `sticky` strategy would appear to have an unfair advantage because it "sees" prefixes cached by the `round_robin` run.

### Corpus Requirements

The committed corpus (`traces/recorded/corpus-v1.jsonl`) must have:
- `shared_prefix_fraction > 0.3` (32/60 = 0.53 in corpus-v1)

If the corpus has no shared prefixes, `round_robin`'s flat line is not evidence of strategy failure — it's evidence that the workload cannot benefit from caching.

## Recording the GIF

```bash
./record_demo.sh
```

This script:
1. Verifies corpus shared-prefix fraction ≥ 0.3
2. Waits for all services to be healthy
3. Runs corpus with `strategy=round_robin` (captures 60s of frames)
4. **Flushes caches and resets Prometheus** (fairness step)
5. Runs corpus with `strategy=sticky` (captures 60s of frames)
6. Assembles `docs/demo.gif` via ffmpeg:
   ```bash
   ffmpeg -r 10 -i frames/%04d.png -vf "fps=10,scale=800:-1:flags=lanczos" docs/demo.gif
   ```

## Expected Output

- `frames/round_robin/*.png` — Grafana screenshots during round_robin run
- `frames/sticky/*.png` — Grafana screenshots during sticky run
- `docs/demo.gif` — Side-by-side comparison (sticky climbs, round_robin flat)

## Grafana Dashboard

The dashboard (`deploy/grafana/dashboard.json`) contains exactly **one panel**:

> **tokens_skipped_total: sticky vs round-robin**
>
> - Green line: `increase(agentserve_tokens_skipped_total{strategy="sticky"}[1m])`
> - Red line: `increase(agentserve_tokens_skipped_total{strategy="round_robin"}[1m])`

No other panels. The thesis is cache affinity vs. no affinity — extra panels dilute the story.

## Jaeger Traces

After `make demo`, open http://localhost:16686 and search for service `agent-serve-proxy`.

Each routing decision emits a span with:
- `session_id`
- `chosen_instance` (vLLM URL)
- `prefix_hit_tokens`
- `queue_depth_at_decision`
- `kv_pressure`
- `score`
- `strategy`
- `latency_ms`

This is the observability maturity that most OSS repos lack.

## Troubleshooting

### Services won't start
```bash
docker-compose logs -f
# Check GPU availability: nvidia-smi
```

### Prometheus counters not resetting
Ensure Prometheus started with `--web.enable-admin-api` (in docker-compose.yml)

### vLLM OOM
Reduce `--gpu-memory-utilization` in docker-compose.yml (currently 0.45 per instance)

### Grafana dashboard not loading
Check datasource provisioning: `deploy/grafana/datasources.yml`

### No frames captured
The recording script uses matplotlib as fallback. Install: `pip install matplotlib pillow`

## Adversary Review

Before recording, the adversary reviews `bench/data/corpus_stats.csv` and confirms:
- `shared_prefix_sessions / n_sessions > 0.3`
- Verdict recorded in `rfc/reviews/demo-gif-review.md`

If verdict is "corpus cannot support the claim", the GIF is NOT recorded.

## CI / Verification

The `make demo` target:
1. Starts docker-compose stack
2. Blocks until Prometheus has scraped at least once
3. Blocks until Grafana health check passes
4. Exits 0 when screenshots are capturable

Run locally on a GPU host, then paste the exact output into `docs/DEMO_LOG.md`.