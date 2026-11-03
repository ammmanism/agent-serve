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

## Prefix-index gates (RFC 002, branch feat/prefix-index-engine-aligned)

### Red run — contract tests committed before implementation

Contract tests committed first (`dca5e14`, hard import, no try/except
fallback in the test file). First red is the local repo-venv run (`1 error
in 8.79s` under pytest 9.2.0/Python 3.11.15); re-verified verbatim from the
same commit in a throwaway worktree:

```
ERROR collecting tests/test_prefix_index.py _________________
ImportError while importing test module '...\tests\test_prefix_index.py'.
Hint: make sure your test modules/packages have valid Python names.
tests\test_prefix_index.py:20: in <module>
    from agent_serve.prefix_index import PrefixIndex, PrefixIndexEntry
E   ModuleNotFoundError: No module named 'agent_serve.prefix_index'
=========================== short test summary info ===========================
ERROR tests/test_prefix_index.py
```

### Engine pin resolution (Windows host) — recorded, then moved to Colab

Repo rule: heavy compute stays off the laptop. The resolution evidence,
before that rule sent the @gpu half to Colab:

```
$ uv pip install "vllm==0.32.0"
  × No solution found when resolving dependencies:
  ╰─▶ Because nccl-extensions==0.1.0 has no wheels with a matching platform
      tag (e.g., `win_amd64`) and only nccl-extensions==0.1.0 is available,
      we can conclude that nccl-extensions==0.1.0 cannot be used.
      And because flashinfer-python==0.7.0.post1 depends
      on nccl-extensions==0.1.0, we can conclude that
      flashinfer-python==0.7.0.post1 cannot be used.
      And because vllm==0.32.0 depends on flashinfer-python==0.7.0.post1 and
      you require vllm==0.32.0, we can conclude that your requirements are
      unsatisfiable.
hint: Wheels are available for `nccl-extensions` (v0.1.0) on the following platforms:
      `manylinux_2_24_aarch64`, `manylinux_2_24_x86_64`, `manylinux_2_28_aarch64`,
      `manylinux_2_28_x86_64`
```

The unversioned `uv pip install vllm --dry-run` resolves `vllm==0.20.2` on
Windows (the latest Windows-viable line); its sdist build pulls multi-GB
torch/flashinfer downloads, and that install was killed mid-flight per the
Colab-only directive. The pin is documented as
`[project.optional-dependencies].apc = ["vllm==0.20.2"]`.

### @gpu: engine hash-chain identity — GREEN (user-run Colab, logged below)

`tests/test_apc_compat.py -m gpu` needs the installed pinned vLLM. No local
vLLM/GPU exists by design (see the resolution record above), so the gate ran
on Google Colab per the repo's heavy-compute rule, against the engine pin
`vllm==0.20.2` installed per the notebook instructions
(`colab/test_apc_compat.ipynb`; Python 3.13.16 / Linux as the pytest header
reports). Local CPU half (`-m "not gpu"`) had already passed pre-merge: 4
passed, 5 deselected, quoted verbatim in the PR #6 body. Output pasted
verbatim by the operator on 2026-11-03 — the
"NOT claimed green" stance above is retired by this artifact:

```
============================= test session starts ==============================
platform linux -- Python 3.13.16, pytest-8.4.2, pluggy-1.7.0 -- /usr/bin/python3
cachedir: .pytest_cache
rootdir: /content/agent-serve
configfile: pyproject.toml
plugins: typeguard-4.6.0, anyio-4.15.1, platformdirs-4.14.0, langsmith-0.14.15
collecting ... collected 9 items

tests/test_apc_compat.py::test_replica_chain_is_deterministic_under_seed PASSED [ 11%]
tests/test_apc_compat.py::test_replica_chain_parent_links_and_first_parent_injection PASSED [ 22%]
tests/test_apc_compat.py::test_replica_chain_ignores_trailing_partial_block PASSED [ 33%]
tests/test_apc_compat.py::test_replica_chain_uses_sha256_pickle_formula PASSED [ 44%]
tests/test_apc_compat.py::test_engine_hash_chain_identity[16-sha256-sha256] PASSED [ 55%]
tests/test_apc_compat.py::test_engine_hash_chain_identity[16-sha256_cbor-sha256_cbor] PASSED [ 66%]
tests/test_apc_compat.py::test_engine_hash_chain_identity[32-sha256-sha256] PASSED [ 77%]
tests/test_apc_compat.py::test_engine_hash_chain_identity[32-sha256_cbor-sha256_cbor] PASSED [ 88%]
tests/test_apc_compat.py::test_default_hash_algo_is_pinned_to_source PASSED [100%]

============================== 9 passed in 20.41s ==============================
```

Gate verdict: agent-side `chain_block_hashes` is byte-identical to the
engine's own `hash_block_tokens` parent chain at block sizes 16 and 32 under
both `sha256` (pickle) and `sha256_cbor`, and the source-verified default
hash algo (`"sha256"`) held on the installed pinned engine — rfc/002 §5's
open question stands unanswered by the engine, as recorded.
