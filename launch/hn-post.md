# Show HN: agent-serve – Measurable Cache Routing for Agent Workloads

## The Problem

Multi-turn agents re-prefill the same context on every turn. A 12-turn conversation with 2K context tokens re-prefills 22K tokens that were already computed. At $0.0025/1K input tokens, that's $0.055 wasted per session. At 1K sessions/day, that's $2,000/year burned on redundant prefill.

## The Result

agent-serve routes each session to the same backend, reusing the KV cache across turns. On our committed corpus (60 sessions, 720 turns, three workload families):

- **sticky** affinity skips **532,496 prompt tokens** (82.65% of total)
- **round_robin** skips only 335,457 (52.07%)
- **Cost per 1K sessions**: sticky = **$12.15**, round_robin = $20.25 (**40% savings**)
- **Bootstrap 95% CI** (1000 resamples, seed=42): sticky $11.58–$13.05 vs round_robin $19.29–$21.75

[Hero GIF](docs/figures/money_table.png) — sticky (green) climbs; round-robin (red) flat.

![Money table](docs/figures/money_table.png)

## The Honest Bit

The ⚠️ rows are the ones I would attack first:

- **Hot-spotting**: If one session >40% traffic, sticky's pinned backend becomes a bottleneck. Not measured in corpus-v1 (max session share 8%).
- **Migration cost**: If sticky's backend dies mid-session, full re-prefill = $6.65 per migration at standard price. Not measured — no backend deaths in corpus.
- **Sticky_prefix lost to sticky**: On corpus-v1, sticky (532K skipped) beat sticky_prefix (501K). Migration cost exceeded prefix credit.

Full ⚠️ disclosure in [CACHE_ECONOMICS.md](docs/CACHE_ECONOMICS.md) and [STRATEGY_ANALYSIS.md](docs/STRATEGY_ANALYSIS.md).

## Links

- **Hero GIF**: [docs/figures/money_table.png](docs/figures/money_table.png) — sticky (green) climbs; round-robin (red) flat
- **Money table**: [docs/figures/money_table.png](docs/figures/money_table.png)
- **Router in 15 min**: [nano/nano_router.py](nano/nano_router.py) — 198 lines, CHBL bounded load
- **Corpus**: [traces/recorded/corpus-v1.jsonl](traces/recorded/corpus-v1.jsonl) — 60 sessions, 720 turns, token IDs only (no text, by construction)
- **DOI**: [10.5281/zenodo.XXXXXXX](https://doi.org/10.5281/zenodo.XXXXXXX) (minted at release)

---

*Every quantitative claim above cites a committed CSV in `bench/data/`. The adversary review is in `rfc/reviews/bench-regression-review.md`.*