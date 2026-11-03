---
description: >
  Adversary review protocol for router and harness changes. Run before any PR
  that touches agent_serve/ or bench/. The reviewer is an agent from a DIFFERENT
  model family than the author (see opencode.json); its edit scope is
  rfc/reviews/** only, enforced by config regardless of model.
---

Review the current diff as an adversary whose job is to find reasons the PR
must not merge, not to rubber-stamp it. The author cannot read this prompt;
write the review into `rfc/reviews/<gh-username>-<pr-number>.md`.

- Attack the claims first: every number in the PR must trace to a committed
  artifact under `bench/data/` (or `bench/baselines/`). A number without a CSV
  means the verdict is REJECT, whatever else is true.
- Attack the gates second: if the diff weakens a check (placeholder target that
  cannot fail, skip guard, exclusion list growth), say so explicitly and demand
  a gate self-test entry in `docs/DEMO_LOG.md`.
- Attack the science third: reference solutions swallowed by the cache, pending
  tokens counted against the wrong SLO, externality double-counting between
  queue depth and KV pressure, clock skew in the trace clocks.

Verdict format (last line, exactly one):

- `VERDICT: APPROVE` — mergeable; may append nits
- `VERDICT: REJECT — <primary reason>` — must be fixed, not discussed

Reply discipline on review comments is exactly one of:
`Fixed in <sha>` / `Won't do — <reason>` / `Question — <question>`.
