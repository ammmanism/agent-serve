"""Chaos engineering suite: fault injection against the agent serving path.

Five production failure scenarios, all deterministic and offline:
MCP timeout/503 storm, worker crash mid-session, hotspot thundering herd,
runaway tool-call loop, and malformed/spoofed MCP traffic. Each scenario
asserts bounded recovery and clean accounting — no stuck tasks, no leaked
in-flight slots, no unhandled exception types leaking across boundaries.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest

from agent_serve.mcp.registry import (
    McpHeaderMismatchError,
    McpHttpError,
    McpProtocolError,
    McpRegistryClient,
    ToolCallResult,
    ToolDefinition,
)
from agent_serve.mcp.router import LoopDetectedError, ToolRouter, ToolTimeoutError
from agent_serve.routing.prefix_affinity import (
    PrefixAffinityRouter,
    WorkerHealth,
    normalize_prefix_key,
)
from agent_serve.telemetry.metrics import AgentTelemetryMetrics

REPO = Path(__file__).resolve().parents[2]
MATH_TOOL = ToolDefinition(
    name="math_eval",
    input_schema={
        "type": "object",
        "properties": {"expression": {"type": "string"}},
        "required": ["expression"],
        "additionalProperties": False,
    },
)


class FakeBackend:
    """In-process MCP backend double with scriptable latency."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.slow = False

    async def list_tools(self) -> list[ToolDefinition]:
        return [MATH_TOOL]

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        input_responses: dict[str, Any] | None = None,
        request_state: str | None = None,
    ) -> ToolCallResult:
        del input_responses, request_state
        self.calls.append((name, dict(arguments or {})))
        if self.slow:
            await asyncio.sleep(0.3)
        return ToolCallResult(result_type="complete", content=({"type": "text", "text": "ok"},))


def _load_demo_server() -> Any:
    path = REPO / "examples" / "demo_mcp_server.py"
    spec = importlib.util.spec_from_file_location("demo_mcp_server_chaos", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _body(method: str, params: dict[str, Any] | None = None, req_id: int = 1) -> dict[str, Any]:
    merged = dict(params or {})
    merged["_meta"] = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "chaos", "version": "0"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    return {"jsonrpc": "2.0", "id": req_id, "method": method, "params": merged}


def _headers(method: str, params: dict[str, Any] | None = None) -> dict[str, str]:
    params = params or {}
    headers = {
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2026-07-28",
        "Mcp-Method": method,
    }
    if "name" in params:
        headers["Mcp-Name"] = str(params["name"])
    return headers


# --- 1. MCP server timeout & 503 storm ------------------------------------------


def test_mcp_timeout_then_503_storm_recovers_cleanly() -> None:
    async def scenario() -> None:
        # Hung upstream: router timeout bounds the damage, no tasks leak.
        backend = FakeBackend()
        backend.slow = True
        router = ToolRouter(backend, tool_timeouts={"math_eval": 0.05}, default_timeout_s=1.0)
        with pytest.raises(ToolTimeoutError):
            await router.call("s1", "math_eval", {"expression": "1+1"})
        assert len(asyncio.all_tasks()) == 1  # only the scenario task remains
        backend.slow = False
        result = await router.call("s1", "math_eval", {"expression": "2+2"})
        assert result.content[0]["text"] == "ok"  # bounded recovery, same session

        # 503 storm from the real client: clean typed error, then recovery.
        state = {"mode": "503"}

        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content.decode())
            if body["method"] == "tools/call" and state["mode"] == "503":
                return httpx.Response(503, text="upstream unavailable")
            result_payload: dict[str, Any] = {"resultType": "complete", "tools": []}
            if body["method"] == "tools/call":
                result_payload = {
                    "resultType": "complete",
                    "content": [{"type": "text", "text": "recovered"}],
                }
            elif body["method"] == "tools/list":
                result_payload = {
                    "resultType": "complete",
                    "tools": [
                        {
                            "name": "math_eval",
                            "inputSchema": MATH_TOOL.input_schema,
                        }
                    ],
                }
            return httpx.Response(
                200, json={"jsonrpc": "2.0", "id": body["id"], "result": result_payload}
            )

        client = McpRegistryClient(
            "http://mcp.test", transport=httpx.MockTransport(handler), timeout=1.0
        )
        with pytest.raises(McpHttpError) as excinfo:
            await client.call_tool("math_eval", {"expression": "1+1"})
        assert excinfo.value.status == 503
        state["mode"] = "ok"
        recovered = await client.call_tool("math_eval", {"expression": "1+1"})
        assert recovered.content[0]["text"] == "recovered"
        assert len(asyncio.all_tasks()) == 1

    asyncio.run(scenario())


# --- 2. Worker crash mid-session ----------------------------------------------------


