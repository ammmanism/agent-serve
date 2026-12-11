"""MCP 2026-07-28 conformance: discovery, TTL cache, headers, MRTR, guards."""

from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from agent_serve.mcp.registry import (
    META_CLIENT_CAPABILITIES,
    META_CLIENT_INFO,
    META_PROTOCOL_VERSION,
    McpHeaderMismatchError,
    McpRegistryClient,
    ToolCallResult,
    ToolDefinition,
    encode_header_value,
)
from agent_serve.mcp.router import (
    HeaderHygieneError,
    HeaderMismatchError,
    LoopDetectedError,
    MaxToolCallsExceededError,
    OriginForbiddenError,
    OriginGuard,
    SchemaValidationError,
    ToolNotAllowedError,
    ToolRouter,
    ToolTimeoutError,
    validate_header_parity,
    validate_header_value,
)

REPO = Path(__file__).resolve().parents[1]


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def _meta() -> dict[str, Any]:
    return {
        META_PROTOCOL_VERSION: "2026-07-28",
        META_CLIENT_INFO: {"name": "test-client", "version": "0.1"},
        META_CLIENT_CAPABILITIES: {},
    }


def _mcp_body(method: str, params: dict[str, Any] | None = None, req_id: int = 1) -> dict[str, Any]:
    merged = dict(params or {})
    merged["_meta"] = _meta()
    return {"jsonrpc": "2.0", "id": req_id, "method": method, "params": merged}


def _mcp_headers(method: str, params: dict[str, Any] | None = None) -> dict[str, str]:
    params = params or {}
    headers = {
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": "2026-07-28",
        "Mcp-Method": method,
    }
    if method in ("tools/call", "prompts/get"):
        headers["Mcp-Name"] = str(params.get("name", ""))
    elif method == "resources/read":
        headers["Mcp-Name"] = str(params.get("uri", ""))
    return headers


def _load_demo_server() -> Any:
    path = REPO / "examples" / "demo_mcp_server.py"
    spec = importlib.util.spec_from_file_location("demo_mcp_server", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MATH_TOOL = {
    "name": "math_eval",
    "description": "Evaluate arithmetic",
    "inputSchema": {
        "type": "object",
        "properties": {"expression": {"type": "string"}},
        "required": ["expression"],
        "additionalProperties": False,
    },
}


def _client(handler: Any, clock: Any = None) -> tuple[McpRegistryClient, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def transport(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    return McpRegistryClient(
        "http://mcp.test",
        client_name="test-client",
        transport=httpx.MockTransport(transport),
        clock=clock,
    ), seen


def _json_body(request: httpx.Request) -> dict[str, Any]:
    return json.loads(request.content.decode())


# --- registry: discovery + headers ------------------------------------------


def test_discover_sends_spec_headers_and_meta() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": _json_body(request)["id"],
                "result": {
                    "resultType": "complete",
                    "supportedVersions": ["2026-07-28"],
                    "capabilities": {"tools": {}},
                    "_meta": {
                        "io.modelcontextprotocol/serverInfo": {
                            "name": "Srv",
                            "version": "1.0",
                        }
                    },
                    "ttlMs": 3600000,
                    "cacheScope": "public",
                },
            },
        )

    client, seen = _client(handler)
    result = asyncio.run(client.discover())
    assert result.supported_versions == ("2026-07-28",)
    assert result.server_name == "Srv"
    assert result.ttl_ms == 3600000
    request = seen[0]
    assert request.headers["accept"] == "application/json, text/event-stream"
    assert request.headers["mcp-protocol-version"] == "2026-07-28"
    assert request.headers["mcp-method"] == "server/discover"
    assert "mcp-name" not in request.headers
    assert "mcp-session-id" not in request.headers
    meta = _json_body(request)["params"]["_meta"]
    assert meta[META_PROTOCOL_VERSION] == "2026-07-28"
    assert meta[META_CLIENT_INFO]["name"] == "test-client"
    assert meta[META_CLIENT_CAPABILITIES] == {}


def test_tools_list_ttl_cache_expiry_and_invalidation() -> None:
    calls = {"count": 0}
    clock = FakeClock()

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": _json_body(request)["id"],
                "result": {"resultType": "complete", "tools": [MATH_TOOL], "ttlMs": 60000},
            },
        )

    client, _seen = _client(handler, clock=clock)
    first = asyncio.run(client.list_tools())
    second = asyncio.run(client.list_tools())
    assert [t.name for t in first] == ["math_eval"]
    assert [t.name for t in second] == ["math_eval"]
    assert calls["count"] == 1  # served from TTL cache
    clock.now += 61.0  # past ttlMs=60000
    asyncio.run(client.list_tools())
    assert calls["count"] == 2  # expired -> refetched
    client.invalidate_cache()
    asyncio.run(client.list_tools())
    assert calls["count"] == 3  # manual invalidation -> refetched


