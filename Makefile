# Agent control plane gates. uv is the only required build dependency.
# Windows hosts run the same commands directly; CI (ubuntu) and the PR
# protocol run them through make.

.PHONY: setup verify test lint typecheck no-claims nano-parity golden-compare \
        drift-check bench chaos sim-prefix eval-pareto demo up down gif clean

# setup: deterministic dev environment, same frozen install CI uses.
setup:
	uv python install 3.11
	uv sync --frozen --extra dev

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
	uv run python scripts/drift_check.py

bench:
	uv run python bench/run_suite.py --concurrency 1 --isl 128 --osl 32

# chaos: deterministic failure-mode suites (node removal, epoch
# invalidation, bursty queues). tests/chaos/ is still a .gitkeep skeleton,
# so this runs the existing suites that exercise those failure modes until
# chaos tests land there.
chaos:
	uv run pytest tests/chaos tests/test_consistent_hash.py tests/test_prefix_index.py tests/test_queueing.py -q

# sim-prefix: shadow-race the routing strategies over the recorded corpus;
# regenerates bench/data/shadow_race.csv (drift-checked by golden-compare).
sim-prefix:
	uv run python -m sim.shadow

# eval-pareto: multi-model cost-quality matrix behind the Pareto figure;
# writes bench/data/model_routing_matrix.csv (+ decisions/fleet CSVs).
# The Pareto PNG itself derives from that CSV via scripts/plot_model_routing.py.
eval-pareto:
	uv run python bench/run_model_matrix.py

# up/down: compose stack lifecycle without demo's wait-for-ready polling.
up:
	cd deploy && docker-compose up -d

down:
	cd deploy && docker-compose down

# demo: start the docker-compose stack and block until ready.
# Requires GPU host with NVIDIA Container Toolkit.
# Blocks until:
#   - Prometheus has scraped at least once (scrape_interval=5s)
#   - Grafana health check passes
#   - Both vLLM instances are healthy
#   - Proxy is healthy
demo:
	cd deploy && docker-compose up -d
	@echo "Waiting for services to be ready..."
	@for i in $$(seq 1 120); do \
	  if curl -sf http://localhost:9090/-/ready >/dev/null 2>&1 && \
	     curl -sf http://localhost:3000/api/health >/dev/null 2>&1 && \
	     curl -sf http://localhost:8000/v1/models >/dev/null 2>&1 && \
	     curl -sf http://localhost:8001/v1/models >/dev/null 2>&1 && \
	     curl -sf http://localhost:8080/health >/dev/null 2>&1; then \
	    echo "All services ready"; \
	    exit 0; \
	  fi; \
	  sleep 5; \
	done; \
	echo "Timeout waiting for services"; exit 1

# gif: record the demo GIF (requires demo stack running)
gif:
	cd deploy && ./record_demo.sh

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache
	find . -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
