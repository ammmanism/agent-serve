# RFC 002 — Engine-aligned prefix index

Status: implemented (this RFC describes the design as merged).
Branch: `feat/prefix-index-engine-aligned`. Engine pin: `vllm==0.20.2`
(pyproject `[project.optional-dependencies].apc`).

## 1. Why a radix tree over a flat hash-index

Agent contexts for a given task overlap hard: five sessions of the same
workflow share their system prompt, tool schemas, and early history, then
diverge in the tail. A flat hash-index stores that shared head N times — once
per session — so the per-instance token budget is spent on redundancy instead
of coverage. The radix tree shares the head structurally: one node owns the
common span, values attach only where an insert ends, and evicting one
session's tail prunes only the nodes no other session needs. `test_overlapping_prefixes_share_radix_nodes`
pins the accounting: two 11-token inserts with an 8-token shared head occupy
14 stored tokens, not 22.

The cost of sharing is block-atomic reuse discipline: a value applies only
where a lookup fully consumes the node's span (`test_block_boundary_alignment`
misses at block_size−1 and hits at block_size+1). A flat index could answer a
mid-span query a radix cannot without splitting; we choose the miss, because
the engine's own reuse model stops at block boundaries (see `get_request_block_hasher`
full-blocks-only semantics below). Answering with data the engine never
materialized would be the *lie this task exists to prevent*.

## 2. Why epoch counters over TTL

TTL invalidation hides the bug it is supposed to prevent: a stale entry lives
until its timer expires, and the failure shows up as an old answer being
served — async, delayed, and indistinguishable from a cache design that
"mostly works". Epoch failure is synchronous and immediate: `bump(inst, gen)`
raises the epoch and every entry with `generation < gen` is discarded on the
spot; an insert at a stale generation is refused on the spot. The off-by-one
catcher, `test_epoch_invalidation_off_by_one_edge_case` (bump to 5 → insert at
4 must miss, at 5 must hit), fails the instant any comparison uses `<=` or
`<` in the wrong place. A TTL would let that bug ship silently for the timer
duration, per entry.

Engine mapping: vLLM's APC keys are content-derived hashes chained from
parent blocks — they have no time dimension at all. Epoch counters are the
agent-side counterpart of the engine's own eviction-discard discipline made
explicit in our API, without inventing a clock the engine doesn't own.

## 3. Exact vLLM source citation (pinned tag v0.20.2)

Cited from the installed/pinned source tree at tag `v0.20.2`:

- `vllm/v1/core/kv_cache_utils.py`
  - line 18: `from vllm.utils.hashing import sha256_cbor, xxhash_cbor`
  - line 40: `BlockHash = NewType("BlockHash", bytes)`
  - lines 83–91: `NONE_HASH: BlockHash` — "The hash seed for the first block
    of any prefix block sequence", initialized globally.
  - lines 95–110: `init_none_hash(hash_fn)` — seeds `NONE_HASH` from
    `PYTHONHASHSEED` when set, otherwise `os.urandom(32)`; the random branch
    can never be asserted against, so any identity test must set the seed
    first (the engine's own regression suites follow the same rule).
  - lines 539–566: `hash_block_tokens` — the parent-chained hash:
    `if not parent_block_hash: parent_block_hash = NONE_HASH` (lines 560–561,
    *truthiness*, not identity), then
    `hash_function((parent_block_hash, tuple(curr_block_token_ids), extra_keys))`
    (lines 563–565).
  - line 635+: `get_request_block_hasher` — chaining via
    `request.block_hashes[-1]`, full blocks only.
- `vllm/config/cache.py`
  - `CacheConfig.DEFAULT_BLOCK_SIZE: ClassVar[int] = 16` — our block-size
    default and both contract-test sizes' base.
  - `prefix_caching_hash_algo: PrefixCachingHashAlgo = "sha256"` — see §5.
- `vllm/utils/hashing.py`
  - `sha256()`: `pickle.dumps(input, protocol=HIGHEST)` → `hashlib.sha256`.
  - `sha256_cbor()`: `cbor2.dumps(input, canonical=True)` → `hashlib.sha256`;
    canonical CBOR is what makes it reproducible across Python/NumPy versions.

The identity proof is `tests/test_apc_compat.py::test_engine_hash_chain_identity`:
block hashes built through the engine's own `hash_block_tokens` loop and
through `agent_serve.prefix_index.chain_block_hashes` are asserted
byte-identical, both algos, block sizes {16, 32}, with `first_parent` = the
engine's `NONE_HASH` injected so the seed state is explicit rather than
ambient.

## 4. Semantics chosen at the boundary (and why)

- Values attach only at insert terminals. Lookup returns the deepest
  ancestor-with-value whose span the query fully consumes. A mid-segment end
  contributes nothing (block-atomic reuse, §1).
- Empty-sequence entry lives at the root; the root only counts for an empty
  query (`test_empty_sequence_handled` pins that it cannot leak into
  non-empty lookups).
- LRU operates on entries with a per-instance recency clock; eviction pops
  the least-recently-used entry (refs refreshed on lookup hits —
  `test_lru_eviction_respects_token_budget` second half pins the refresh),
  strips the value, and prunes childless valueless nodes upward.
- `get_stats` counts by traversal, not counters (splits move span lengths
  between nodes; counters would need the same bookkeeping the traversal
  gives for free).

## 5. Open question — the brief's hash-algo claim contradicts the pinned source

The task brief stated: *vLLM's default reproducible hash is sha256_cbor (not
plain sha256)* and asked the docstring to explain why cbor serialization makes
the hash reproducible across Python/NumPy versions. The pinned source says the
opposite, in both checked versions (`vllm/config/cache.py`, v0.20.2 and v0.13.0):

> `- "sha256" uses Pickle ... This is the current default`
> `- "sha256_cbor" provides a reproducible, cross-language compatible hash`
> (docstring excerpt; the field default is `prefix_caching_hash_algo: ... = "sha256"`)

So `sha256_cbor` is the reproducible *opt-in*, and pickle-`"sha256"` is the
current default. `vllm/utils/hashing.py` confirms the mechanism: canonical
CBOR is version-stable; pickle bytes depend on the pickle protocol.

Per the brief's own rule — *"do not fix prefix_index.py to match your
assumption; write the contradiction into the RFC"* — the implementation
follows the source: `chain_block_hashes` defaults to `algo="sha256"` and
replicates both formulas. The contradiction pin
(`test_default_hash_algo_is_pinned_to_source`) asserts
`CacheConfig().prefix_caching_hash_algo == "sha256"`; if a future vLLM
flips the default, that test fails and this section must be re-examined
before any compatibility claim stands.

Open items:

1. Does any deployment-reachable path default to `_CBOR_HASH_FUNCTIONS`, or
   is cbor reachable only via explicit config? (Source-reading so far says
   opt-in only; engine CI of the *pinned* version is the ground truth.)
2. `xxhash`/`xxhash_cbor` literals exist in the engine's algo union. We do
   not replicate them (module raises); nothing in our call sites selects
   them, but if a caller-driven config ever could, replication belongs here
   before the index is trusted against it.

## 6. Honest limits

- The @gpu gate runs on Colab against the pin (repo rule: heavy compute off
  the laptop; the 0.3x vllm line has no win_amd64 wheels via
  `nccl-extensions`, and even 0.20.2's local build is multi-GB). The
  notebook is `colab/test_apc_compat.ipynb`; its output lands verbatim in
  `docs/DEMO_LOG.md`.
- Radix granularity is insert-aligned, not hard-blocked: the tree stores
  values wherever `insert()` ends. The engine's callers insert at block
  boundaries, which is what gives block-atomic reuse in practice. If a call
  site ever inserts mid-block, the index will store mid-block tokens —
  honest storage of a dishonest call, and the type system/local tests won't
  save you; the boundary stays an API contract between router and engine.