def test_call_tool_headers_and_mrtr_retry() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = _json_body(request)
        params = body["params"]
        if "inputResponses" in params:
            result: dict[str, Any] = {
                "resultType": "complete",
                "content": [{"type": "text", "text": "done"}],
                "isError": False,
            }
        else:
            result = {
                "resultType": "input_required",
                "inputRequests": {
                    "confirm": {
                        "method": "elicitation/create",
                        "params": {"mode": "form", "message": "ok?"},
                    }
                },
                "requestState": "state-abc",
            }
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})

    client, seen = _client(handler)
    first = asyncio.run(client.call_tool("math_eval", {"expression": "1+1"}))
    assert first.input_required
    assert first.request_state == "state-abc"
    assert "confirm" in first.input_requests
    headers = seen[0].headers
    assert headers["mcp-method"] == "tools/call"
    assert headers["mcp-name"] == "math_eval"
    retry = asyncio.run(
        client.call_tool(
            "math_eval",
            {"expression": "1+1"},
            input_responses={"confirm": {"action": "accept", "content": {"approved": True}}},
            request_state=first.request_state,
        )
    )
    assert not retry.input_required
    assert retry.content[0]["text"] == "done"
    retry_body = _json_body(seen[1])
    assert retry_body["params"]["requestState"] == "state-abc"
    assert retry_body["params"]["inputResponses"]["confirm"]["action"] == "accept"
    assert retry_body["id"] != _json_body(seen[0])["id"]  # MRTR: fresh id per attempt


def test_mcp_name_source_for_prompts_and_resources() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"jsonrpc": "2.0", "id": _json_body(request)["id"], "result": {"ok": True}},
        )

    client, seen = _client(handler)
    asyncio.run(client.get_prompt("greeting"))
    assert seen[0].headers["mcp-name"] == "greeting"
    assert seen[0].headers["mcp-method"] == "prompts/get"
    asyncio.run(client.read_resource("file:///tmp/config.json"))
    assert seen[1].headers["mcp-name"] == "file:///tmp/config.json"
    assert seen[1].headers["mcp-method"] == "resources/read"


def test_sse_stream_response_is_parsed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        req_id = _json_body(request)["id"]
        payload = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "resultType": "complete",
                "supportedVersions": ["2026-07-28"],
                "capabilities": {},
            },
        }
        return httpx.Response(
            200,
            content=f"data: {json.dumps(payload)}\n\n",
            headers={"content-type": "text/event-stream"},
        )

    client, _seen = _client(handler)
    result = asyncio.run(client.discover())
    assert result.supported_versions == ("2026-07-28",)


def test_header_mismatch_error_surfaces_code() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "jsonrpc": "2.0",
                "id": _json_body(request)["id"],
                "error": {"code": -32020, "message": "Header mismatch: Mcp-Name"},
            },
        )

    client, _seen = _client(handler)
    with pytest.raises(McpHeaderMismatchError) as excinfo:
        asyncio.run(client.list_tools())
    assert excinfo.value.code == -32020


def test_invalid_x_mcp_header_tool_is_excluded() -> None:
    bad = {
        "name": "bad_tool",
        "inputSchema": {
            "type": "object",
            "properties": {"amount": {"type": "number", "x-mcp-header": "Amount"}},
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": _json_body(request)["id"],
                "result": {"resultType": "complete", "tools": [MATH_TOOL, bad]},
            },
        )

    client, _seen = _client(handler)
    tools = asyncio.run(client.list_tools())
    assert [t.name for t in tools] == ["math_eval"]  # number param annotation invalid


# --- router: schema, allowlist, caps, loops, timeouts ------------------------


class FakeBackend:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.tools = [
            ToolDefinition(
                name="math_eval",
                input_schema={
                    "type": "object",
                    "properties": {"expression": {"type": "string"}},
                    "required": ["expression"],
                    "additionalProperties": False,
                },
            ),
            ToolDefinition(
                name="doc_lookup",
                input_schema={
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
            ),
            ToolDefinition(name="slow", input_schema={"type": "object"}),
        ]

    async def list_tools(self) -> list[ToolDefinition]:
        return list(self.tools)

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        *,
        input_responses: dict[str, Any] | None = None,
        request_state: str | None = None,
    ) -> ToolCallResult:
        self.calls.append((name, dict(arguments or {})))
        if name == "slow":
            await asyncio.sleep(0.3)
        return ToolCallResult(result_type="complete", content=({"type": "text", "text": "ok"},))


