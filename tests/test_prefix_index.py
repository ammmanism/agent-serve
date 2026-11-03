"""Tests for the engine-aligned prefix index (RFC 002).

Contract environments: this file is the red-first artifact — these tests
existed and failed (hard ImportError, no skip) before agent_serve/
prefix_index.py did. Semantics chosen to match the engine's reuse model:

- Longest-prefix match: the deepest STORED entry whose depth the query's
  walk fully covers. A node's value is returned only when the walk consumes
  its entire span; ending mid-segment contributes nothing (block-atomic
  reuse, like vLLM APC, but with mid-block radix sharing — see rfc/002).
- Epoch invalidation: bump(instance, gen) discards strictly-older entries;
  generation < current_gen is a miss on insert AND lookup. The off-by-one
  case (bump to 5, insert/Lookup at 4 must miss; at 5 must hit) is pinned.
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from agent_serve.prefix_index import PrefixIndex, PrefixIndexEntry

# ---- Helpers ----


def _tokens(text: str) -> list[int]:
    """Simple deterministic tokenizer for tests."""
    return [ord(c) for c in text]


# ---- Test 1: Longest-prefix match at block sizes 16 and 32 ----


@pytest.mark.parametrize("block_size", [16, 32])
def test_longest_prefix_match(block_size: int) -> None:
    """Longest-prefix match on token-id sequences at both block sizes."""
    index = PrefixIndex(block_size=block_size, token_budget=10000)
    instance_id = "inst-1"

    # Insert a 25-token sequence
    full_seq = _tokens("the quick brown fox jumps")
    index.insert(instance_id, 1, full_seq, "value-full")

    # Insert a prefix of it (9 tokens)
    prefix_seq = _tokens("the quick")
    index.insert(instance_id, 1, prefix_seq, "value-prefix")

    # Lookup the full sequence should find the full match
    result = index.lookup(instance_id, 1, full_seq)
    assert result == "value-full"

    # Lookup a longer sequence that has the full as prefix
    longer = _tokens("the quick brown fox jumps over the lazy dog")
    result = index.lookup(instance_id, 1, longer)
    assert result == "value-full"

    # Lookup the prefix sequence should find the prefix match
    result = index.lookup(instance_id, 1, prefix_seq)
    assert result == "value-prefix"

    # Lookup unrelated should miss
    result = index.lookup(instance_id, 1, _tokens("completely different"))
    assert result is None


def test_default_block_size_is_16() -> None:
    """Block size 16 by default — matches vLLM APC's default."""
    index = PrefixIndex(token_budget=10000)
    assert index.block_size == 16


# ---- Test 2: Overlapping prefixes share radix nodes ----


def test_overlapping_prefixes_share_radix_nodes() -> None:
    """'the cat ' must be ONE shared node, not two copies.

    Structural proof: stored-token accounting. Two 11-token inserts share 8
    tokens; a flat index stores 22 tokens, the radix stores 14. The shared
    mid-sequence prefix carries NO value (nothing was inserted ending
    there), so its lookup misses — sharing is structural, not a value hit.
    """
    index = PrefixIndex(block_size=16, token_budget=10000)
    instance_id = "inst-1"

    seq1 = _tokens("the cat sat")
    seq2 = _tokens("the cat ran")

    index.insert(instance_id, 1, seq1, "value-sat")
    index.insert(instance_id, 1, seq2, "value-ran")

    # Both full sequences find their own values
    assert index.lookup(instance_id, 1, seq1) == "value-sat"
    assert index.lookup(instance_id, 1, seq2) == "value-ran"

    # The 8-token shared region never got a value: real miss, not stale.
    assert index.lookup(instance_id, 1, _tokens("the cat ")) is None

    stats = index.get_stats()
    assert stats["stored_tokens"] == 14  # 22 flat - 8 shared
    assert stats["total_nodes"] < stats["stored_tokens"] or stats["total_nodes"] == 1


# ---- Test 3: LRU eviction with token budget ----


def test_lru_eviction_respects_token_budget() -> None:
    """When token budget exceeded, LRU entries evicted; miss, not stale hit."""
    # Small budget to force eviction
    index = PrefixIndex(block_size=16, token_budget=50)
    instance_id = "inst-1"

    seq_a = _tokens("a" * 16)
    seq_b = _tokens("b" * 16)
    seq_c = _tokens("c" * 16)

    index.insert(instance_id, 1, seq_a, "value-a")
    index.insert(instance_id, 1, seq_b, "value-b")
    index.insert(instance_id, 1, seq_c, "value-c")
    # 48 of 50 tokens used

    seq_d = _tokens("d" * 16)
    index.insert(instance_id, 1, seq_d, "value-d")
    # Would be 64 — seq_a (LRU) evicted to fit

    assert index.lookup(instance_id, 1, seq_a) is None  # Miss, not stale hit
    assert index.lookup(instance_id, 1, seq_b) == "value-b"
    assert index.lookup(instance_id, 1, seq_c) == "value-c"
    assert index.lookup(instance_id, 1, seq_d) == "value-d"

    # Access seq_b: it is now the most recently used
    index.lookup(instance_id, 1, seq_b)

    seq_e = _tokens("e" * 16)
    index.insert(instance_id, 1, seq_e, "value-e")

    # seq_c is the LRU entry now; seq_b was refreshed so it survives
    assert index.lookup(instance_id, 1, seq_c) is None
    assert index.lookup(instance_id, 1, seq_b) == "value-b"
    assert index.lookup(instance_id, 1, seq_d) == "value-d"
    assert index.lookup(instance_id, 1, seq_e) == "value-e"


