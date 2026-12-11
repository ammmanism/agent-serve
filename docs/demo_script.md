# 2-minute demo script — agent-serve

Screen-share script. Setup (before you share): `docker compose up -d`,
open <http://localhost:8080/demo>, and have the two figures from the
README ready to flash at the end. Total runtime: about two minutes.

## 0:00–0:20 — The problem and the stack

"Every turn of a multi-turn agent resends the whole conversation. If
that turn lands on a worker that doesn't hold the prefix in KV cache,
you pay full prefill again. agent-serve is the routing layer between
your gateway and your engine — llm-gateway on one side, miniserve on
the other — and it routes by prefix affinity with a bounded-load
escape hatch, speaks MCP 2026-07-28 to tools, and proves its numbers
with committed artifacts, not screenshots."

## 0:20–0:50 — Multi-turn stickiness (top panel)

Click **Send next turn** a few times. "Same session, same worker every
turn — that's the affinity pin. Turn one is a cache miss; watch the
indicator flip to a hit from turn two on, because the exact tokens this
worker cached are the prefix of the next prompt. Round-robin would
scatter these turns and pay full prefill most of the time."

## 0:50–1:20 — Hotspot burst (middle panel)

Click **Fire hotspot burst**. "One hundred turns, one shared system
prompt, held simultaneously. Pure hashing would pile this herd onto a
single worker. Bounded-load spillover caps each worker at the load
factor times average and walks the ring — you can see the distribution
spread instead of spiking, and every slot is released when the burst
ends. That's the difference between cache locality and a queueing
collapse."

## 1:20–1:50 — MCP tool calls with headers (bottom panel)

Pick `math_eval`, leave the arguments, click **Call tool**. "The
response shows the exact headers on the wire: `Mcp-Method: tools/call`,
`Mcp-Name: math_eval`, protocol version 2026-07-28 — gateways route and
authorize on those without parsing the body, and the server rejects
any header/body mismatch with error -32020. Try breaking the arguments
— schema validation stops the call before dispatch. Now pick
`approval_action`: the first call comes back `input_required` — that's
MRTR, multi-round-trip requests. Click **Retry with approval** and the
same call completes with the elicited confirmation attached."

## 1:50–2:00 — The Pareto close

Show `assets/cost_vs_quality_pareto.png` (or the README results).
"One thousand seeded episodes, five policies, same traffic. The
agent-serve point sits on the frontier: dramatically cheaper than
always-frontier with most of its quality, and the error bars are
bootstrap confidence intervals — the tradeoff is quantified, not
hand-waved. Every number on this slide regenerates from a committed
CSV with one command. Questions?"
