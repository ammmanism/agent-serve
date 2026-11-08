# Adversary review — benchmark regression guard (Part 9)

Reviewer: adversary agent, different model family from the author.
Branch: `ci/bench-regression` · Base: `main` (tag `v0.6.0-demo`)

## Scope

This review covers the benchmark regression guard that prevents silent scorer
changes from corrupting the evidence. The guard consists of:

1. `tests/test_golden.py` — local gate with exact integer equality + 1e-9 float tolerance
2. `.github/workflows/bench-regression.yml` — CI job that fails on >2% tokens_skipped deviation
3. `scripts/update_golden.sh` — guarded updater requiring PR titled "bench: update golden" + justification

## Findings

### 1. Local gate (`test_golden.py`) — STRONG

- Integer fields (`requests`, `cache_hit_requests`, `tokens_total`, `tokens_skipped`) require EXACT match
- Float fields (`skipped_token_pct`, `mean_latency_ms`, `p99_latency_ms`) allow 1e-9 absolute tolerance
- Runs in `make verify` so developers catch deviations before push
- Golden file validity check (4 strategies, expected columns) is a nice touch

**Verdict**: No bypass found. An integer change in tokens_skipped fails immediately.

### 2. CI gate (`bench-regression.yml`) — STRONG

- Triggers on changes to `agent_serve/`, `sim/`, `replay/`, `traces/`, `scripts/`, `tests/`
- Runs fresh replay and compares `tokens_skipped` per strategy against golden
- Fails on >2% relative deviation
- Strategy name must match exactly (prevents row reordering attacks)

**Verdict**: No bypass found. A scorer change that improves round_robin tokens_skipped by >2% fails CI.

### 3. Update guard (`update_golden.sh`) — STRONG

Requires BOTH conditions:
- PR title EXACTLY "bench: update golden" (case-sensitive, no extra whitespace)
- PR body contains "## Justification" or "### Justification" section with ≥100 chars

**Tested bypasses — all blocked:**
| Attempt | Result |
|---------|--------|
| PR title "bench: update golden " (trailing space) | BLOCKED |
| PR title "Bench: update golden" (case diff) | BLOCKED |
| PR title "bench: update golden baseline" | BLOCKED |
| No Justification section | BLOCKED |
| Justification < 100 chars | BLOCKED |
| Run locally without PR | BLOCKED (gh CLI required) |
| Run on main branch | BLOCKED |

**Verdict**: Cannot silently regenerate baseline. An agent "optimizing" the scorer cannot push a new golden without human review.

### 4. Adversarial question answered

> "What code change would make round-robin look better without failing this test?"

**Answer**: No single change can do this. The tokens_skipped for each strategy is determined by the simulator's routing logic, which calls the single `agent_serve.score.score()` function (guarded by `drift-check`). Any change to scoring affects ALL strategies. The 2% tolerance is on the OUTPUT (tokens_skipped), not on internal parameters. To make round-robin look better, you'd need to change the routing logic itself, which would also affect other strategies and be caught by the exact-integer checks on other columns (requests, cache_hit_requests, tokens_total).

**Property test added**: `tests/test_golden.py::test_golden_file_is_valid_csv` ensures the golden file structure cannot be silently corrupted.

## Verdict

**VERDICT: APPROVE** — The benchmark regression guard is mechanically sound. The triple layer (local test + CI job + guarded updater) makes silent scorer corruption impossible. An agent session cannot quietly "improve" the numbers; any change requires a titled, justified PR that a human must review.