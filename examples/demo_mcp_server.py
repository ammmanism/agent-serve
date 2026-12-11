"""Reference local MCP 2026-07-28 server (Streamable HTTP, loopback default).

Run: ``uv run python examples/demo_mcp_server.py`` (binds 127.0.0.1:8000
unless ``MCP_HOST``/``MCP_PORT`` override). Implements ``server/discover``,
``tools/list`` (with ``ttlMs``/``cacheScope``), and ``tools/call`` for three
deterministic tools: ``math_eval`` (safe AST arithmetic), ``doc_lookup``
(in-memory snippets), and ``approval_action`` (MRTR confirmation flow:
first call returns ``resultType: "input_required"`` with an elicitation
request; retry with ``inputResponses`` + echoed ``requestState`` completes).

The protocol logic lives in the pure ``handle_mcp(headers, body)`` function
so it is testable without HTTP; the FastAPI app is a thin adapter. Header
parity (-32020) and Origin (403) guards come from
``agent_serve.mcp.router`` — the same code the client router ships.
"""

from __future__ import annotations

import ast
import base64
import json
import operator
import os
import sys
from pathlib import Path
from types import MappingProxyType
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_serve.mcp.router import (  # noqa: E402
    HeaderHygieneError,
    HeaderMismatchError,
    OriginForbiddenError,
    OriginGuard,
    validate_header_parity,
)

PROTOCOL_VERSION = "2026-07-28"
DEFAULT_HOST = "127.0.0.1"  # spec: local servers SHOULD bind localhost only
SERVER_NAME = "agent-serve-demo-mcp"
SERVER_VERSION = "1.0.0"
TOOLS_TTL_MS = 300_000
DISCOVER_TTL_MS = 3_600_000

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "math_eval",
        "title": "Safe arithmetic",
        "description": "Evaluate an arithmetic expression (+ - * / // % **, parentheses).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "expression": {"type": "string", "description": "Arithmetic expression"},
            },
            "required": ["expression"],
            "additionalProperties": False,
        },
    },
    {
        "name": "doc_lookup",
        "title": "Doc snippet lookup",
        "description": "Look up an in-memory documentation snippet by keyword.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keyword to search for"},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "approval_action",
        "title": "Approval-gated action",
        "description": "Perform an action only after elicited human approval (MRTR demo).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "description": "Action to approve and run"},
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    },
]

SNIPPETS: dict[str, str] = {
    "routing": "Session-aware routing pins a session to the worker holding its warm KV prefix.",
    "cache": "Prefix caches are bounded LRU stores; eviction reclaims the coldest entries first.",
    "hashing": "Bounded-load consistent hashing walks clockwise past workers over capacity.",
    "mcp": "MCP 2026-07-28 is stateless: discovery replaces the initialize handshake.",
}

_BINOPS: dict[type[Any], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}