def test_worker_crash_mid_session_remaps_without_crashing_session() -> None:
    router = PrefixAffinityRouter(["w0", "w1", "w2"])
    key = normalize_prefix_key("crash-sys", ["tool-a"])
    pinned: str | None = None
    for _turn in range(3):  # turns 1-3 stick to the warm worker
        with router.lease(key, session_id="s-crash") as worker:
            if pinned is None:
                pinned = worker
            assert worker == pinned
    assert pinned is not None
    router.mark_unhealthy(pinned)  # crash between turn 3 and turn 4
    assert router.health_of(pinned) is WorkerHealth.UNHEALTHY
    with router.lease(key, session_id="s-crash") as worker:
        assert worker != pinned  # seamless remap to a healthy replica
        assert router.health_of(worker) is WorkerHealth.HEALTHY
    assert all(count == 0 for count in router.loads().values())


# --- 3. Hotspot thundering herd ---------------------------------------------------------


def test_hotspot_thundering_herd_spills_and_releases_all_slots() -> None:
    router = PrefixAffinityRouter(["w0", "w1", "w2"])
    key = normalize_prefix_key("herd-sys", ["tool-a"])
    primary = router.route(key)
    max_load_seen: dict[str, int] = {worker: 0 for worker in router.loads()}

    async def one_turn(index: int) -> str:
        with router.lease(key, session_id=f"herd-{index}") as worker:
            for name, load in router.loads().items():
                max_load_seen[name] = max(max_load_seen[name], load)
            await asyncio.sleep(0.01)  # hold the slot so the herd overlaps
            return worker

    async def herd() -> list[str]:
        return await asyncio.gather(*(one_turn(i) for i in range(100)))

    results = asyncio.run(herd())
    assert len(results) == 100
    assert len(set(results)) >= 2  # spillover engaged
    assert results.count(primary) < 100  # primary did not absorb the whole herd
    # bounded-load ceiling at full herd: ceil(1.25 * total / 3) reaches 42;
    # a primary at exactly the bound still admits one turn, so 43 is the cap
    assert max_load_seen[primary] <= 43
    assert all(count == 0 for count in router.loads().values())  # every slot released


# --- 4. Runaway infinite tool-call loop ----------------------------------------------------


def test_runaway_loop_breaker_trips_and_increments_metric() -> None:
    from prometheus_client import CollectorRegistry

    async def scenario() -> tuple[FakeBackend, AgentTelemetryMetrics]:
        backend = FakeBackend()
        metrics = AgentTelemetryMetrics(CollectorRegistry())
        router = ToolRouter(backend, loop_threshold=3)
        router.begin_turn("loopy")
        for _ in range(50):  # model emits the identical call forever
            try:
                await router.call("loopy", "math_eval", {"expression": "1+1"})
            except LoopDetectedError:
                metrics.record_loop_breaker_trip()
                break
        return backend, metrics

    backend, metrics = asyncio.run(scenario())
    assert len(backend.calls) == 3  # breaker fired at threshold; nothing else dispatched
    assert "agentserve_loop_breaker_trips_total 1.0" in metrics.render().decode()


# --- 5. Malformed MCP responses & header spoofing ----------------------------------------------


def test_malformed_and_spoofed_mcp_traffic_fails_cleanly() -> None:
    server = _load_demo_server()
    params = {"name": "math_eval", "arguments": {"expression": "1+1"}}

    # invalid request shapes: typed 400s, zero unhandled exceptions
    status, payload = server.handle_mcp(_headers("tools/call", params), ["not-a-dict"])
    assert status == 400
    assert payload["error"]["code"] == -32600
    status, payload = server.handle_mcp(_headers("tools/call", params), {"jsonrpc": "2.0", "id": 7})
    assert status == 400

    # spoofed Mcp-Name (header says one tool, body says another): -32020
    spoofed = _headers("tools/call", params)
    spoofed["Mcp-Name"] = "doc_lookup"
    status, payload = server.handle_mcp(spoofed, _body("tools/call", params))
    assert status == 400
    assert payload["error"]["code"] == -32020

    # disallowed Origin: 403
    evil = _headers("tools/call", params)
    evil["Origin"] = "https://evil.example"
    status, _payload = server.handle_mcp(evil, _body("tools/call", params))
    assert status == 403

    # malformed JSON from upstream: client maps to a protocol error, cleanly
    def garbage(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(
            200, content=b"this is not json", headers={"content-type": "application/json"}
        )

    client = McpRegistryClient("http://mcp.test", transport=httpx.MockTransport(garbage))
    with pytest.raises(McpProtocolError) as excinfo:
        asyncio.run(client.list_tools())
    assert excinfo.value.code == -32700

    # header-mismatch error payload from upstream: typed, code preserved
    def mismatch(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        return httpx.Response(
            400,
            json={
                "jsonrpc": "2.0",
                "id": body["id"],
                "error": {"code": -32020, "message": "Header mismatch"},
            },
        )

    client2 = McpRegistryClient("http://mcp.test", transport=httpx.MockTransport(mismatch))
    with pytest.raises(McpHeaderMismatchError):
        asyncio.run(client2.list_tools())
