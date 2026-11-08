# Implementation Plan: Part 10 — Launch, Economics, Extended Evidence, Citable Release
# Branch: docs/launch-economics-release · Tag: v1.0.0

## Overview
This plan covers all 5 parts (A-E) of the prompt. The work is divided into 3 phases:
- **Phase 1**: New CSVs (Part A) + PNG generation scripts
- **Phase 2**: PNGs (Part B) + Documents (Part C)  
- **Phase 3**: Zenodo/Citation/Release (Part D) + Launch files (Part E)

Each phase will be implemented, verified with `make verify` and `./scripts/release_check.sh`, then committed.

---

## FILES TO CREATE / MODIFY

### Part A — NEW CSVs (bench/data/)

| File | Status | Description |
|------|--------|-------------|
| `bench/data/cache_economics.csv` | NEW | Bootstrap CIs for $/1K sessions per strategy×workload |
| `bench/data/strategy_failure_modes.csv` | NEW | Contrarian table with measured costs |
| `bench/data/queue_crossover_detail.csv` | NEW | Per-shape crossover from queue_sweep.csv |
| `bench/data/sim_calibration.csv` | NEW | Simulator honesty table (prefill/decode/ttft vs vLLM) |
| `bench/data/losses.csv` | NEW | Honesty ledger: 5+ failed experiments |

### Part B — NEW PNGs (docs/figures/)

| File | Status | Source CSV | Script |
|------|--------|------------|--------|
| `docs/figures/money_table.png` | NEW | cache_economics.csv | `scripts/plot_money.py` |
| `docs/figures/tokens_skipped_divergence.png` | NEW | shadow_race.csv | `scripts/plot_divergence.py` |
| `docs/figures/queue_crossover.png` | NEW | queue_crossover_detail.csv | `scripts/plot_crossover.py` |
| `docs/figures/failure_modes.png` | NEW | strategy_failure_modes.csv | `scripts/plot_failures.py` |
| `docs/figures/sim_calibration.png` | NEW | sim_calibration.csv | `scripts/plot_calibration.py` |
| `docs/figures/hit_rate_by_turn.png` | NEW | shadow_race.csv (enhanced) | `scripts/plot_hitrate.py` |

### Part C — DOCUMENTS (rewrite, don't patch)

| File | Status | Source CSVs |
|------|--------|-------------|
| `docs/CACHE_ECONOMICS.md` | REWRITE | cache_economics.csv, losses.csv |
| `docs/STRATEGY_ANALYSIS.md` | REWRITE | shadow_race.csv, scale_100x.csv, queue_crossover_detail.csv, strategy_failure_modes.csv |
| `docs/README.md` | REWRITE | All CSVs, demo.gif, money_table.png |
| `docs/LESSONS.md` | REWRITE | losses.csv, commit SHAs |

### Part D — ZENODO, CITATION, RELEASE

| File | Status |
|------|--------|
| `.zenodo.json` | NEW |
| `CITATION.cff` | NEW |
| `scripts/release_check.sh` | NEW |
| `docs/ZENODO.md` | NEW (post-release) |

### Part E — LAUNCH FILES

| File | Status |
|------|--------|
| `launch/hn-post.md` | NEW |
| `launch/x-thread.md` | NEW |
| `rfc/reviews/launch-review.md` | NEW (adversary-written) |

### INFRASTRUCTURE

| File | Change |
|------|--------|
| `Makefile` | Add `release` target, ensure `verify` includes all new tests |
| `scripts/` | New plot scripts + release_check.sh |
| `docs/figures/` | New directory for PNGs |

---

## IMPLEMENTATION ORDER (within phases)

### Phase 1: CSVs + Plot Scripts
1. `scripts/plot_money.py` → generates `cache_economics.csv` + `money_table.png`
2. `scripts/plot_failures.py` → generates `strategy_failure_modes.csv` + `failure_modes.png`
3. `scripts/plot_crossover.py` → generates `queue_crossover_detail.csv` + `queue_crossover.png`
4. `scripts/plot_calibration.py` → generates `sim_calibration.csv` + `sim_calibration.png`
5. `scripts/plot_hitrate.py` → generates `hit_rate_by_turn.png` (may require shadow_race.csv enhancement)
6. `scripts/plot_divergence.py` → `tokens_skipped_divergence.png`
7. `scripts/plot_calibration.py` → `sim_calibration.csv`

