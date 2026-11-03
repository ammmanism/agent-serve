# AGENTS.md — agent-serve

Thesis (open every README, PR body, and DM with it): **"miniserve is the
engine, agent-serve is the router — the router consumes first-party KV events
from my own engine, so cache truth is verified, not scraped."** Almost no
portfolio has both layers.

## Absolute rules

1. Measured claims only. Any QPS, latency, hit-rate, or dollar claim requires a
   committed artifact under `bench/data/` or `bench/baselines/`. A number
   without a CSV is a hallucination and must be deleted.
   `scripts/check_no_claims.py` fails CI when a file states a quantitative
   claim without citing an artifact. A gate that has never been seen failing is
   assumed broken — every gate gets a deliberate red run recorded in
   `docs/DEMO_LOG.md`.
2. `score()` is pure: no I/O, no globals, no hidden mutable state. Same inputs
   produce the same score on every run.
3. `sim` imports `agent_serve.score`. Duplicated scoring logic is a CI failure
   (`make drift-check`).
4. Correctness precedes performance. Token-level greedy parity against the
   reference backend is the gate everything downstream depends on.
5. TDD for core files: a core file changes only through a test that pins its
   behavior first. One core file per task; coupled cores (scheduler/blocks,
   engine/overlap) are never edited in the same pass.
6. Plan mode before implementation. State which files will and will not change,
   and show interfaces before edits.
7. Verification is evidence, not narrative: run `make verify`, paste the real
   output verbatim, then commit. Do not paraphrase test results.
8. Failure protocol: a red gate after 3 fix attempts means revert to the last
   green commit and re-plan. Never `--admin`, never patch forward through red.
9. Review replies, exactly three forms: `Fixed in <sha>`, `Won't do —
   <reason>`, `Question — <question>`.

## Universal PR protocol (every change obeys this)

```bash
git switch -c <type>/<scope>
make verify
git add -A && git commit -m "<type>(<scope>): <imperative, <=72 chars>"
git push -u origin HEAD
gh pr create --title "same as commit" --body-file .github/PULL_REQUEST_TEMPLATE.md
gh pr merge --auto --squash --delete-branch
git switch main && git pull
```

Branch protection is ruleset-as-code (`.github/rulesets/main.json`): required
PR, required checks (test, lint, typecheck, no-claims-without-artifact,
nano-parity, golden-compare, bench-regression), blocked force-push.

## Session discipline

One prompt = one session = one branch. Re-read the repo (repomix or a full
listing) before starting a new session so the plan reflects reality, not
memory.
