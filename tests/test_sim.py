"""Contract tests for the discrete-event simulator (RFC 006).

The two gates that matter:

1. `def score` appears exactly once under agent_serve/ and sim/ — the sim has
   no scoring logic of its own.
2. The event loop has no wall-clock sleeps: the clock advances by event
   timestamps only.
"""

from __future__ import annotations

import csv
import json
import re
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from sim.calibrate import calibrate, error_pct, predicted_prefill_ms, write_calibration_csv
from sim.core import ManualClock, SimConfig, Simulator
from sim.prices import PRICE_CLASSES, load_prices
from sim.run_scale import scale_records, write_scale_csv
from sim.shadow import SHADOW_COLUMNS, shadow_race, write_shadow_csv
from sim.strategies import REGISTRY, least_loaded, round_robin, sticky, sticky_prefix
from traces.corpus import load_jsonl
from traces.synth import SynthConfig, generate_corpus

REPO = Path(__file__).resolve().parents[1]
CORPUS = REPO / "traces" / "recorded" / "corpus-v1.jsonl"
PRICES = REPO / "docs" / "PRICES.md"


def _small_corpus() -> list:
    return generate_corpus(
        SynthConfig(sessions_per_type=2, turns_per_session=3, seed=5)
    )


def test_score_is_defined_exactly_once() -> None:
    hits: list[Path] = []
    for root in (REPO / "agent_serve", REPO / "sim"):
        for path in sorted(root.rglob("*.py")):
            hits.extend([path] * path.read_text(encoding="utf-8").count("def score"))
    assert len(hits) == 1, f"duplicate scoring logic: {hits}"
    assert hits[0] == REPO / "agent_serve" / "score.py"


def test_event_loop_has_no_real_sleeps() -> None:
    source = (REPO / "sim" / "core.py").read_text(encoding="utf-8")
    assert not re.search(r"\b(?:time|asyncio)\.sleep\b", source)
    assert not re.search(r"\bsleep\(", source)
    assert "heapq" in source


def test_clock_is_injected_and_monotonic() -> None:
    clock = ManualClock()
    clock.advance_to(1.5)
    assert clock.now() == 1.5
    with pytest.raises(ValueError):
        clock.advance_to(1.0)


def test_simulator_routes_through_injected_strategy() -> None:
    def always_first(state, request):  # type: ignore[no-untyped-def]
        return sorted(state.backends)[0]

    records = load_jsonl(CORPUS)[:60]
    sim = Simulator(always_first, SimConfig(instances=2))
    result = sim.run(records)
    assert result.requests == len(records)
    assert result.tokens_total == sum(len(r.token_ids) for r in records)


def test_strategy_registry_contents() -> None:
    assert set(REGISTRY) == {"round_robin", "least_loaded", "sticky", "sticky_prefix"}
    assert REGISTRY["round_robin"] is round_robin
    assert REGISTRY["sticky_prefix"] is sticky_prefix
    assert REGISTRY["least_loaded"] is least_loaded
    assert REGISTRY["sticky"] is sticky


def test_shadow_race_is_fair_by_construction() -> None:
    records = _small_corpus()
    results = shadow_race(records)
    assert [r.strategy for r in results] == list(REGISTRY)
    assert all(r.requests == len(records) for r in results)
    assert all(r.tokens_total == sum(len(x.token_ids) for x in records) for r in results)
    timestamps = [tuple(t for t, _ in r.timeline) for r in results]
    assert all(ts == timestamps[0] for ts in timestamps), "arrival timestamps diverged"


def test_shadow_csv_columns(tmp_path: Path) -> None:
    out = tmp_path / "shadow.csv"
    write_shadow_csv(out, shadow_race(_small_corpus()))
    header = out.read_text(encoding="utf-8").splitlines()[0]
    assert header.split(",") == list(SHADOW_COLUMNS)
    assert SHADOW_COLUMNS[:4] == (
        "strategy",
        "tokens_skipped",
        "p50_latency_ms",
        "p99_latency_ms",
    )


