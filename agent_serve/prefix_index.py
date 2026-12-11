"""Engine-aligned prefix index (RFC 002).

Per-instance radix tree over token-id sequences: longest-prefix lookup, LRU
eviction on a per-instance token budget, epoch (generation) invalidation.
Granularity is insert-aligned: the engine stores values at block boundaries,
this tree stores them wherever insert() ends, so block-boundary inserts get
block-atomic reuse and mid-segment ends are never reusable.

Source alignment (pinned vllm==0.20.2): default block size 16 is
CacheConfig.DEFAULT_BLOCK_SIZE (vllm/config/cache.py); the parent-chained
hash replicated in chain_block_hashes is
vllm/v1/core/kv_cache_utils.hash_block_tokens (539-566, tuple input 563-565,
seed handling lines 95-110).

OPEN CONTRADICTION vs the task brief: the brief said vLLM's default
reproducible hash is sha256_cbor; the pinned source says the opposite —
vllm/config/cache.py (v0.20.2 AND v0.13.0) defaults prefix_caching_hash_algo
to "sha256" (pickle), with sha256_cbor opt-in. Recorded as an open question
in rfc/002, not silently fixed; the contradiction pin in tests/test_apc_compat.py
fails loudly if a future vLLM flips the default.
"""

from __future__ import annotations

import hashlib
import os
import pickle
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, NewType, cast

BlockHash = NewType("BlockHash", bytes)

DEFAULT_BLOCK_SIZE = 16


def _sha256_pickle(obj: Any) -> BlockHash:
    # vllm.utils.hashing.sha256: pickle bytes vary across protocol versions,
    # which is exactly why the engine offers the cbor variant opt-in.
    proto = pickle.HIGHEST_PROTOCOL
    return BlockHash(hashlib.sha256(pickle.dumps(obj, protocol=proto)).digest())


def _sha256_cbor(obj: Any) -> BlockHash:
    # cbor2 is optional in the engine: import only when this algo is chosen.
    import cbor2

    return BlockHash(hashlib.sha256(cbor2.dumps(obj, canonical=True)).digest())


_HASH_FNS: dict[str, Callable[[Any], BlockHash]] = {
    "sha256": _sha256_pickle,
    "sha256_cbor": _sha256_cbor,
}

_NONE_HASH: bytes | None = None


def init_none_hash(algo: str = "sha256") -> None:
    # Mirror of kv_cache_utils.init_none_hash (v0.20.2, lines 95-110); the
    # random branch can't be asserted against, so identity tests set the seed.
    global _NONE_HASH
    seed = os.getenv("PYTHONHASHSEED")
    _NONE_HASH = os.urandom(32) if seed is None else _HASH_FNS[algo](seed)


