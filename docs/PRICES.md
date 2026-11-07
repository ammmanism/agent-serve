# Inference price provenance

Prices are **data, not code**. `sim/shadow.py` reads this table at run time;
changing a row and re-running `python -m sim.shadow` produces a new
`bench/data/shadow_race.csv`. There are no dollar constants in Python.

| provider | model_class | $/1K_input_tokens | $/1K_output_tokens | source_url | as_of_date |
| -------- | ----------- | ----------------- | ------------------ | ---------- | ---------- |
| openai | budget | 0.000150 | 0.000600 | https://openai.com/api/pricing/ | 2026-11-07 |
| openai | standard | 0.002500 | 0.010000 | https://openai.com/api/pricing/ | 2026-11-07 |
| anthropic | premium | 0.003000 | 0.015000 | https://www.anthropic.com/pricing | 2026-11-07 |

## How to read this table

- `model_class` is the key the simulator consumes: `budget`, `standard`,
  `premium`. The provider/model behind a class can change without touching
  code, but changing it requires updating the row and re-running the artifact.
- Values are per 1K tokens, captured from the provider's public list price on
  `as_of_date`. They are **inputs to the artifact**, not a claim that the
  vendor is charging that price today.
- `sim/shadow.py` fails closed: a missing class or column is an error, so a
  half-edited table cannot silently produce a cost number.
