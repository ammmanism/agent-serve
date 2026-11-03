# Gate self-test log

Rule (AGENTS.md rule 1): a gate that has never been seen failing is assumed
broken. Every enforced gate gets a deliberate red run; the run's link and
verdict are recorded here once per gate.

| date | gate | proof |
| ---- | ---- | ----- |
| 2026-11-03 | no-claims-without-artifact (self-test commit c9ded2a) | job failed exactly on the unbacked claim — run https://github.com/ammmanism/agent-serve/actions/runs/41587979272/job/125757820029 |

Local reproduction output (commit c9ded2a):

```
no-claims-without-artifact: claims citing no bench/ artifact:
  README.md:11: The router achieves 99% improvement in p99 latency and serves 1200 qps dry-run.
```

Side finding from the same red run: the `test` job also fired (on `.opencode/agents`
asserted by the layout test but never committed) — fixed on this PR rather than
excluded silently, i.e. no check was weakened to get green.

| 2026-11-03 | nano-parity line budgets (scripts/nano_budgets.py single source) | local red run, deliberate |

Local reproduction (this branch, before final commits):

```
== green first ==
nano/nano_queue_externality.py: 57 lines (max 120)
nano/nano_router.py: 198 lines (max 200)
== blow the budget deliberately (56 -> 126) ==
RED FIRES: line budget blown: nano/nano_queue_externality.py has 127 lines (max 120)
```

Exit code 7 after the deliberate append; file restored byte-exactly afterwards
(freeze gate + demo re-run green). The recipe also fails closed (`wc -l` and
`nano_budgets.py` failures abort the loop) per the adversary review's MAJOR 8.