def chain_block_hashes(
    token_ids: Sequence[int],
    *,
    block_size: int = DEFAULT_BLOCK_SIZE,
    algo: str = "sha256",
    first_parent: BlockHash | None = None,
    extra_keys: tuple[Any, ...] | None = None,
) -> tuple[BlockHash, ...]:
    """Replicates the engine's parent-chained hashing. Full blocks only
    (get_request_block_hasher semantics): a trailing partial block — the
    point where the engine's own reuse stops — contributes nothing.
    """
    if block_size <= 0:
        raise ValueError(f"block_size must be positive, got {block_size}")
    if algo not in _HASH_FNS:
        raise ValueError(f"unsupported algo {algo!r}; xxhash variants need the xxhash extra")
    hash_fn = _HASH_FNS[algo]
    if _NONE_HASH is None:
        init_none_hash(algo)
    none_hash = cast("bytes", _NONE_HASH)

    parent: BlockHash | None = first_parent
    chain: list[BlockHash] = []
    for i in range(len(token_ids) // block_size):
        block = tuple(token_ids[i * block_size : (i + 1) * block_size])
        # Engine line 560 is truthiness, not identity: None AND b"" get
        # replaced; later blocks always carry a real parent, so the
        # substitution can only fire at the root.
        if not parent:
            parent = BlockHash(none_hash)
        digest = hash_fn((parent, block, extra_keys))
        chain.append(digest)
        parent = digest
    return tuple(chain)


class _Node:
    __slots__ = ("span", "value", "key", "children", "parent")

    def __init__(self, span: tuple[int, ...], parent: _Node | None) -> None:
        self.span = span
        self.value: Any = None
        # Path label of the sequence ending here; splits move span tails,
        # never a path, so it can't drift — beats scanning the entries map.
        self.key: tuple[int, ...] | None = None
        self.children: dict[int, _Node] = {}
        self.parent = parent


@dataclass
class _Rec:
    recency: int
    generation: int
    node: _Node


class _State:
    __slots__ = ("root", "gen", "entries", "clock", "tokens")

    def __init__(self) -> None:
        self.root = _Node((), None)
        self.gen = 0
        self.entries: dict[tuple[int, ...], _Rec] = {}
        self.clock = 0
        self.tokens = 0


_MISS: Any = object()


@dataclass(frozen=True)
class PrefixIndexEntry:
    """Public view of one stored entry (frozen: callers can't mutate cache state)."""

    instance_id: str
    generation: int
    tokens: tuple[int, ...]
    value: Any


class PrefixIndex:
    """Radix prefix cache per instance, LRU-budgeted, epoch-invalidated. None
    return = miss, so None can't be stored (insert raises): a second public
    sentinel would just move the ambiguity to clients.
    """

    def __init__(self, block_size: int = DEFAULT_BLOCK_SIZE, token_budget: int = 10**6) -> None:
        if block_size <= 0:
            raise ValueError(f"block_size must be positive, got {block_size}")
        if token_budget < 0:
            raise ValueError(f"token_budget must be non-negative, got {token_budget}")
        self.block_size = block_size
        self.token_budget = token_budget
        self._states: dict[str, _State] = {}

    def insert(self, instance_id: str, generation: int, tokens: Sequence[int], value: Any) -> None:
        if value is None:
            raise ValueError("value None is the lookup miss sentinel; store another value")
        state = self._state(instance_id)
        if generation < state.gen:
            return  # refuse: a hit would resurrect data the bump declared gone
        seq = tuple(tokens)
        node = self._walk_insert(state, seq, value)
        state.clock += 1
        state.entries[seq] = _Rec(recency=state.clock, generation=generation, node=node)
        self._evict(state)

    def lookup(self, instance_id: str, generation: int, tokens: Sequence[int]) -> Any:
        state = self._states.get(instance_id)
        if state is None or generation < state.gen:
            return None
        found, node = self._walk_lookup(state.root, tuple(tokens))
        if found is _MISS:
            return None
        # A hit is itself a use: refresh recency or a hot prefix gets evicted
        # ahead of cold ones the LRU has never seen queried.
        if node.key is not None:
            rec = state.entries.get(node.key)
            if rec is not None:  # a hit is a use: keep hot prefixes ahead of cold ones
                state.clock += 1
                rec.recency = state.clock
        return found

    def bump(self, instance_id: str, generation: int) -> None:
        state = self._state(instance_id)
        if generation <= state.gen:
            return  # monotonic: a lower gen would reopen the closed window
        state.gen = generation
        for seq, rec in list(state.entries.items()):
            if rec.generation < generation:
                self._discard(state, seq)

    def entries(self, instance_id: str) -> list[PrefixIndexEntry]:
        state = self._states.get(instance_id)
        if state is None:
            return []
        return [
            PrefixIndexEntry(instance_id, rec.generation, seq, rec.node.value)
            for seq, rec in state.entries.items()
        ]

    def get_stats(self) -> dict[str, int]:
        # Traversal, not counters: splits move span lengths between nodes, so
        # running counters would need exactly this bookkeeping anyway.
        nodes = stored = 0
        for state in self._states.values():
            stack = [state.root]
            while stack:
                node = stack.pop()
                nodes += 1
                stored += len(node.span)
                stack.extend(node.children.values())
        return {"total_nodes": nodes, "stored_tokens": stored}

    def _state(self, instance_id: str) -> _State:
        state = self._states.get(instance_id)
        if state is None:
            state = _State()
            self._states[instance_id] = state
        return state

    def _walk_insert(self, state: _State, seq: tuple[int, ...], value: Any) -> _Node:
        node = state.root
        remaining = seq
        while True:
            if not remaining:
                node.value = value
                node.key = seq
                return node
            child = node.children.get(remaining[0])
            if child is None:
                leaf = _Node(tuple(remaining), parent=node)
                leaf.value = value
                leaf.key = seq
                node.children[remaining[0]] = leaf
                state.tokens += len(remaining)
                return leaf
            span = child.span
            limit = min(len(span), len(remaining))
            i = 0
            while i < limit and span[i] == remaining[i]:
                i += 1
            if i == len(span) and i == len(remaining):
                child.value = value
                child.key = seq
                return child
            if i == len(span):
                node = child
                remaining = remaining[i:]
                continue
            mid = _Node(span[:i], parent=node)
            child.span = span[i:]
            mid.children[child.span[0]] = child
            child.parent = mid
            node.children[span[0]] = mid
            if i == len(remaining):  # split accounting nets exactly zero
                mid.value = value
                mid.key = seq
                return mid
            node = mid
            remaining = remaining[i:]

    def _walk_lookup(self, root: _Node, seq: tuple[int, ...]) -> tuple[Any, _Node]:
        node = root
        remaining = seq
        best_value: Any = _MISS
        best_node = root
        if not seq:
            best_value = root.value
        while remaining:
            child = node.children.get(remaining[0])
            if child is None or len(remaining) < len(child.span):
                break
            if child.value is not None:
                best_value = child.value
                best_node = child
            remaining = remaining[len(child.span) :]
            node = child
        return best_value, best_node

    def _evict(self, state: _State) -> None:
        while state.tokens > self.token_budget and state.entries:
            victim = min(state.entries.items(), key=lambda kv: (kv[1].recency, kv[0]))[0]
            self._discard(state, victim)

    def _discard(self, state: _State, seq: tuple[int, ...]) -> None:
        rec = state.entries.pop(seq)
        node = rec.node
        node.value = None
        node.key = None
        while node.parent is not None and node.value is None and not node.children:
            parent = node.parent
            parent.children.pop(node.span[0])
            state.tokens -= len(node.span)
            node = parent
