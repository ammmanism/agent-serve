# Claim → artifact ledger

Every quantitative claim in this PR maps to a committed artifact. No artifact,
no claim, no merge.

| claim | artifact (`bench/data/…` or `bench/baselines/…`) | adversary verdict |
| ----- | ------------------------------------------------ | ----------------- |
| none  | n/a                                              | n/a               |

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
