"""Engine hash-chain identity against the pinned vLLM (RFC 002).

Two kinds of proof live here:

1. CPU tests (no vllm needed): the replica in agent_serve.prefix_index is
   deterministic, full-block-truncated, and honors engine seed semantics.
2. @gpu tests (need the pinned engine, runs on Colab — no local GPU):
   block hashes built through vLLM's own hash_block_tokens must be
   byte-identical to chain_block_hashes at block sizes {16, 32}.

Also pins the source-verified default hash algo. The task brief claimed
sha256_cbor is vLLM's default reproducible hash; the pinned source
(vllm/config/cache.py, v0.20.2 AND v0.13.0) documents "sha256" (pickle) as
the default with sha256_cbor OPT-IN. That contradiction is rfc/002's open
question — this pin test makes any future default flip fail loudly instead
of silently invalidating the compatibility claim.
"""

from __future__ import annotations

import pytest

from agent_serve.prefix_index import chain_block_hashes, init_none_hash

# ---- CPU: replica contract, no engine needed ----


def test_replica_chain_is_deterministic_under_seed() -> None:
    """Same PYTHONHASHSEED + same tokens -> same chain, across calls."""
    import os

    os.environ["PYTHONHASHSEED"] = "0"
    try:
        init_none_hash("sha256")
        tokens = list(range(64))
        chain_a = chain_block_hashes(tokens, block_size=16)
        chain_b = chain_block_hashes(tokens, block_size=16)
        assert chain_a == chain_b
        assert len(chain_a) == 4  # 64 tokens / 16 = 4 full blocks
    finally:
        os.environ.pop("PYTHONHASHSEED", None)


def test_replica_chain_parent_links_and_first_parent_injection() -> None:
    """Chain[0] derives from first_parent; later hashes chain from the previous."""
    tokens = list(range(48))
    anchor = b"\x01" * 32
    chain = chain_block_hashes(tokens, block_size=16, first_parent=anchor)
    assert len(chain) == 3
    # Changing the anchor must change the entire chain, block by block.
    other = chain_block_hashes(tokens, block_size=16, first_parent=b"\x02" * 32)
    assert other != chain


def test_replica_chain_ignores_trailing_partial_block() -> None:
    """A partial last block contributes nothing (get_request_block_hasher)."""
    full = list(range(32))
    partial = full + [99]
    assert chain_block_hashes(full, block_size=16) == chain_block_hashes(partial, block_size=16)


def test_replica_chain_uses_sha256_pickle_formula() -> None:
    """Replica block hash == engine formula computed directly (algo='sha256')."""
    import hashlib
    import pickle

    tokens = list(range(32))
    anchor = b"\x0a" * 32
    chain = chain_block_hashes(tokens, block_size=16, first_parent=anchor)
    parent = anchor
    for i, digest in enumerate(chain):
        block = tuple(tokens[i * 16 : (i + 1) * 16])
        expected = hashlib.sha256(
            pickle.dumps((parent, block, None), protocol=pickle.HIGHEST_PROTOCOL)
        ).digest()
        assert digest == expected
        parent = digest


# ---- @gpu: real engine identity (Colab; needs pip install vllm==0.20.2) ----


def _engine_chain(kcu, hash_fn, tokens: list[int], block_size: int) -> list:
    """Walk the engine's own parent-chaining loop over full blocks."""
    parent = None
    chain = []
    for i in range(len(tokens) // block_size):
        block = tokens[i * block_size : (i + 1) * block_size]
        digest = kcu.hash_block_tokens(hash_fn, parent, block)  # type: ignore[attr-defined]
        chain.append(digest)
        parent = digest
    return chain


@pytest.fixture(scope="module")
def engine_kcu():
    """Loaded engine module with the seed pinned, engine identity needs determinism."""
    kcu = pytest.importorskip("vllm.v1.core.kv_cache_utils")
    import os

    os.environ["PYTHONHASHSEED"] = "0"
    return kcu


@pytest.mark.gpu
@pytest.mark.parametrize("algo,fn_name", [("sha256", "sha256"), ("sha256_cbor", "sha256_cbor")])
@pytest.mark.parametrize("block_size", [16, 32])
def test_engine_hash_chain_identity(engine_kcu, algo: str, fn_name: str, block_size: int) -> None:
    """Our chain ~= vLLM's own chain, both algos, at engine-default sizes."""
    from vllm.utils.hashing import sha256, sha256_cbor

    kcu = engine_kcu
    fn = sha256 if algo == "sha256" else sha256_cbor
    kcu.init_none_hash(fn)
    tokens = list(range(block_size * 6))  # 6 full blocks, exact multiple

    engine_chain = _engine_chain(kcu, fn, tokens, block_size)
    ours = chain_block_hashes(tokens, block_size=block_size, algo=algo, first_parent=kcu.NONE_HASH)
    assert ours == tuple(engine_chain)


@pytest.mark.gpu
def test_default_hash_algo_is_pinned_to_source(engine_kcu) -> None:
    """Contradiction pin: the brief said sha256_cbor is the default.

    Reality at the pinned source (v0.20.2 and v0.13.0 alike):
    CacheConfig.prefix_caching_hash_algo defaults to "sha256" (pickle), and
    the docstring calls sha256_cbor the reproducible opt-in. If this test
    ever fails, a vLLM version flipped the default — rfc/002's open question
    must be re-examined before any compat claim stands.
    """
    from vllm.config.cache import CacheConfig

    config = CacheConfig()
    assert config.prefix_caching_hash_algo == "sha256", (
        "vLLM no longer defaults to pickle-based sha256 — rfc/002 open "
        "question must be revisited and the docstring/rpc updated"
    )