def _router(**kwargs: Any) -> tuple[ToolRouter, FakeBackend]:
    backend = FakeBackend()
    return ToolRouter(backend, **kwargs), backend


def test_schema_rejection_before_dispatch() -> None:
    router, backend = _router()
    with pytest.raises(SchemaValidationError):
        asyncio.run(router.call("s1", "math_eval", {}))  # missing required
    with pytest.raises(SchemaValidationError):
        asyncio.run(router.call("s1", "math_eval", {"expression": 3}))  # wrong type
    with pytest.raises(SchemaValidationError):
        asyncio.run(router.call("s1", "math_eval", {"expression": "1", "extra": 1}))
    assert backend.calls == []  # nothing dispatched upstream


def test_allowlist_enforcement() -> None:
    router, backend = _router()
    router.set_allowlist("s1", {"math_eval"})
    with pytest.raises(ToolNotAllowedError):
        asyncio.run(router.call("s1", "doc_lookup", {"query": "routing"}))
    assert backend.calls == []
    result = asyncio.run(router.call("s1", "math_eval", {"expression": "1+1"}))
    assert result.content[0]["text"] == "ok"


def test_max_calls_per_turn_and_begin_turn_reset() -> None:
    router, _backend = _router(max_calls_per_turn=2)
    router.begin_turn("s1")
    asyncio.run(router.call("s1", "math_eval", {"expression": "1"}))
    asyncio.run(router.call("s1", "math_eval", {"expression": "2"}))
    with pytest.raises(MaxToolCallsExceededError):
        asyncio.run(router.call("s1", "math_eval", {"expression": "3"}))
    router.begin_turn("s1")
    asyncio.run(router.call("s1", "math_eval", {"expression": "3"}))  # no raise


def test_loop_detection_breaks_infinite_repeats() -> None:
    router, backend = _router(loop_threshold=3)
    router.begin_turn("s1")
    for _ in range(3):
        asyncio.run(router.call("s1", "math_eval", {"expression": "1+1"}))
    with pytest.raises(LoopDetectedError):
        asyncio.run(router.call("s1", "math_eval", {"expression": "1+1"}))
    assert len(backend.calls) == 3  # identical 4th call never dispatched
    router.begin_turn("s1")  # new turn resets signatures
    asyncio.run(router.call("s1", "math_eval", {"expression": "1+1"}))
    assert len(backend.calls) == 4


def test_per_tool_timeout() -> None:
    router, _backend = _router(default_timeout_s=5.0, tool_timeouts={"slow": 0.05})
    with pytest.raises(ToolTimeoutError):
        asyncio.run(router.call("s1", "slow", {}))


def test_session_store_is_bounded() -> None:
    router, _backend = _router(max_sessions=2)
    for sid in ("a", "b", "c"):
        router.begin_turn(sid)
    assert router.session_count() == 2


def test_header_hygiene_rejects_crlf() -> None:
    with pytest.raises(HeaderHygieneError):
        validate_header_value("X-Test", "ok\r\nInjected: 1")
    router, backend = _router()
    with pytest.raises(HeaderHygieneError):
        asyncio.run(router.call("s1", "math_eval\r\nX-Evil: 1", {"expression": "1"}))
    assert backend.calls == []


# --- server guards: Origin + header parity -----------------------------------


def test_origin_guard_loopback_default() -> None:
    guard = OriginGuard()
    guard.check(None)  # non-browser client: allowed
    guard.check("http://127.0.0.1:8000")  # loopback: allowed
    with pytest.raises(OriginForbiddenError) as excinfo:
        guard.check("https://evil.example")
    assert excinfo.value.status == 403
    OriginGuard(allowed_hosts={"example.com"}).check("https://example.com")


def test_header_parity_valid_and_encoded_name() -> None:
    params = {"name": "café", "arguments": {}}
    headers = _mcp_headers("tools/call", params)
    headers["Mcp-Name"] = encode_header_value("café")
    validate_header_parity(headers, _mcp_body("tools/call", params))


