# Postmortem 001 — Hotspot spillover and loop hardening (chaos exercise)

- Status: Closed — hardening landed with the chaos suite
- Scope: fault-injection exercise against the agent serving path
  (MCP router, prefix-affinity routing, telemetry) —
  `tests/chaos/test_agent_chaos.py`
- Date: 2026-12-11

## Summary

A five-scenario chaos exercise against the serving path (MCP client +
tool router, prefix-affinity ring, demo MCP server) surfaced five
failure modes. Three were already handled correctly by design and are
now regression-pinned; one produced a real defect (malformed upstream
JSON escaping as a raw decode error) that we fixed; one produced a
specification correction to our own test bound (admission semantics of
the bounded-load ceiling). No production incident is being described —
this documents what the exercise caught before it could become one.
Artifact convention: benchmark artifacts live under `bench/data/` or
`bench/baselines/`; referenced simulation artifacts below follow their
own PRs' paths.

## Failure modes found and hardened

### 1. MCP upstream hangs and 503 storm
A tool server that hangs past the client timeout, or answers 503,
must fail the turn cleanly — never strand the agent session or leak
asyncio tasks. Verified: per-tool timeouts bound the wait
(`ToolTimeoutError`), HTTP 503 surfaces as a typed `McpHttpError` with
status intact, the same session succeeds immediately once the upstream
recovers, and no tasks remain pending afterward.
Regression: `test_mcp_timeout_then_503_storm_recovers_cleanly`.

### 2. Sticky worker crashes mid-session
A worker holding a session's warm prefix flipping to `UNHEALTHY`
between turns 3 and 4 must remap the session to a healthy replica
without crashing the session. Verified: pins to unhealthy workers are
dropped, the next turn lands on a healthy worker, counters return to
zero. (Graceful `DRAINING` intentionally keeps existing pins — different
test, different contract.)
Regression: `test_worker_crash_mid_session_remaps_without_crashing_session`.

### 3. Hotspot thundering herd on one prefix hash
One hundred concurrent turns sharing one system-prompt prefix must
spill over instead of herding onto the ring primary, and every
in-flight slot must be released on completion. Verified: multiple
workers serve the herd, primary share stays well under the whole herd,
primary load respects the bounded-load admission ceiling (bound
`ceil(1.25 * total / workers)`, with the admitted request itself
counted — the exercise corrected our initial off-by-one assertion
here), and all counters return to zero.
Regression: `test_hotspot_thundering_herd_spills_and_releases_all_slots`.

### 4. Runaway identical tool-call loop
A model re-emitting the identical `tools/call` forever must be stopped
by the loop breaker at the configured threshold — cleanly, without
dispatching further calls — and the trip must be observable.
Verified: dispatch stops at the threshold, and the trip increments
`agentserve_loop_breaker_trips_total` (new in this PR's telemetry).
Regression: `test_runaway_loop_breaker_trips_and_increments_metric`.

### 5. Malformed responses and header spoofing
Invalid request shapes, a spoofed `Mcp-Name` header disagreeing with
the body, a disallowed `Origin`, non-JSON upstream bodies, and
upstream `-32020` error payloads must all fail with the specified
typed errors (400 / `-32020`, 403) and zero unhandled exception types.
One real defect found: a non-JSON 200 response escaped the MCP client
as a raw `JSONDecodeError`. Fixed in `fix(mcp): map malformed JSON
responses to protocol errors` — clients now receive
`McpProtocolError(-32700)` and can apply one recovery policy.
Regression: `test_malformed_and_spoofed_mcp_traffic_fails_cleanly`.

## Detection improvements shipped with this PR

- GenAI tracing (`src/agent_serve/telemetry/tracing.py`): nested
  episode → router-decision → MCP-tool-call spans, privacy-first
  (content captured only under explicit `OTEL_CAPTURE_CONTENT=true`),
  unit-pinned in `tests/test_telemetry.py`.
- Prometheus counters/histograms (`src/agent_serve/telemetry/metrics.py`):
  affinity outcomes, spillover events, MCP latency/errors, loop-breaker
  trips, estimated cost saved — so the failure modes above page a human
  instead of surprising one.

## Lessons

- Typed errors at every boundary are what make recovery policy possible;
  one untyped leak (finding 5) breaks the whole contract.
- Bounds need admission-semantics tests: "load ≤ bound" and "load after
  admission ≤ bound" differ by exactly the herd's first impression.
- Chaos scenarios belong in CI next to the happy-path suite, or the
  hardening decays silently. `make chaos` now runs this suite plus the
  property suites.

## Action items

- [x] Malformed-JSON client fix + regression test (finding 5)
- [x] Loop-breaker metric wired and asserted (finding 4)
- [x] Herd bound semantics documented in test and ADR 002
- [ ] Follow-up (separate PRs): MCP `requestState` integrity protection
      in the demo server; chaos coverage for queueing overload and
      prefix-index epoch invalidation under worker churn
