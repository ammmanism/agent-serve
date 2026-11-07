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

# sim output vs committed golden CSVs. Compares the committed artifacts
# (byte-identical for deterministic files, within 2% for the numeric shadow
# race) against their golden baselines. The comparator regenerates into a
# temp dir internally; it does not overwrite bench/data/.
golden-compare:
	uv run python -m scripts.golden_compare

# sim must import agent_serve.score — duplicated scoring logic is a CI failure.
# The single def score MUST live in agent_serve/score.py (pinned by this gate).
drift-check:
	uv run python -c "
import re, os, sys
pattern = re.compile(r'def score\s*\(')
hits = []
for root in ['agent_serve', 'sim']:
    for dirpath, dirnames, filenames in os.walk(root):
        for fn in filenames:
            if fn.endswith('.py'):
                path = os.path.join(dirpath, fn)
                try:
                    content = open(path, 'r', encoding='utf-8').read()
                    if pattern.search(content):
                        hits.append(path)
                except Exception as e:
                    print(f'error reading {path}: {e}', file=sys.stderr)
                    sys.exit(1)
if len(hits) != 1:
    print(f'drift: expected exactly one score definition under agent_serve/ and sim/, found {len(hits)}', file=sys.stderr)
    for h in hits: print(h, file=sys.stderr)
    sys.exit(1)
if not any(os.path.normpath(h) == os.path.normpath('agent_serve/score.py') for h in hits):
    print('drift: the single def score must be in agent_serve/score.py', file=sys.stderr)
    sys.exit(1)
# Check import
with open('sim/strategies.py', 'r', encoding='utf-8') as f:
    if 'from agent_serve.score import' not in f.read():
        print('drift: sim/strategies.py must import agent_serve.score', file=sys.stderr)
        sys.exit(1)
print('drift-check: exactly one def score in agent_serve/score.py; sim imports agent_serve.score')
"

bench:
	uv run python bench/run_suite.py --concurrency 1 --isl 128 --osl 32

demo:
	@echo "demo: activates when nano/ and deploy/ are populated"

gif:
	@echo "gif: activates when the docs media pipeline is added"

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache
	find . -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
