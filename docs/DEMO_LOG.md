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

### @gpu: engine hash-chain identity — PENDING user Colab run

`tests/test_apc_compat.py` (`-m gpu`: algos {sha256, sha256_cbor} x block
sizes {16, 32}, plus the default-hash-algo contradiction pin) needs the
installed pinned vLLM. No local vLLM/GPU exists by design; the run script is
`colab/test_apc_compat.ipynb`. Its paste-back output will be appended below
verbatim once the user executes it. Until then this gate is NOT claimed
green.

**Local (CPU, `not gpu`) half of the same file, verbatim:**

```
tests/test_apc_compat.py::test_replica_chain_is_deterministic_under_seed PASSED
tests/test_apc_compat.py::test_replica_chain_parent_links_and_first_parent_injection PASSED
tests/test_apc_compat.py::test_replica_chain_ignores_trailing_partial_block PASSED
tests/test_apc_compat.py::test_replica_chain_uses_sha256_pickle_formula PASSED
4 passed, 5 deselected in 0.84s
```
