"""OpenTelemetry GenAI agent tracing (privacy-first by default).

Nested spans following the GenAI semantic-convention naming used by this
repo: a parent ``gen_ai.agent.episode`` span, child
``gen_ai.router.decision`` spans per turn, and child ``mcp.tool.call``
spans per tool invocation. Raw prompt/tool content is NEVER captured
unless ``OTEL_CAPTURE_CONTENT=true`` is set explicitly (and even then only
when the caller passes content in). Without an installed OpenTelemetry
API — or without a configured SDK provider — spans degrade to no-ops, so
instrumentation can never break the request path.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

try:  # OpenTelemetry is optional at runtime (dev extra ships the SDK).
    from opentelemetry import trace as _otel_trace
except ImportError:  # pragma: no cover - exercised only without the API
    _otel_trace = None

CAPTURE_CONTENT_ENV = "OTEL_CAPTURE_CONTENT"


class _NoopSpan:
    def set_attribute(self, key: str, value: Any) -> None:
        del key, value

    def record_exception(self, exception: BaseException) -> None:
        del exception

    def set_status(self, status: Any) -> None:
        del status


class _NoopTracer:
    @contextmanager
    def start_as_current_span(
        self, name: str, attributes: dict[str, Any] | None = None
    ) -> Iterator[Any]:
        del name, attributes
        yield _NoopSpan()


def capture_content_enabled() -> bool:
    """True only when OTEL_CAPTURE_CONTENT is exactly ``true``."""
    return os.environ.get(CAPTURE_CONTENT_ENV, "").strip().lower() == "true"


class GenAiTracer:
    """Span factory for episodes, router decisions, and MCP tool calls."""

    def __init__(self, tracer: Any = None, *, capture_content: bool | None = None) -> None:
        if tracer is not None:
            self._tracer = tracer
        elif _otel_trace is not None:
            self._tracer = _otel_trace.get_tracer("agent_serve.gen_ai")
        else:  # pragma: no cover - exercised only without the API
            self._tracer = _NoopTracer()
        self.capture_content = (
            capture_content_enabled() if capture_content is None else capture_content
        )

    @contextmanager
    def episode_span(
        self,
        *,
        session_id: str,
        policy: str,
        total_turns: int,
        total_cost_usd: float,
        prompt_tokens_saved_pct: float,
        prompt_content: str | None = None,
    ) -> Iterator[Any]:
        """Parent span for one multi-turn episode."""
        attributes: dict[str, Any] = {
            "session_id": session_id,
            "policy": policy,
            "total_turns": total_turns,
            "total_cost_usd": total_cost_usd,
            "prompt_tokens_saved_pct": prompt_tokens_saved_pct,
        }
        with self._tracer.start_as_current_span(
            "gen_ai.agent.episode", attributes=attributes
        ) as span:
            if self.capture_content and prompt_content is not None:
                span.set_attribute("gen_ai.prompt.content", prompt_content)
            yield span

    @contextmanager
    def router_decision_span(
        self,
        *,
        selected_worker: str,
        prefix_hash: str,
        cache_affinity_hit: bool,
        spillover_triggered: bool,
        model_tier: str,
    ) -> Iterator[Any]:
        """Child span for one routing decision."""
        attributes: dict[str, Any] = {
            "selected_worker": selected_worker,
            "prefix_hash": prefix_hash,
            "cache_affinity_hit": cache_affinity_hit,
            "spillover_triggered": spillover_triggered,
            "model_tier": model_tier,
        }
        with self._tracer.start_as_current_span(
            "gen_ai.router.decision", attributes=attributes
        ) as span:
            yield span

    @contextmanager
    def mcp_tool_call_span(
        self,
        *,
        method: str,
        name: str,
        protocol_version: str,
        validation_ok: bool = True,
        mrtr_rounds: int = 0,
        arguments_content: str | None = None,
    ) -> Iterator[Any]:
        """Child span for one MCP tool call; records exceptions, then re-raises."""
        attributes: dict[str, Any] = {
            "mcp.method": method,
            "mcp.name": name,
            "mcp.protocol_version": protocol_version,
            "mcp.validation_ok": validation_ok,
            "mcp.mrtr_rounds": mrtr_rounds,
        }
        with self._tracer.start_as_current_span("mcp.tool.call", attributes=attributes) as span:
            if self.capture_content and arguments_content is not None:
                span.set_attribute("mcp.arguments.content", arguments_content)
            try:
                yield span
            except BaseException as exc:
                span.record_exception(exc)
                span.set_attribute("mcp.validation_ok", False)
                raise