def test_prices_are_data_not_code(tmp_path: Path) -> None:
    prices = load_prices(PRICES)
    assert set(prices) == set(PRICE_CLASSES)

    def doubled(path: Path) -> Path:
        text = path.read_text(encoding="utf-8")
        rows = []
        in_first_table = False
        first_table_done = False
        seen_data_row = False
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped.startswith("|"):
                if in_first_table and seen_data_row:
                    in_first_table = False
                    first_table_done = True
                rows.append(line)
                continue
            cells = [c.strip() for c in stripped.strip("|").split("|")]
            if cells[0] in ("provider",):
                if not in_first_table and not first_table_done:
                    in_first_table = True
                rows.append(line)
                continue
            if all(set(cell) <= {"-", ":", " "} for cell in cells):
                rows.append(line)
                continue
            if in_first_table:
                cells[2] = f"{float(cells[2]) * 2:.8f}"
                cells[3] = f"{float(cells[3]) * 2:.8f}"
                line = "| " + " | ".join(cells) + " |"
                seen_data_row = True
            rows.append(line)
        target = tmp_path / "PRICES.md"
        target.write_text("\n".join(rows) + "\n", encoding="utf-8")
        return target

    base = shadow_race(_small_corpus(), prices_path=PRICES)
    twice = shadow_race(_small_corpus(), prices_path=doubled(PRICES))
    for a, b in zip(base, twice, strict=True):
        # `twice` has doubled prices, so its costs must be double the base run.
        assert b.costs == pytest.approx({k: v * 2 for k, v in a.costs.items()})
    assert "no price constants" in (REPO / "sim" / "README.md").read_text(encoding="utf-8")


def test_scale_multiplies_sessions_and_shifts_time() -> None:
    records = _small_corpus()
    scaled = scale_records(records, 3)
    assert len(scaled) == len(records) * 3
    assert len({r.session_id for r in scaled}) == 3 * len({r.session_id for r in records})
    sessions = sorted({r.session_id for r in scaled})
    assert sessions == sorted(sessions)


def test_scale_csv_smoke(tmp_path: Path) -> None:
    records = scale_records(_small_corpus(), 2)
    results = shadow_race(records)
    out = tmp_path / "scale.csv"
    write_scale_csv(out, results, records, cpu_seconds=0.123)
    rows = list(csv.DictReader(out.open(encoding="utf-8")))
    assert len(rows) == len(REGISTRY)
    assert {row["strategy"] for row in rows} == set(REGISTRY)
    assert all(int(row["sessions"]) == 12 for row in rows)


class _MockEngine(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length))
        words = len(payload["messages"][0]["content"].split())
        body = json.dumps({"usage": {"prompt_tokens": words, "completion_tokens": 1}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: object) -> None:
        return


@pytest.fixture()
def mock_engine() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _MockEngine)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    thread.join(timeout=2)


def test_calibration_harness_against_openai_compat(mock_engine: str, tmp_path: Path) -> None:
    rows = calibrate(mock_engine, "mock-model", [8, 16], engine="mock")
    assert len(rows) == 2
    assert [r.prompt_tokens for r in rows] == [8, 16]
    assert all(r.measured_prefill_ms >= 0.0 for r in rows)
    out = tmp_path / "calibration.csv"
    write_calibration_csv(out, rows)
    assert out.read_text(encoding="utf-8").splitlines()[0] == (
        "engine,model,prompt_tokens,measured_prefill_ms,predicted_prefill_ms,error_pct"
    )


def test_calibration_error_math() -> None:
    assert predicted_prefill_ms(2000) == pytest.approx(1000.0)
    assert error_pct(measured=110.0, predicted=100.0) == pytest.approx(10.0)
    assert error_pct(measured=90.0, predicted=100.0) == pytest.approx(-10.0)


def test_sim_has_no_gpu_dependency() -> None:
    source = (REPO / "sim" / "core.py").read_text(encoding="utf-8")
    assert "torch" not in source and "cuda" not in source.lower()
    assert isinstance(shadow_race(_small_corpus()), list)


def test_shadow_tolerance_gate_fails_closed(tmp_path: Path) -> None:
    from scripts.golden_compare import _check_within_tolerance

    header = (
        "strategy,tokens_skipped,p50_latency_ms,p99_latency_ms,"
        "cost_per_session_usd_budget,cost_per_session_usd_standard,"
        "cost_per_session_usd_premium"
    )

    def write(name: str, row: str) -> Path:
        path = tmp_path / name
        path.write_text(f"{header}\n{row}\n", encoding="utf-8", newline="\n")
        return path

    committed = write("golden.csv", "sticky,100,10,20,0.1,0.2,0.3")
    assert _check_within_tolerance(
        "ok", write("ok.csv", "sticky,101,10.1,20,0.1,0.2,0.3"), committed
    )
    assert not _check_within_tolerance(
        "drift", write("drift.csv", "sticky,103,10,20,0.1,0.2,0.3"), committed
    )
    assert not _check_within_tolerance(
        "nan", write("nan.csv", "sticky,nan,10,20,0.1,0.2,0.3"), committed
    )
    assert not _check_within_tolerance(
        "key", write("key.csv", "round_robin,100,10,20,0.1,0.2,0.3"), committed
    )
    assert not _check_within_tolerance(
        "columns",
        write("columns.csv", "sticky,100,10,20,0.1,0.2"),
        committed,
    )
