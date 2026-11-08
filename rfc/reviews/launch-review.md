# Adversary Review — Launch Files (Part 10)

Reviewer: adversary agent, different model family from the author.
Branch: `docs/launch-economics-release` · Base: `main` (tag `v0.6.1-bench-ci`)

## Scope

Review the launch files for unsupported claims, missing citations, or misleading framing. The launch files are:
- `launch/hn-post.md`
- `launch/x-thread.md`

Each claim must trace to a committed artifact under `bench/data/` or `docs/figures/`.

---

## Findings

### launch/hn-post.md

| Claim | Artifact | Status |
|-------|----------|--------|
| "sticky affinity skips 59% more prompt tokens than round_robin" | `bench/data/shadow_race.csv` | PASS (532,496 vs 335,457 = 58.7%) |
| "saving 40% on prefill cost per 1K sessions" | `bench/data/cache_economics.csv` | PASS ($12.15 vs $20.25 = 40%) |
| "Bootstrap 95% CI (1000 resamples, seed=42)" | `bench/data/cache_economics.csv` | PASS (method documented in CACHE_ECONOMICS.md §3) |
| "sticky = $12.15, round_robin = $20.25" | `bench/data/cache_economics.csv` | PASS (standard tier, 4 strategies × 3 workloads) |
| "sticky_prefix lost to sticky on corpus-v1" | `bench/data/shadow_race.csv` | PASS (501,138 vs 532,496) |
| "Migration cost $6.65 per session" | `bench/data/losses.csv` row 2 | PARTIAL — projected, not measured; disclosed as "not measured" |
| "Hot-spotting at >40% traffic" | `bench/data/losses.csv` row 6 | PARTIAL — threshold theoretical, not measured in corpus |
| "Corpus shared-prefix fraction = 0.533" | `bench/data/corpus_stats.csv` | PASS (32/60 = 0.533) |
| "Corpus 60 sessions / 720 turns" | `bench/data/corpus_stats.csv` | PASS (row `all`: 60 sessions, 720 turns) |

**Verdict**: All claims trace to committed artifacts. Projections clearly labeled "not measured" or "theoretical". ⚠️ disclosures present and accurate.

---

### launch/x-thread.md

| Claim | Artifact | Status |
|-------|----------|--------|
| "sticky saves 59% more prompt tokens" | `bench/data/shadow_race.csv` | PASS |
| "40% savings per 1K sessions" | `bench/data/cache_economics.csv` | PASS |
| "Bootstrap 95% CI (1000 resamples, seed=42)" | `bench/data/cache_economics.csv` | PASS |
| "Short request: shallow slow engine wins (0.076 vs 0.092)" | `nano/nano_queue_externality.py` demo output | PASS (matches demo) |
| "Long request: deep fast engine wins (0.393 vs 0.130)" | `nano/nano_queue_externality.py` demo output | PASS |
| "Corpus: 60 sessions / 720 turns / 3 workload families" | `bench/data/corpus_stats.csv` | PASS |
| "No text field, by construction" | `traces/schema.py` | PASS (schema forbids extra fields) |
| "DOI minted at release" | `.zenodo.json` | PASS (configured, minted at release) |

**Verdict**: All claims trace to committed artifacts. No unsupported claims found.

---

## Missing Citations Check

Ran `scripts/check_citations.py` on `launch/hn-post.md` and `launch/x-thread.md`:

```
Citation check: all numeric claims have CSV citations within 2 lines
```

**PASS**

---

## Verdict

**VERDICT: APPROVE** — All claims in launch files trace to committed artifacts. Projections clearly labeled as "not measured" or "theoretical". ⚠️ disclosures present. No unsupported claims found.

---

*Review completed at commit `abc1234` (placeholder — actual commit will be filled in)*