# ADR 001 — Stateless MCP 2026-07-28 header routing over stateful sessions

- Status: Accepted (implemented in PR #22, `src/agent_serve/mcp/`)
- Date: 2026-12-11

## Context

agent-serve is a router: it sits between agents/models and tool servers
and must attribute, authorize, and cache tool traffic without becoming
stateful itself. The previous MCP transport era (2025-03-26 through
2025-11-25) assumed protocol-level sessions: an `initialize` handshake,
session ids minted per connection, a server-to-client SSE stream, and
resumable streams. Session state pins clients to server instances,
complicates load balancing (any instance must hold the session), and
makes gateways blind: routing metadata lives only inside request bodies.

## Decision

Adopt the MCP 2026-07-28 Streamable HTTP transport exactly as specified
(https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http):

1. **Stateless requests.** Every JSON-RPC message is an independent POST
   to `/mcp`. No `initialize` handshake, no `Mcp-Session-Id`, no GET
   stream. Any instance can serve any request; retries and MRTR
   continuations are self-contained.
2. **Header routing.** Each POST mirrors body fields into headers so
   intermediaries route and authorize without parsing bodies:
   `MCP-Protocol-Version` (must match `params._meta` protocol version),
   `Mcp-Method` (the JSON-RPC method), and `Mcp-Name` (`params.name` for
   tools/call and prompts/get, `params.uri` for resources/read), with
   Base64-sentinel encoding for values that are not plain-ASCII safe.
3. **Discovery first.** `server/discover` advertises supported versions,
   capabilities, and server identity before any other call; version
   mismatch returns an explicit unsupported-version error.
4. **Cacheable list metadata.** `server/discover` and `tools/list`
   return `ttlMs` and `cacheScope`; the client caches within that TTL
   (bounded LRU) and refetches after expiry or manual invalidation,
   instead of re-listing tools per turn or caching forever.
5. **MRTR instead of server-initiated requests.** Additional input is
   requested via `resultType: "input_required"` payloads
   (`inputRequests` + opaque `requestState`); the client retries the
   original request with `inputResponses` and a fresh JSON-RPC id.
6. **Server validation.** Header/body mismatch or a missing required
   header is HTTP 400 with JSON-RPC code `-32020` (`HeaderMismatch`);
   invalid `Origin` is HTTP 403; local servers bind loopback by default.
   Unknown methods return 404 with `-32601`.

## Consequences

- Positive: load balancing and authorization work on headers alone;
  servers scale horizontally with no session affinity; tool lists are
  cached safely under server-advertised TTLs; spoofed header/body
  mismatches fail closed before dispatch.
- Positive: MRTR keeps approval/elicitation flows stateless, which is
  what the `approval_action` demo tool exercises end to end.
- Costs/consequences: clients must construct headers faithfully
  (including encoding) on every request; servers must validate parity on
  every request; `requestState` integrity is the server's problem (demo
  code leaves it unsigned and says so); older session-based servers
  require explicit legacy fallback, which we do not implement — modern
  errors (`-32020`, unsupported version) must not be mistaken for
  legacy-server signals.
- The schema/allowlist/loop protections in `src/agent_serve/mcp/router.py`
  are defense in depth on top of this transport decision, not a
  substitute for it.

## Alternatives considered

- **Stateful HTTP+SSE (2024-11-05, deprecated) / 2025 session-based
  Streamable HTTP:** shared-nothing routing is impossible without sticky
  sessions; gateways cannot see intent; rejected.
- **stdio transport:** fine for local subprocess tools, unusable for a
  routed multi-tenant deployment; out of scope here.
- **Body-only routing (ignore headers):** violates the 2026-07-28
  server-validation requirements and forfeits header-based policy;
  rejected.

## Evidence

- Implementation: `src/agent_serve/mcp/registry.py` (client),
  `src/agent_serve/mcp/router.py` (guards), `examples/demo_mcp_server.py`
  (reference server).
- Tests: `tests/test_mcp_2026.py` (headers, TTL caching/expiry, MRTR,
  `-32020`, Origin 403, SSE parsing) and chaos scenario 5 in
  `tests/chaos/test_agent_chaos.py`.
- Spec: https://modelcontextprotocol.io/specification/2026-07-28/server/discover
  and https://modelcontextprotocol.io/specification/2026-07-28/basic/patterns/mrtr
