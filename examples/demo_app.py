"""Interactive agent-serve demo UI (FastAPI, single-file HTML/JS).

Run locally: ``python examples/demo_app.py`` then open
http://127.0.0.1:8080/demo — or via the root compose stack. Three panels:

- Multi-turn session routing: sticky worker assignment + prefix-cache
  hit indicator, driven by the real ``PrefixAffinityRouter`` and
  ``PrefixIndex`` over deterministic cumulative token sequences.
- Hotspot burst: N concurrent-style turns on one prefix hash showing
  bounded-load spillover distribution across workers.
- MCP 2026-07-28 tool call: builds the exact spec headers
  (``Mcp-Method``/``Mcp-Name``/``MCP-Protocol-Version``), schema-validates
  arguments before dispatch, and calls the reference demo MCP server
  handler — including the MRTR ``approval_action`` confirmation flow.
"""

from __future__ import annotations

import hashlib
import importlib.util
import os
import random
import sys
import threading
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import HTMLResponse, JSONResponse  # noqa: E402

from agent_serve.mcp.registry import McpRegistryClient  # noqa: E402
from agent_serve.mcp.router import SchemaValidationError, validate_against_schema  # noqa: E402
from agent_serve.prefix_index import PrefixIndex  # noqa: E402
from agent_serve.routing.prefix_affinity import (  # noqa: E402
    PrefixAffinityRouter,
    normalize_prefix_key,
)

WORKER_IDS = [
    worker.strip()
    for worker in os.environ.get("WORKER_IDS", "mock-worker-1,mock-worker-2,mock-worker-3").split(
        ","
    )
    if worker.strip()
]
SYSTEM_TOKENS = tuple(range(10_000, 10_384))  # shared system prefix (tokens)
LOCK = threading.Lock()


