"""CPU tests for meter module."""

from __future__ import annotations

import pytest

try:
    from agent_serve.meter import CrossCheckResult, TokenMeter
except ImportError:
    TokenMeter = None  # type: ignore
    CrossCheckResult = None  # type: ignore


def test_token_meter_exists() -> None:
    """TokenMeter class exists."""
    if TokenMeter is None:
        pytest.skip("TokenMeter not implemented yet")


def test_token_meter_initialization() -> None:
    """TokenMeter initializes Prometheus counters."""
    if TokenMeter is None:
        pytest.skip("TokenMeter not implemented yet")

    meter = TokenMeter()
    assert meter is not None


def _fresh_meter() -> tuple[TokenMeter, object]:
    from prometheus_client import CollectorRegistry, Counter, Histogram

    registry = CollectorRegistry()
    meter = TokenMeter(
        generated_counter=Counter(
            "test_tokens_generated_total",
            "test generated",
            ["session_id", "strategy"],
            registry=registry,
        ),
        skipped_counter=Counter(
            "test_tokens_skipped_total",
            "test skipped",
            ["session_id", "strategy"],
            registry=registry,
        ),
        per_session_hist=Histogram(
            "test_tokens_per_session", "test per session", ["session_id"], registry=registry
        ),
        per_strategy_hist=Histogram(
            "test_tokens_per_strategy", "test per strategy", ["strategy"], registry=registry
        ),
    )
    return meter, registry


def _counter_line(registry: object, name: str) -> str:
    from prometheus_client import generate_latest

    text = generate_latest(registry).decode()  # type: ignore[arg-type]
    matches = [line for line in text.splitlines() if line.startswith(name)]
    assert matches, f"no exposition lines for {name}"
    return matches[0]


def test_token_meter_records_generated() -> None:
    """meter.record_generated increments generated counter."""
    if TokenMeter is None:
        pytest.skip("TokenMeter not implemented yet")
    meter, registry = _fresh_meter()
    meter.record_generated(7, session_id="s1", strategy="sticky")
    assert 'session_id="s1"' in _counter_line(registry, "test_tokens_generated_total")
    assert _counter_line(registry, "test_tokens_generated_total").endswith(" 7.0")


def test_token_meter_records_skipped() -> None:
    """meter.record_skipped increments skipped counter."""
    if TokenMeter is None:
        pytest.skip("TokenMeter not implemented yet")
    meter, registry = _fresh_meter()
    meter.record_skipped(5, session_id="s1", strategy="sticky")
    assert _counter_line(registry, "test_tokens_skipped_total").endswith(" 5.0")


def test_cross_check_result_dataclass() -> None:
    """CrossCheckResult is a dataclass with expected fields."""
    if CrossCheckResult is None:
        pytest.skip("CrossCheckResult not implemented yet")

    from dataclasses import is_dataclass

    assert is_dataclass(CrossCheckResult)


def test_cross_check_within_tolerance() -> None:
    """Cross-check passes when meter and engine agree within 1%."""
    if TokenMeter is None:
        pytest.skip("TokenMeter not implemented yet")
    result = TokenMeter.verify(meter_skipped=100, engine_hits=100)
    assert result.passed is True
    assert result.divergence_pct == 0.0
    assert TokenMeter.verify(meter_skipped=101, engine_hits=100).passed is True


def test_cross_check_logs_warning_on_divergence(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Cross-check logs warning when divergence > 1%."""
    if TokenMeter is None:
        pytest.skip("TokenMeter not implemented yet")
    with caplog.at_level("WARNING", logger="agent_serve.meter"):
        result = TokenMeter.verify(meter_skipped=200, engine_hits=100)
    assert result.passed is False
    assert result.divergence_pct == 100.0
    assert "Token meter divergence" in caplog.text


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
