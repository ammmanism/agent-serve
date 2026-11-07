# Agent control plane gates. uv is the only required build dependency.
# Windows hosts run the same commands directly; CI (ubuntu) and the PR
# protocol run them through make.

.PHONY: verify test lint typecheck no-claims nano-parity golden-compare \
        drift-check bench demo gif clean

verify: test lint typecheck no-claims nano-parity golden-compare drift-check
	@echo "verify: all gates green"

test:
	uv run pytest -m "not gpu" -q

lint:
	uv run ruff check .

typecheck:
	uv run mypy

no-claims:
	uv run python scripts/check_no_claims.py

# Frozen nano snapshots must run standalone and print their own assertions,
# must stay under the budgets in scripts/nano_budgets.py (single source), and
# must byte-match the core's frozen region (scripts/freeze_nano.py gates drift).
nano-parity:
	uv run python scripts/freeze_nano.py
	@for f in nano/*.py; do \
	  max=$$(uv run python scripts/nano_budgets.py "$$f") || exit 1; \
	  lines=$$(wc -l < "$$f") || exit 1; \
	  if [ "$$lines" -ge "$$max" ]; then \
	    echo "line budget blown: $$f has $$lines lines (max $$max)" >&2; exit 1; \
	  fi; \
	  uv run python "$$f" || exit 1; \
	done
	@echo "nano-parity: byte-freeze, line budgets, and both demo outputs green"

# sim output vs committed golden CSVs. Regenerates the corpus, the corpus
# stats, and the strategy matrix in a temp dir, then byte-compares each with
# the committed artifact. Activates the P6 corpus-v1 contract.
golden-compare:
	uv run python -m replay.matrix
	uv run python -m scripts.golden_compare

# sim must import agent_serve.score — duplicated scoring logic is a CI failure.
drift-check:
	@for f in sim/score.py sim/sim.py; do \
	  if [ -f "$$f" ]; then \
	    grep -q "agent_serve.score" "$$f" || { echo "drift: $$f must import agent_serve.score" >&2; exit 1; }; \
	  fi; \
	done
	@echo "drift-check: sim must import agent_serve.score"

bench:
	uv run python bench/run_suite.py --concurrency 1 --isl 128 --osl 32

demo:
	@echo "demo: activates when nano/ and deploy/ are populated"

gif:
	@echo "gif: activates when the docs media pipeline is added"

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache
	find . -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
