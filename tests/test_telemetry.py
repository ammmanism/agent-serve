"""GenAI tracing + Prometheus metrics: span shape, privacy gate, exposition."""

from __future__ import annotations

from typing import Any

import pytest

from agent_serve.telemetry.metrics import AgentTelemetryMetrics
from agent_serve.telemetry.tracing import GenAiTracer, capture_content_enabled


def _sdk_tracer() -> tuple[Any, Any]:
    pytest.importorskip("opentelemetry.sdk.trace")
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider.get_tracer("test"), exporter


def test_nested_genai_spans_carry_spec_attributes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OTEL_CAPTURE_CONTENT", raising=False)
    tracer, exporter = _sdk_tracer()
    genai = GenAiTracer(tracer)
    with genai.episode_span(
        session_id="s-1",
        policy="agent_serve",
        total_turns=3,
        total_cost_usd=0.42,
        prompt_tokens_saved_pct=61.5,
        prompt_content="SECRET PROMPT",
    ):
        with genai.router_decision_span(
            selected_worker="w1",
            prefix_hash="abc123",
            cache_affinity_hit=True,
            spillover_triggered=False,
            model_tier="small_fast",
        ):
            with genai.mcp_tool_call_span(
                method="tools/call",
                name="math_eval",
                protocol_version="2026-07-28",
                validation_ok=True,
                mrtr_rounds=1,
                arguments_content="SECRET ARGS",
            ):
                pass
    spans = exporter.get_finished_spans()
    by_name = {span.name: span for span in spans}
    assert set(by_name) == {"gen_ai.agent.episode", "gen_ai.router.decision", "mcp.tool.call"}

    episode_attrs = by_name["gen_ai.agent.episode"].attributes or {}
    assert episode_attrs["session_id"] == "s-1"
    assert episode_attrs["policy"] == "agent_serve"
    assert episode_attrs["total_turns"] == 3
    assert episode_attrs["total_cost_usd"] == pytest.approx(0.42)
    assert episode_attrs["prompt_tokens_saved_pct"] == pytest.approx(61.5)
    # privacy-first default: raw content never captured
    assert "gen_ai.prompt.content" not in episode_attrs

    decision_attrs = by_name["gen_ai.router.decision"].attributes or {}
    assert decision_attrs["selected_worker"] == "w1"
    assert decision_attrs["prefix_hash"] == "abc123"
    assert decision_attrs["cache_affinity_hit"] is True
    assert decision_attrs["spillover_triggered"] is False
    assert decision_attrs["model_tier"] == "small_fast"

    mcp_attrs = by_name["mcp.tool.call"].attributes or {}
    assert mcp_attrs["mcp.method"] == "tools/call"
    assert mcp_attrs["mcp.name"] == "math_eval"
    assert mcp_attrs["mcp.protocol_version"] == "2026-07-28"
    assert mcp_attrs["mcp.validation_ok"] is True
    assert mcp_attrs["mcp.mrtr_rounds"] == 1
    assert "mcp.arguments.content" not in mcp_attrs

    # parent/child nesting preserved
    episode = by_name["gen_ai.agent.episode"]
    assert by_name["mcp.tool.call"].parent is not None
    assert by_name["mcp.tool.call"].parent.trace_id == episode.context.trace_id


def test_capture_content_requires_explicit_true(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OTEL_CAPTURE_CONTENT", raising=False)
    assert capture_content_enabled() is False
    monkeypatch.setenv("OTEL_CAPTURE_CONTENT", "false")
    assert capture_content_enabled() is False
    monkeypatch.setenv("OTEL_CAPTURE_CONTENT", "true")
    assert capture_content_enabled() is True

    tracer, exporter = _sdk_tracer()
    with GenAiTracer(tracer).episode_span(
        session_id="s-2",
        policy="agent_serve",
        total_turns=1,
        total_cost_usd=0.0,
        prompt_tokens_saved_pct=0.0,
        prompt_content="allowed because opted in",
    ):
        pass
    attrs = exporter.get_finished_spans()[0].attributes or {}
    assert attrs["gen_ai.prompt.content"] == "allowed because opted in"


def test_mcp_span_records_exception_and_reraises() -> None:
    tracer, exporter = _sdk_tracer()
    with pytest.raises(RuntimeError, match="upstream exploded"):
        with GenAiTracer(tracer).mcp_tool_call_span(
            method="tools/call", name="math_eval", protocol_version="2026-07-28"
        ):
            raise RuntimeError("upstream exploded")
    span = exporter.get_finished_spans()[0]
    assert any(event.name == "exception" for event in span.events)
    assert (span.attributes or {})["mcp.validation_ok"] is False


def test_metrics_exposition_and_clamping() -> None:
    from prometheus_client import CollectorRegistry

    metrics = AgentTelemetryMetrics(CollectorRegistry())
    metrics.record_affinity(True)
    metrics.record_affinity(False)
    metrics.record_spillover()
    metrics.observe_mcp_latency("tools/call", "math_eval", 0.25)
    metrics.record_mcp_error("tools/call", "math_eval", "timeout")
    metrics.record_loop_breaker_trip()
    metrics.record_cost_saved(1.5)
    metrics.record_cost_saved(-99.0)  # clamped: never negative
    text = metrics.render().decode()
    assert 'agentserve_affinity_hits_total{outcome="hit"} 1.0' in text
    assert 'agentserve_affinity_hits_total{outcome="miss"} 1.0' in text
    assert "agentserve_spillover_events_total 1.0" in text
    assert "agentserve_loop_breaker_trips_total 1.0" in text
    assert "agentserve_cost_saved_usd_total 1.5" in text
    assert 'agentserve_mcp_tool_errors_total{error_kind="timeout"' in text
    assert "agentserve_mcp_tool_latency_seconds_count" in text
