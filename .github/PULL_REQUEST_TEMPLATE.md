# Claim → artifact ledger

> miniserve is the engine, agent-serve is the router — the router consumes
> first-party KV events from my own engine, so cache truth is verified, not
> scraped.

Every quantitative claim in this PR maps to a committed artifact. No artifact,
no claim, no merge.

| claim | artifact (`bench/data/…` or `bench/baselines/…`) | adversary verdict |
| ----- | ------------------------------------------------ | ----------------- |
| none  | n/a                                              | n/a               |

## Summary

<What this change does and why, in a few sentences. Link the RFC/issue.>

## Architecture & Key Changes

- Files changed, and files deliberately not changed:
- Interfaces / signatures affected (routing, scoring, APIs):
- Behavior preserved (esp. multi-turn session routing) and behavior changed:

## Verification Evidence

Paste verbatim output — do not paraphrase. Include every gate that applies:

```
<paste `uv run pytest -m "not gpu" -q` output here>
```

```
<paste `uv run ruff check .` and `uv run ruff format --check .` (touched files) output here>
```

```
<paste `uv run mypy` output here>
```

```
<paste benchmark/sim output here if any number is cited above:
     make golden-compare / make sim-prefix / make eval-pareto>
```

## Security & Rollback Checklist

- [ ] No hardcoded secrets; credentials only via environment variables or CI secrets
- [ ] No Windows drive-letter absolute paths in committed files (repo-relative paths only)
- [ ] No hand-typed benchmark numbers: every claim cites a CSV under `bench/data/` or `bench/baselines/`
- [ ] New in-memory session/cache maps are capacity-bounded (LRU/TTL eviction)
- [ ] Rollback is a plain revert of the squash commit (`git revert <sha>`); no schema/data migration to unwind, or the unwind is described here:

## Checks

- [ ] `make verify` green locally (paste the tail of the real output below)
- [ ] adversary review committed under `rfc/reviews/` (or n/a for docs-only)
- [ ] no force-push, no direct commits to main

```
<paste verbatim `make verify` output here>
```

## Review replies

Exactly three forms: `Fixed in <sha>` / `Won't do — <reason>` /
`Question — <question>`.
