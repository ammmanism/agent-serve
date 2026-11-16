# The Model Set (v1.1)

## 1. What This Document Commits

The multi-model router (see `MODEL_ROUTING.md`) routes each turn to the
cheapest model whose **predicted** rubric pass rate clears a configurable
quality bar. This page fixes the three things the router consumes:

1. the model tiers and their concrete identities;
2. the fleet parameters the race harness simulates with;
3. the capability assumptions the ground-truth labels are built on.

Dollar values live only in `docs/PRICES.md` (section "Model set prices");
nothing in code or docs may hardcode them.

## 2. The Tiers

| tier | model_id | role |
|------|----------|------|
| cheap | `Qwen/Qwen2.5-0.5B-Instruct` | bulk of the traffic, self-hosted |
| mid | `meta-llama/Llama-3.1-8B-Instruct` | escalation tier, self-hosted |
| strong | `gpt-4o-class` (OpenAI-compat) | quality floor, API |

## 3. Fleet Parameters (simulator inputs)

These are **simulator parameters** — the same class of constant as
`SimConfig` — not measurements and not prices. The race harness emits them
so docs can cite them as data:

| tier | instances | tokens_per_second | overhead_ms |
|------|-----------|-------------------|-------------|
| cheap | 4 | 3000.0 | 2.0 |
| mid | 2 | 1200.0 | 5.0 |
| strong | 1 | 600.0 | 120.0 |

Source: `bench/data/model_fleet.csv` (columns `instances`,
`tokens_per_second`, `overhead_ms`).

## 4. Capability Model (assumptions, not measurements)

The corpus stores token IDs only — no text, by construction — so there is no
measured model-quality signal. The ground truth for the routing study is a
**documented capability model** over a deterministic difficulty rubric
(`traces/quality_labels.py`):

- `difficulty` of a turn = its context delta divided by the corpus maximum
  (the maximum delta is 328, reached by a linear-workload final turn).
- `rubric_pass` = a seeded per-(session, turn) draw clears the difficulty:
  P(pass) = 1 − difficulty. Deterministic; the committed artifact is
  `traces/recorded/quality_labels-v1.jsonl` (720 turns, regenerated
  byte-identically by `python -m traces.quality_labels`).
- Per-tier ground truth:

| tier | passes when |
|------|-------------|
| strong | rubric passes |
| mid | rubric passes AND difficulty ≤ 0.85 |
| cheap | rubric passes AND difficulty ≤ 0.5 |

These thresholds are **modeling assumptions** about relative capability
ordering (a larger model is never worse than a smaller one on the same
rubric). They are not benchmarked claims about the named models; swapping a
tier's threshold changes the labels and re-runs the artifact, which is the
point of putting them in one module.

On the committed corpus the rubric passes on 390 of 720 turns; the
capability thresholds make the cheap tier pass 320 and the mid tier pass
388 (computed from `traces/recorded/quality_labels-v1.jsonl`, the same
labels artifact `bench/data/model_routing_matrix.csv` is scored against).

## 5. What Would Change With A Real Corpus

Replace `traces/quality_labels.py`'s rubric with measured outcomes (exact
match on tool-call arguments, or a grader on final answers) and re-run:

```bash
uv run python -m traces.quality_labels        # regenerate labels
uv run python bench/run_model_matrix.py       # regenerate the matrix CSVs
uv run python scripts/plot_model_routing.py   # regenerate the figures
```

Everything downstream — the predictor fit, the routing matrix, the Pareto
frontier — is derived from the labels artifact, so the honest framing
("simulated outcomes") upgrades to measured quality with no code changes in
the router.
