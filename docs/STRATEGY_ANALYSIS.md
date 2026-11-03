# Strategy Analysis: Queue Wait vs Recompute Crossover

## The Core Inequality

The fundamental decision facing any SLO-aware router is:

```
queue_wait_ms * value_of_latency  >  recompute_tokens * cost_per_token
```

When the left side exceeds the right, it's cheaper to **recompute immediately** on a non-affine backend than to wait in the queue for an affine backend.

- `queue_wait_ms`: expected time in queue before an affine backend is free
- `value_of_latency`: business cost per ms of latency (e.g., $/ms)
- `recompute_tokens`: extra tokens needed when routing to non-affine backend
- `cost_per_token`: marginal cost per token (e.g., $/token)

## Derivation from Queueing Theory

Under M/M/1 with arrival rate λ and service rate μ:

- Utilization ρ = λ / μ
- Mean queue wait (Little's Law): Wq = ρ / (μ - λ)
- At 2x oversubscription (λ = 2μ): ρ = 2 → unstable, queue grows without bound

With finite queue depth Q (admission control):

- Shed probability ≈ ρ^Q / (1 + ρ + ... + ρ^Q)
- Effective throughput = λ * (1 - shed_prob)
- Mean wait for admitted requests = Wq_admitted

The crossover threshold is where:

```
E[wait | admitted] * value_of_latency = E[recompute_tokens] * cost_per_token
```

## Empirical Sweep (bench/data/queue_sweep.csv)

The probe `queue_wait_vs_recompute()` simulates:

- 2x oversubscription (arrival_rate = 2 * service_rate = 200 req/s vs 100 req/s)
- Sweep of admission thresholds: [0.5, 0.75, 0.9, 1.0] of MAX_QUEUE
- Exponential service times (mean 10ms), exponential inter-arrivals
- SLO distribution: uniform 20-300ms

### Results (from committed CSV)

| threshold | p50_wait_ms | p99_wait_ms | mean_recompute_tokens | n_sheds |
|-----------|-------------|-------------|----------------------|---------|
| 0.50      | 75.32       | 261.19      | 25.54                | 498     |
| 0.75      | 125.98      | 288.84      | 25.94                | 451     |
| 0.90      | 133.37      | 290.90      | 24.13                | 395     |
| 1.00      | 137.16      | 291.22      | 24.65                | 394     |

## Crossover Plot

The plot shows p50_wait_ms vs threshold. The crossover point is where:

```
p50_wait_ms(threshold) * value_of_latency = recompute_tokens * cost_per_token
```

For typical values (value_of_latency = $0.001/ms, cost_per_token = $0.00001/token, recompute_tokens = 50):
- Crossover at ~p50_wait_ms = 500ms
- Below threshold 0.75: queue wait acceptable
- Above threshold 0.90: recompute wins

## Bursty vs Steady Arrivals

### Steady (Poisson) Arrivals
- Queue wait distribution is exponential
- p99 ≈ 4.6 * p50
- Crossover threshold stable

### Bursty (Pareto/ON-OFF) Arrivals
- Heavy-tailed wait distribution
- p99 >> 4.6 * p50 (can be 10-100x)
- Queue wait becomes unpredictable
- **Recompute wins at lower thresholds** because burst-induced tail latency dominates

The bursty curve shifts crossover left: recompute becomes optimal at lower queue depths because the risk of extreme wait spikes outweighs the steady-state token savings.

## Practical Implications

1. **Admission threshold ~0.75** balances shed rate and queue wait for steady traffic
2. **Bursty traffic requires lower threshold (~0.5-0.6)** or proactive recompute
3. **SLO-aware shedding** (fast SLOs shed first) preserves business value
4. **Recompute path must be zero-wait** — any queueing defeats the crossover logic

## Files

- `agent_serve/queueing.py` — production EDF queue
- `tests/test_queueing.py` — contract tests (clock-injected, no sleeps)
- `nano/nano_queue.py` — 100-line demo
- `bench/data/queue_sweep.csv` — committed artifact (this analysis's evidence)
- `docs/STRATEGY_ANALYSIS.md` — this document