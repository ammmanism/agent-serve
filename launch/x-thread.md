# X/Twitter Thread

## Post 1: Thesis + GIF

Multi-turn agents re-prefill the same context every turn. 12 turns × 2K tokens = 22K redundant prefill. At $0.0025/1K, that's $0.055/session wasted.

agent-serve routes sessions to the same backend, reusing KV cache across turns.

🧵 1/5

[docs/figures/money_table.png](docs/figures/money_table.png) — sticky (green) climbs, round-robin (red) flat.

## Post 2: The Money Table

Sticky saves 59% more prompt tokens than round-robin.

| Strategy | Tokens Skipped | Cost/1K Sessions (std) |
|----------|----------------|------------------------|
| sticky | **532,496** | **$12.15** |
| round_robin | 335,457 | $20.25 |

40% savings per 1K sessions. 95% CI via bootstrap (1000 resamples, seed=42).

[Money table](docs/figures/money_table.png) — data: `bench/data/cache_economics.csv`

## Post 3: The Queue Externality

Why "least loaded" fails: routing a request to a busy backend adds queue externality — your request pays for everyone ahead of you.

`nano/nano_queue_externality.py` isolates the idea:
- Short request: shallow slow engine wins (0.076 vs 0.092)
- Long request: deep fast engine wins (0.393 vs 0.130)

[nano/nano_queue_externality.py](nano/nano_queue_externality.py) — 56 lines.

## Post 3 (cont): The Corpus

60 sessions / 720 turns across 3 workload families:
- Linear growth
- Context-bloat (superlinear)
- Tool-call branching

Every record: `{session_id, turn, token_ids, timestamp, workload_type}` — **no text, by construction**. Token IDs without vocab are not reversible.

[Corpus](traces/recorded/corpus-v1.jsonl) — 60 sessions, 720 turns.

## Post 5: The ⚠️ Disclosure

The ⚠️ rows are what I'd attack first:

| Strategy | ⚠️ | Why |
|----------|----|-----|
| sticky | Hot-spotting at >40% traffic | Not measured (max 8% in corpus) |
| sticky | Migration cost if backend dies | $6.65/session, not measured |
| sticky_prefix | Lost to sticky on corpus-v1 | Migration cost > prefix credit |

Full disclosure: [CACHE_ECONOMICS.md](docs/CACHE_ECONOMICS.md) ⚠️ rows.

DOI: [10.5281/zenodo.XXXXXXX](https://doi.org/10.5281/zenodo.XXXXXXX)

Attack this first: the ⚠️ rows.