def test_header_parity_mismatches_raise_32020() -> None:
    params = {"name": "math_eval", "arguments": {}}
    body = _mcp_body("tools/call", params)

    missing_method = _mcp_headers("tools/call", params)
    del missing_method["Mcp-Method"]
    with pytest.raises(HeaderMismatchError) as excinfo:
        validate_header_parity(missing_method, body)
    assert excinfo.value.code == -32020
    assert excinfo.value.status == 400

    wrong_name = _mcp_headers("tools/call", params)
    wrong_name["Mcp-Name"] = "other_tool"
    with pytest.raises(HeaderMismatchError):
        validate_header_parity(wrong_name, body)

    missing_version = _mcp_headers("tools/call", params)
    del missing_version["MCP-Protocol-Version"]
    with pytest.raises(HeaderMismatchError):
        validate_header_parity(missing_version, body)

    wrong_version = _mcp_headers("tools/call", params)
    wrong_version["MCP-Protocol-Version"] = "1999-01-01"
    with pytest.raises(HeaderMismatchError):
        validate_header_parity(wrong_version, body)


# --- reference server (pure handler + FastAPI adapter) ------------------------


def test_demo_server_discover_list_and_math() -> None:
    server = _load_demo_server()
    status, payload = server.handle_mcp(
        _mcp_headers("server/discover"), _mcp_body("server/discover")
    )
    assert status == 200
    assert payload["result"]["supportedVersions"] == ["2026-07-28"]

    status, payload = server.handle_mcp(_mcp_headers("tools/list"), _mcp_body("tools/list"))
    assert status == 200
    result = payload["result"]
    assert [t["name"] for t in result["tools"]] == ["math_eval", "doc_lookup", "approval_action"]
    assert result["ttlMs"] > 0
    assert result["cacheScope"] == "public"

    params = {"name": "math_eval", "arguments": {"expression": "2+3*4"}}
    status, payload = server.handle_mcp(
        _mcp_headers("tools/call", params), _mcp_body("tools/call", params)
    )
    assert status == 200
    assert "14" in payload["result"]["content"][0]["text"]
    assert payload["result"]["structuredContent"] == {"result": 14}

    evil = {"name": "math_eval", "arguments": {"expression": "__import__('os').system('id')"}}
    _status, payload = server.handle_mcp(
        _mcp_headers("tools/call", evil), _mcp_body("tools/call", evil)
    )
    assert payload["result"]["isError"] is True  # AST sandbox rejects non-arith


def test_demo_server_mrtr_approval_flow() -> None:
    server = _load_demo_server()
    params = {"name": "approval_action", "arguments": {"action": "deploy"}}
    _status, payload = server.handle_mcp(
        _mcp_headers("tools/call", params), _mcp_body("tools/call", params)
    )
    result = payload["result"]
    assert result["resultType"] == "input_required"
    assert result["inputRequests"]["confirm"]["method"] == "elicitation/create"
    state = result["requestState"]

    retry = dict(params)
    retry["inputResponses"] = {"confirm": {"action": "accept", "content": {"approved": True}}}
    retry["requestState"] = state
    _status, payload = server.handle_mcp(
        _mcp_headers("tools/call", retry), _mcp_body("tools/call", retry, req_id=2)
    )
    assert payload["result"]["resultType"] == "complete"
    assert "executed: deploy" in payload["result"]["content"][0]["text"]


def test_demo_server_origin_and_parity_status_codes() -> None:
    server = _load_demo_server()
    headers = _mcp_headers("server/discover")
    headers["Origin"] = "https://evil.example"
    status, _payload = server.handle_mcp(headers, _mcp_body("server/discover"))
    assert status == 403

    params = {"name": "math_eval", "arguments": {"expression": "1"}}
    bad = _mcp_headers("tools/call", params)
    bad["Mcp-Name"] = "doc_lookup"
    status, payload = server.handle_mcp(bad, _mcp_body("tools/call", params))
    assert status == 400
    assert payload["error"]["code"] == -32020


def test_demo_server_fastapi_adapter() -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    server = _load_demo_server()
    client = TestClient(server.create_app())
    assert (
        client.post(
            "/mcp", json=_mcp_body("server/discover"), headers=_mcp_headers("server/discover")
        ).status_code
        == 200
    )
    evil = _mcp_headers("server/discover")
    evil["Origin"] = "https://evil.example"
    assert client.post("/mcp", json=_mcp_body("server/discover"), headers=evil).status_code == 403
    missing = _mcp_headers("tools/call", {"name": "math_eval"})
    del missing["Mcp-Method"]
    resp = client.post(
        "/mcp",
        json=_mcp_body("tools/call", {"name": "math_eval", "arguments": {}}),
        headers=missing,
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == -32020
