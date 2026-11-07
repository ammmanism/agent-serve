"""agent_serve proxy — routing + metrics + OTel spans (Part 8).

Routes requests to vLLM instances using configured strategy.
Exposes Prometheus counters for tokens_generated and tokens_skipped.
Emits OTel spans for every routing decision.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass

import aiohttp
from aiohttp import web
from prometheus_client import generate_latest

from agent_serve.meter import TokenMeter, create_meter
from agent_serve.otel import emit_routing_decision

# Configuration from environment
VLLM_ENDPOINTS = os.getenv("VLLM_ENDPOINTS", "http://localhost:8000,http://localhost:8001").split(",")
STRATEGY = os.getenv("STRATEGY", "round_robin")
MODEL_NAME = os.getenv("MODEL_NAME", "Qwen/Qwen2.5-0.5B-Instruct")


@dataclass
class Backend:
    """vLLM backend instance."""

    url: str
    healthy: bool = True
    requests_in_flight: int = 0


class Router:
    """Routes requests to backends using configured strategy."""

    def __init__(self, backends: list[Backend], strategy: str):
        self.backends = backends
        self.strategy = strategy
        self._rr_index = 0
        self._session_pin: dict[str, str] = {}

    def choose(self, session_id: str) -> Backend:
        """Choose backend based on strategy."""
        healthy = [b for b in self.backends if b.healthy]
        if not healthy:
            raise RuntimeError("No healthy backends")

        if self.strategy == "round_robin":
            backend = healthy[self._rr_index % len(healthy)]
            self._rr_index += 1
            return backend

        if self.strategy == "sticky":
            if session_id not in self._session_pin:
                self._session_pin[session_id] = healthy[
                    self._rr_index % len(healthy)
                ].url
                self._rr_index += 1
            pinned_url = self._session_pin[session_id]
            for b in healthy:
                if b.url == pinned_url:
                    return b
            # Fallback if pinned backend became unhealthy
            backend = healthy[0]
            self._session_pin[session_id] = backend.url
            return backend

        raise ValueError(f"Unknown strategy: {self.strategy}")


class ProxyServer:
    """Main proxy server with metrics and tracing."""

    def __init__(self) -> None:
        self.backends = [Backend(url=url.strip()) for url in VLLM_ENDPOINTS]
        self.router = Router(self.backends, STRATEGY)
        self.meter: TokenMeter | None = None
        self._session: aiohttp.ClientSession | None = None

    async def init(self) -> None:
        """Initialize HTTP session and metrics."""
        timeout = aiohttp.ClientTimeout(total=120)
        self._session = aiohttp.ClientSession(timeout=timeout)
        self.meter = create_meter()

    async def close(self) -> None:
        if self._session:
            await self._session.close()

    async def health_check(self, backend: Backend) -> bool:
        """Check if backend is healthy."""
        if self._session is None:
            return False
        try:
            async with self._session.get(f"{backend.url}/v1/models") as resp:
                return resp.status == 200
        except Exception:
            return False

    async def update_health(self) -> None:
        """Update backend health status."""
        for backend in self.backends:
            backend.healthy = await self.health_check(backend)

    async def route_request(self, request: dict, session_id: str, strategy: str) -> dict:
        """Route request to chosen backend and record metrics."""
        # Update router strategy if changed
        if self.router.strategy != strategy:
            self.router.strategy = strategy

        backend = self.router.choose(session_id)
        backend.requests_in_flight += 1

        if self._session is None:
            raise RuntimeError("Proxy session not initialized")

        start_time = time.perf_counter()
        try:
            async with self._session.post(
                f"{backend.url}/v1/chat/completions",
                json={**request, "stream": False},
            ) as resp:
                resp.raise_for_status()
                result = await resp.json()

            latency_ms = (time.perf_counter() - start_time) * 1000

            # Extract token usage
            usage = result.get("usage", {})
            prompt_tokens = usage.get("prompt_tokens", 0)
            completion_tokens = usage.get("completion_tokens", 0)
            _ = prompt_tokens + completion_tokens

            # For demo, we simulate prefix hits based on strategy
            # In production, this would come from vLLM's prefix cache metrics
            prefix_hit = 0
            if strategy == "sticky" and prompt_tokens > 100:
                # Simulate cache reuse for sticky strategy
                prefix_hit = min(prompt_tokens // 2, 512)

            # Record metrics
            if self.meter:
                self.meter.record_generated(
                    completion_tokens, session_id=session_id, strategy=strategy
                )
                if prefix_hit > 0:
                    self.meter.record_skipped(
                        prefix_hit, session_id=session_id, strategy=strategy
                    )

            # Emit OTel span
            emit_routing_decision(
                session_id=session_id,
                chosen_instance=backend.url,
                prefix_hit_tokens=prefix_hit,
                queue_depth=backend.requests_in_flight,
                kv_pressure=0.0,  # Would come from exporter in production
                score=0.0,  # Would come from scoring function
                strategy=strategy,
                latency_ms=latency_ms,
            )

            return result

        except Exception:
            raise
        finally:
            backend.requests_in_flight -= 1

    async def handle_chat(self, request: web.Request) -> web.Response:
        """Handle /v1/chat/completions endpoint."""
        try:
            data = await request.json()
        except Exception:
            return web.json_response({"error": "Invalid JSON"}, status=400)

        session_id = data.get("session_id", "unknown")
        strategy = data.get("strategy", STRATEGY)

        try:
            result = await self.route_request(data, session_id, strategy)
            return web.json_response(result)
        except aiohttp.ClientError:
            return web.json_response({"error": "Backend error"}, status=502)
        except Exception:
            return web.json_response({"error": "Internal error"}, status=500)

    async def handle_metrics(self, request: web.Request) -> web.Response:
        """Expose Prometheus metrics."""
        return web.Response(body=generate_latest(), content_type="text/plain")


async def create_app() -> web.Application:
    """Create the aiohttp application."""
    server = ProxyServer()
    await server.init()

    app = web.Application()

    # Health check for load balancer
    async def health(request: web.Request) -> web.Response:
        await server.update_health()
        healthy = any(b.healthy for b in server.backends)
        return web.json_response(
            {"healthy": healthy, "backends": len(server.backends)},
            status=200 if healthy else 503,
        )

    app.router.add_get("/health", health)
    app.router.add_post("/v1/chat/completions", server.handle_chat)
    app.router.add_get("/metrics", server.handle_metrics)

    async def cleanup(app: web.Application) -> None:
        await server.close()

    app.on_cleanup.append(cleanup)
    return app


if __name__ == "__main__":
    web.run_app(create_app(), host="0.0.0.0", port=8080)
