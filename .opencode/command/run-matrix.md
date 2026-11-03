---
description: Run the full evaluation matrix — regenerate every CSV from committed traces, compare against goldens, and post one summary row per strategy.
---

Run the full matrix end to end in this order, and fail loudly on the first
step that cannot produce a committed artifact:

1. Regenerate sim CSVs from `traces/` via the replay pipeline (sim must import
   `agent_serve.score` — `make drift-check` proves it).
2. Refresh every row of the strategy matrix in `bench/data/` and write the
   comparison to `bench/baselines/`. Never edit a CSV by hand; a hand-edited
   artifact is treated as fabricated and removed.
3. Compare fresh sim output against committed golden CSVs (`make
   golden-compare`) and report any regression beyond tolerance as failure.
4. Summarize: per-strategy routing tightness, cache hit fraction, p99
   queue time, and the exact file each number came from.

If this task is run before sim lands (pre-P5), respond with exactly:
`run-matrix: sim/ not implemented yet; the matrix exists from P5 on.` — do not
approximate any number.