def _eval_ast(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_ast(node.body)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ValueError("only numeric literals are allowed")
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        value = _eval_ast(node.operand)
        return value if isinstance(node.op, ast.UAdd) else -value
    if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
        left = _eval_ast(node.left)
        right = _eval_ast(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 64:
            raise ValueError("exponent too large")
        result = _BINOPS[type(node.op)](left, right)
        if abs(result) > 1e15:
            raise ValueError("result magnitude too large")
        return float(result)
    raise ValueError(f"disallowed expression element: {type(node).__name__}")


def _text_result(text: str, *, is_error: bool = False, structured: Any = None) -> dict[str, Any]:
    result: dict[str, Any] = {
        "resultType": "complete",
        "content": [{"type": "text", "text": text}],
        "isError": is_error,
    }
    if structured is not None:
        result["structuredContent"] = structured
    return result


def _call_math_eval(arguments: dict[str, Any]) -> dict[str, Any]:
    expression = arguments.get("expression")
    if not isinstance(expression, str) or not expression.strip():
        return _text_result("math_eval requires a non-empty string 'expression'", is_error=True)
    try:
        tree = ast.parse(expression, mode="eval")
        if sum(1 for _ in ast.walk(tree)) > 100:
            raise ValueError("expression too large")
        value = _eval_ast(tree)
    except (SyntaxError, ValueError, ZeroDivisionError, OverflowError) as exc:
        return _text_result(f"math_eval rejected expression: {exc}", is_error=True)
    display: Any = int(value) if float(value).is_integer() else value
    return _text_result(f"{expression} = {display}", structured={"result": display})


def _call_doc_lookup(arguments: dict[str, Any]) -> dict[str, Any]:
    query = arguments.get("query")
    if not isinstance(query, str) or not query.strip():
        return _text_result("doc_lookup requires a non-empty string 'query'", is_error=True)
    needle = query.strip().lower()
    hits = [(topic, text) for topic, text in sorted(SNIPPETS.items()) if needle in topic]
    if not hits:
        hits = [(topic, text) for topic, text in sorted(SNIPPETS.items()) if needle in text.lower()]
    if not hits:
        return _text_result(f"no snippet for {query!r}", is_error=True)
    topic, text = hits[0]
    return _text_result(text, structured={"topic": topic, "text": text})


def _call_approval_action(params: dict[str, Any]) -> dict[str, Any]:
    arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
    action = arguments.get("action")
    if not isinstance(action, str) or not action.strip():
        return _text_result("approval_action requires a non-empty string 'action'", is_error=True)
    responses = params.get("inputResponses")
    confirm = responses.get("confirm") if isinstance(responses, dict) else None
    if not isinstance(confirm, dict):
        state = base64.urlsafe_b64encode(
            json.dumps({"action": action}, separators=(",", ":")).encode()
        ).decode()
        return {
            "resultType": "input_required",
            "inputRequests": {
                "confirm": {
                    "method": "elicitation/create",
                    "params": {
                        "mode": "form",
                        "message": f"Approve action {action!r}?",
                        "requestedSchema": {
                            "type": "object",
                            "properties": {"approved": {"type": "boolean"}},
                            "required": ["approved"],
                        },
                    },
                }
            },
            # Demo-grade opaque state (no integrity protection); a real
            # server MUST HMAC/AEAD-protect requestState per MRTR rules.
            "requestState": state,
        }
    content = confirm.get("content") if isinstance(confirm.get("content"), dict) else {}
    if content.get("approved") is True:
        return _text_result(f"executed: {action}", structured={"action": action, "approved": True})
    return _text_result(
        f"declined: {action}", is_error=True, structured={"action": action, "approved": False}
    )


def _dispatch(method: str, params: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    if method == "server/discover":
        return 200, {
            "resultType": "complete",
            "supportedVersions": [PROTOCOL_VERSION],
            "capabilities": {"tools": {"listChanged": False}},
            "_meta": {
                "io.modelcontextprotocol/serverInfo": {
                    "name": SERVER_NAME,
                    "version": SERVER_VERSION,
                }
            },
            "instructions": "Demo MCP server: math_eval, doc_lookup, approval_action.",
            "ttlMs": DISCOVER_TTL_MS,
            "cacheScope": "public",
        }
    if method == "tools/list":
        return 200, {
            "resultType": "complete",
            "tools": TOOL_DEFINITIONS,
            "ttlMs": TOOLS_TTL_MS,
            "cacheScope": "public",
        }
    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        if name == "math_eval":
            return 200, _call_math_eval(arguments)
        if name == "doc_lookup":
            return 200, _call_doc_lookup(arguments)
        if name == "approval_action":
            return 200, _call_approval_action(params)
        return 200, {"__error__": (-32602, f"Unknown tool: {name}")}
    return 404, {"__error__": (-32601, f"Method not found: {method}")}


def handle_mcp(
    headers: Any,
    body: Any,
    *,
    origin_guard: OriginGuard | None = None,
) -> tuple[int, dict[str, Any] | None]:
    """Handle one POST /mcp exchange; returns (HTTP status, JSON-RPC payload)."""
    guard = origin_guard or OriginGuard()
    header_map = {str(k).lower(): str(v) for k, v in dict(headers).items()}
    request_id = body.get("id") if isinstance(body, dict) else None
    try:
        guard.check(header_map.get("origin"))
    except OriginForbiddenError:
        return 403, {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32000, "message": "invalid Origin"},
        }
    if not isinstance(body, dict) or not isinstance(body.get("method"), str):
        return 400, {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": -32600, "message": "invalid request object"},
        }
    if "id" not in body:  # JSON-RPC notification: 202, no body (stateless era)
        return 202, None
    try:
        validate_header_parity(MappingProxyType(header_map), body)
    except (HeaderMismatchError, HeaderHygieneError) as exc:
        code = getattr(exc, "code", -32020)
        return 400, {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": int(code), "message": str(exc)},
        }
    params = body.get("params") if isinstance(body.get("params"), dict) else {}
    status, result = _dispatch(str(body["method"]), params)
    if "__error__" in result:
        code, message = result["__error__"]
        return status, {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": code, "message": message},
        }
    return status, {"jsonrpc": "2.0", "id": request_id, "result": result}


def create_app(allowed_hosts: Any = None) -> Any:
    """Build the FastAPI app (thin HTTP adapter over ``handle_mcp``)."""
    from fastapi import FastAPI, Request
    from fastapi.responses import JSONResponse, Response

    guard = OriginGuard(allowed_hosts)
    app = FastAPI(title=SERVER_NAME)

    async def mcp_endpoint(request: Request) -> Any:
        try:
            body = await request.json()
        except Exception:
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": "parse error"},
                },
                status_code=400,
            )
        status, payload = handle_mcp(request.headers, body, origin_guard=guard)
        if payload is None:
            return Response(status_code=status)
        return JSONResponse(payload, status_code=status)

    # `from __future__ import annotations` makes Request a string here and it
    # is only imported inside create_app, so pin real annotations before
    # FastAPI inspects the signature at route registration.
    mcp_endpoint.__annotations__ = {"request": Request, "return": Any}
    app.post("/mcp")(mcp_endpoint)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "protocol": PROTOCOL_VERSION}

    return app


def main() -> None:
    import uvicorn

    host = os.environ.get("MCP_HOST", DEFAULT_HOST)
    port = int(os.environ.get("MCP_PORT", "8000"))
    uvicorn.run(create_app(), host=host, port=port)


if __name__ == "__main__":
    main()
