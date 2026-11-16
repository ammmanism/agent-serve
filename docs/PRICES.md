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

## Model set prices (v1.1 multi-model routing)

The multi-model router adds a second price axis: three concrete models. The
harness (`bench/run_model_matrix.py`) parses THIS section only (between this
heading and the next `## `), so the `sim` loader above is unaffected — keep
the `model_id` cells distinct from the `model_class` keys `budget`,
`standard`, `premium` to avoid collisions. Dollar values again live ONLY
here: the router takes parsed prices as inputs, never constants.

| provider | model_id | tier | $/1K_input_tokens | $/1K_output_tokens | source_url | as_of_date |
| -------- | -------- | ---- | ----------------- | ------------------ | ---------- | ---------- |
| self-hosted | Qwen/Qwen2.5-0.5B-Instruct | cheap | 0.000100 | 0.000500 | https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct | 2026-11-16 |
| self-hosted | meta-llama/Llama-3.1-8B-Instruct | mid | 0.001000 | 0.003000 | https://huggingface.co/meta-llama/Llama-3.1-8B-Instruct | 2026-11-16 |
| openai | gpt-4o-class (OpenAI-compat) | strong | 0.002500 | 0.010000 | https://openai.com/api/pricing/ | 2026-11-16 |

The strong tier's prices and the cheap/mid output prices are the task
specification's list for the routing study; the cheap/mid input prices are
serving-cost estimates at the same list date. They are **inputs to the
artifact**, the same status as the table above — not a claim about what any
vendor charges today. The harness fails closed on a missing tier or column.