### Phase 2: Documents
1. `docs/CACHE_ECONOMICS.md` (rewrite from scratch)
2. `docs/STRATEGY_ANALYSIS.md` (rewrite)
3. `docs/LESSONS.md` (rewrite)
4. `docs/README.md` (rewrite)

### Phase 3: Release Infrastructure
1. `.zenodo.json`, `CITATION.cff`
2. `scripts/release_check.sh`
4. `launch/hn-post.md`, `launch/x-thread.md`
5. Adversary review `rfc/reviews/launch-review.md`
6. `git tag v1.0.0`, GitHub Release, Zenodo DOI

---

## VERIFICATION COMMANDS (after each phase)

```bash
# After Phase 1
uv run pytest tests/test_golden.py tests/test_sim.py -q
uv run python scripts/check_no_claims.py
uv run ruff check .
uv run mypy

# After Phase 2
uv run pytest tests/test_golden.py -q
uv run python scripts/check_no_claims.py  # critical: every numeric claim must cite CSV

# After Phase 3
./scripts/release_check.sh
make verify
```

---

## KEY CONSTRAINTS (from prompt)

1. **NO edits to**: `agent_serve/`, `sim/`, `traces/`, `replay/`
2. **Every numeric claim in .md MUST cite committed CSV by filename** within 2 lines
3. **If a claim cannot cite a CSV → DELETE THE CLAIM** (no placeholders, no fake numbers)
4. **PNGs**: dpi=200, seaborn-v0_8-whitegrid, colorblind palette, y-axis starts at 0 for bars
5. **Bootstrap**: 1000 resamples, seed=42, scikits.bootstrap or scipy.stats.bootstrap
6. **Sim calibration**: ±5% bound; any bar outside → sim/README.md corrected before merge
7. **release_check.sh** must verify: make verify, drift-check, golden-compare, adversary reviews exist, every numeric claim has CSV citation within 2 lines

---

## RISK AREAS

| Risk | Mitigation |
|------|------------|
| Sim calibration data not available (no vLLM run yet) | Write "not measured" in CSV, scope README claim to measured engines only |
| shadow_race.csv lacks turn-level data for hit_rate_by_turn.png | Add turn-level columns in this PR, regenerate golden with "bench: update golden" PR |
| losses.csv requires honest recollection of 5+ failures | Use actual commits from git history (CHBL removal fix, prefix index stale bug, etc.) |
| adversary review timing | Launch files written → adversary review → edits → then final commit |

---

## DIFF SUMMARY

### New files (~35)
```
bench/data/cache_economics.csv
bench/data/strategy_failure_modes.csv
bench/data/queue_crossover_detail.csv
bench/data/sim_calibration.csv
bench/data/losses.csv
docs/figures/money_table.png
docs/figures/tokens_skipped_divergence.png
docs/figures/queue_crossover.png
docs/figures/failure_modes.png
docs/figures/sim_calibration.png
docs/figures/hit_rate_by_turn.png
docs/CACHE_ECONOMICS.md
docs/STRATEGY_ANALYSIS.md
docs/README.md
docs/LESSONS.md
docs/ZENODO.md
.rfc/reviews/launch-review.md
.launch/hn-post.md
.launch/x-thread.md
.scripts/plot_money.py
.scripts/plot_divergence.py
.scripts/plot_crossover.py
.scripts/plot_failures.py
.scripts/plot_calibration.py
.scripts/plot_hitrate.py
.scripts/release_check.sh
.zenodo.json
CITATION.cff
.rfc/reviews/launch-review.md
.launch/hn-post.md
.launch/x-thread.md
```

### Modified files (~5)
```
Makefile (add release target, verify includes new checks)
scripts/check_no_claims.py (may need adjustment for new docs)
docs/README.md (complete rewrite)
docs/STRATEGY_ANALYSIS.md (rewrite)
docs/LESSONS.md (rewrite)
```

---

## APPROVAL REQUEST

This plan covers all 5 parts (A-E) of the prompt. The work will be done in 3 phases with verification at each phase. 

**Please review and either:**
- "switch to build mode" — I'll start Phase 1 implementation
- "adjust <specific item>" — I'll revise the plan
- "reject" — I'll re-plan