def _load_mcp_server() -> Any:
    path = Path(__file__).resolve().parent / "demo_mcp_server.py"
    spec = importlib.util.spec_from_file_location("demo_mcp_server_app", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class DemoState:
    """Mutable demo state: one affinity router, one prefix index, sessions."""

    def __init__(self) -> None:
        self.router = PrefixAffinityRouter(WORKER_IDS)
        self.index = PrefixIndex(token_budget=250_000)
        self.sessions: dict[str, dict[str, Any]] = {}
        self.counter = 0

    def reset(self) -> None:
        self.router = PrefixAffinityRouter(WORKER_IDS)
        self.index = PrefixIndex(token_budget=250_000)
        self.sessions.clear()
        self.counter = 0


STATE = DemoState()


def _session_tokens(session_id: str, turn: int) -> tuple[int, ...]:
    """Cumulative prompt: shared system prefix + session growth per turn."""
    seed = int.from_bytes(hashlib.sha256(session_id.encode()).digest()[:4], "big")
    rng = random.Random(seed)
    session_block = tuple(rng.choices(range(500_000, 550_000), k=96))
    growth: list[int] = []
    for step in range(turn + 1):
        growth.extend(rng.choices(range(600_000, 650_000), k=32 + step * 4))
    return SYSTEM_TOKENS + session_block + tuple(growth)


def create_app() -> FastAPI:
    app = FastAPI(title="agent-serve demo")
    mcp_server = _load_mcp_server()
    mcp_client = McpRegistryClient(os.environ.get("MCP_SERVER_URL", "http://127.0.0.1:8000"))

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/demo", response_class=HTMLResponse)
    def demo() -> str:
        return DEMO_HTML

    @app.post("/demo/reset")
    def reset() -> dict[str, str]:
        with LOCK:
            STATE.reset()
        return {"status": "reset"}

    @app.post("/demo/session-turn")
    async def session_turn(request: Request) -> Any:
        body = await request.json()
        system_prompt = str(body.get("system_prompt", "demo-system"))
        with LOCK:
            if body.get("session_id"):
                session_id = str(body["session_id"])
            else:
                STATE.counter += 1
                session_id = f"demo-session-{STATE.counter}"
            session = STATE.sessions.setdefault(session_id, {"turn": -1})
            session["turn"] += 1
            turn = int(session["turn"])
            tokens = _session_tokens(session_id, turn)
            key = normalize_prefix_key(system_prompt, ["math_eval", "doc_lookup"], session_id)
            with STATE.router.lease(key, session_id=session_id) as worker:
                found = STATE.index.lookup(worker, 0, tokens)
                cached = int(found) if isinstance(found, int) else 0
                STATE.index.insert(worker, 0, tokens, len(tokens))
            return {
                "session_id": session_id,
                "turn": turn,
                "worker": worker,
                "cache_hit": cached > 0,
                "cached_prefix_tokens": cached,
                "prompt_tokens": len(tokens),
                "prefix_hash": hashlib.sha256(
                    ",".join(map(str, SYSTEM_TOKENS)).encode()
                ).hexdigest()[:16],
            }

    @app.post("/demo/hotspot")
    async def hotspot(request: Request) -> Any:
        body = await request.json()
        turns = max(1, min(int(body.get("turns", 100)), 500))
        key = normalize_prefix_key("hotspot-system", ["math_eval"], None)
        router = PrefixAffinityRouter(WORKER_IDS)
        primary = router.route(key)
        held: list[str] = []
        distribution: dict[str, int] = {worker: 0 for worker in WORKER_IDS}
        try:
            for index in range(turns):
                worker = router.pick(key, session_id=f"hotspot-{index}")
                held.append(worker)
                distribution[worker] += 1
        finally:
            for worker in held:
                router.release(worker)
        return {
            "turns": turns,
            "primary_worker": primary,
            "distribution": distribution,
            "spillover_events": turns - distribution[primary],
            "max_load_observed": max(distribution.values(), default=0),
        }

    @app.post("/demo/mcp-call")
    async def mcp_call(request: Request) -> Any:
        body = await request.json()
        tool = str(body.get("tool", "math_eval"))
        arguments = body.get("arguments") or {}
        params: dict[str, Any] = {"name": tool, "arguments": arguments}
        if body.get("input_responses") is not None:
            params["inputResponses"] = body["input_responses"]
        if body.get("request_state") is not None:
            params["requestState"] = body["request_state"]
        headers = mcp_client.build_headers("tools/call", params)
        shown_headers = {
            name: headers[name]
            for name in ("Accept", "MCP-Protocol-Version", "Mcp-Method", "Mcp-Name")
            if name in headers
        }
        schema = next(
            (
                definition.get("inputSchema", {})
                for definition in mcp_server.TOOL_DEFINITIONS
                if definition.get("name") == tool
            ),
            None,
        )
        if schema is not None:
            try:
                validate_against_schema(arguments, schema)
            except SchemaValidationError as exc:
                return JSONResponse(
                    {
                        "validation_ok": False,
                        "error": str(exc),
                        "headers": shown_headers,
                        "status": 400,
                    }
                )
        body_params = dict(params)
        body_params["_meta"] = mcp_client.build_meta()
        rpc_body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": body_params}
        status, payload = mcp_server.handle_mcp(headers, rpc_body)
        return {
            "validation_ok": True,
            "headers": shown_headers,
            "status": status,
            "response": payload,
        }

    return app


DEMO_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>agent-serve demo</title>
<style>
  body { font-family: system-ui, sans-serif; margin: 2rem auto;
         max-width: 900px; padding: 0 1rem; }
  h1 { font-size: 1.4rem; }
  section { border: 1px solid #ddd; border-radius: 8px;
            padding: 1rem; margin: 1rem 0; }
  pre { background: #111; color: #eee; padding: 0.75rem; border-radius: 6px;
        overflow: auto; max-height: 260px; }
  button { margin-right: 0.5rem; }
  .hit { color: #1a7f1a; font-weight: 600; }
  .miss { color: #b06a00; font-weight: 600; }
</style>
</head>
<body>
<h1>agent-serve interactive demo</h1>
<p>Prefix-affinity routing, bounded-load spillover, and MCP 2026-07-28
tool calls — live, in-process.</p>

<section>
  <h2>Multi-turn session routing</h2>
  <p>Each turn sticks to the same worker; turn 2+ hits its warm KV prefix.</p>
  <button id="turn-btn">Send next turn</button>
  <span id="turn-status"></span>
  <pre id="turn-out">…</pre>
</section>

<section>
  <h2>Hotspot burst (bounded-load spillover)</h2>
  <p>100 turns, one shared system-prompt prefix, held simultaneously.</p>
  <button id="hotspot-btn">Fire hotspot burst</button>
  <pre id="hotspot-out">…</pre>
</section>

<section>
  <h2>MCP 2026-07-28 tool call</h2>
  <p>Exact <code>Mcp-Method</code>/<code>Mcp-Name</code> headers, schema
  validation, MRTR approval.</p>
  <label>Tool
    <select id="mcp-tool">
      <option value="math_eval">math_eval</option>
      <option value="doc_lookup">doc_lookup</option>
      <option value="approval_action">approval_action</option>
    </select>
  </label>
  <label>Arguments JSON <input id="mcp-args" value='{"expression": "2+3*4"}' size="42"></label>
  <button id="mcp-btn">Call tool</button>
  <button id="mcp-retry-btn">Retry with approval (MRTR)</button>
  <pre id="mcp-out">…</pre>
</section>

<script>
let sessionId = null, mrtrState = null;
async function post(path, payload) {
  const r = await fetch(path, {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(payload || {})});
  return r.json();
}
function show(id, obj) { document.getElementById(id).textContent = JSON.stringify(obj, null, 2); }

document.getElementById('turn-btn').onclick = async () => {
  const out = await post('/demo/session-turn', sessionId ? {session_id: sessionId} : {});
  sessionId = out.session_id;
  const st = document.getElementById('turn-status');
  st.textContent = out.cache_hit ? 'prefix-cache HIT' : 'prefix-cache miss';
  st.className = out.cache_hit ? 'hit' : 'miss';
  show('turn-out', out);
};
document.getElementById('hotspot-btn').onclick = async () => {
  show('hotspot-out', await post('/demo/hotspot', {turns: 100}));
};
async function mcpCall(payload) {
  const out = await post('/demo/mcp-call', payload);
  const result = (out.response || {}).result || {};
  if (result.resultType === 'input_required') mrtrState = result.requestState;
  show('mcp-out', out);
  return out;
}
document.getElementById('mcp-btn').onclick = async () => {
  let args = {};
  try { args = JSON.parse(document.getElementById('mcp-args').value || '{}'); }
  catch (e) { args = {}; }
  await mcpCall({tool: document.getElementById('mcp-tool').value, arguments: args});
};
document.getElementById('mcp-retry-btn').onclick = async () => {
  await mcpCall({tool: 'approval_action', arguments: {action: 'deploy'},
    input_responses: {confirm: {action: 'accept', content: {approved: true}}},
    request_state: mrtrState});
};
</script>
</body>
</html>
"""


def main() -> None:
    import uvicorn

    host = os.environ.get("DEMO_HOST", "127.0.0.1")
    port = int(os.environ.get("DEMO_PORT", "8080"))
    uvicorn.run(create_app(), host=host, port=port)


if __name__ == "__main__":
    main()