# ---- Test 4: Epoch invalidation with off-by-one catch ----


def test_epoch_invalidation_bump_discards_older_generations() -> None:
    """bump(inst, gen) discards all entries for that instance older than gen.

    The prompt's counter-logic catcher: bump to gen 5, insert at gen 3,
    look up — must miss. An off-by-one in ANY generation comparison fails
    here.
    """
    index = PrefixIndex(block_size=16, token_budget=10000)
    instance_id = "inst-1"

    seq1 = _tokens("generation one")
    index.insert(instance_id, 1, seq1, "value-gen1")

    index.bump(instance_id, 5)

    # Insert at generation 3 (older than the bump): discarded on insert.
    seq3 = _tokens("generation three")
    index.insert(instance_id, 3, seq3, "value-gen3")
    assert index.lookup(instance_id, 3, seq3) is None

    # Inserted at generation 1: long gone.
    assert index.lookup(instance_id, 1, seq1) is None

    # Current and future generations work.
    seq5 = _tokens("generation five")
    index.insert(instance_id, 5, seq5, "value-gen5")
    assert index.lookup(instance_id, 5, seq5) == "value-gen5"

    seq6 = _tokens("generation six")
    index.insert(instance_id, 6, seq6, "value-gen6")
    assert index.lookup(instance_id, 6, seq6) == "value-gen6"

    index.bump(instance_id, 10)
    assert index.lookup(instance_id, 5, seq5) is None
    assert index.lookup(instance_id, 6, seq6) is None


def test_epoch_invalidation_off_by_one_edge_case() -> None:
    """Off-by-one catcher: bump to 5, insert at 4 must miss; at 5 must hit."""
    index = PrefixIndex(block_size=16, token_budget=10000)
    instance_id = "inst-1"

    index.bump(instance_id, 5)

    seq4 = _tokens("gen four")
    index.insert(instance_id, 4, seq4, "value-gen4")
    assert index.lookup(instance_id, 4, seq4) is None

    seq5 = _tokens("gen five")
    index.insert(instance_id, 5, seq5, "value-gen5")
    assert index.lookup(instance_id, 5, seq5) == "value-gen5"


# ---- Structural extras ----


def test_different_instances_isolated() -> None:
    """Different instance_ids have completely separate prefix trees."""
    index = PrefixIndex(block_size=16, token_budget=10000)

    seq = _tokens("shared prefix")
    index.insert("inst-a", 1, seq, "value-a")
    index.insert("inst-b", 1, seq, "value-b")

    assert index.lookup("inst-a", 1, seq) == "value-a"
    assert index.lookup("inst-b", 1, seq) == "value-b"

    # Bumping one instance must not touch the other
    index.bump("inst-a", 5)
    assert index.lookup("inst-a", 1, seq) is None
    assert index.lookup("inst-b", 1, seq) == "value-b"


def test_block_boundary_alignment() -> None:
    """A valued node is usable only at or beyond its full block-depth."""
    for block_size in [16, 32]:
        index = PrefixIndex(block_size=block_size, token_budget=10000)
        instance_id = "inst-1"

        # Insert exactly one block
        seq = _tokens("x" * block_size)
        index.insert(instance_id, 1, seq, "value-full-block")

        # One extra token: still matches the full block (longest prefix)
        longer = _tokens("x" * (block_size + 1))
        assert index.lookup(instance_id, 1, longer) == "value-full-block"

        # One LESS token ends mid-segment: no partial-block reuse
        shorter = _tokens("x" * (block_size - 1))
        assert index.lookup(instance_id, 1, shorter) is None


def test_empty_sequence_handled() -> None:
    """Empty token sequence handled gracefully."""
    index = PrefixIndex(block_size=16, token_budget=10000)
    instance_id = "inst-1"

    index.insert(instance_id, 1, [], "empty-value")
    assert index.lookup(instance_id, 1, []) == "empty-value"
    # But the empty entry must not leak into non-empty lookups
    assert index.lookup(instance_id, 1, [1, 2, 3]) is None


def test_entry_dataclass_is_public() -> None:
    """PrefixIndexEntry is a frozen dataclass exposing what was stored."""
    index = PrefixIndex(block_size=16, token_budget=10000)
    seq = _tokens("the quick brown fox")
    index.insert("inst-1", 3, seq, 42.5)

    entries = index.entries("inst-1")
    assert len(entries) == 1
    entry = entries[0]
    assert isinstance(entry, PrefixIndexEntry)
    assert entry.instance_id == "inst-1"
    assert entry.generation == 3
    assert entry.tokens == tuple(seq)
    assert entry.value == 42.5
    with pytest.raises(FrozenInstanceError):  # frozen
        entry.value = 0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
