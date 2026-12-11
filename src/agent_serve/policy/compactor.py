"""Deterministic multi-turn history compaction.

The immutable system prefix and the active tool state are never touched:
compaction only prunes *superseded verbose tool outputs* that fall beyond
a sliding window over the history blocks, while pinned facts always
survive. Because pruning happens strictly after the preserved prefix, the
system prefix's KV hash is unchanged, so prefix-cache hits on the shared
prefix stay intact while the prompt tail shrinks turn over turn.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class HistoryBlock:
    """One history block: a user/assistant turn or a tool output."""

    kind: str  # "user" | "assistant" | "tool_output"
    tokens: tuple[int, ...]
    pinned: bool = False  # pinned facts are never pruned
    superseded: bool = False  # a later block replaced this one's information


@dataclass(frozen=True, slots=True)
class CompactionResult:
    """Compacted prompt tokens plus the kept/pruned block split."""

    tokens: tuple[int, ...]
    kept_blocks: tuple[HistoryBlock, ...]
    pruned_blocks: tuple[HistoryBlock, ...]
    original_history_tokens: int
    compacted_history_tokens: int


def system_prefix_hash(system_prefix: Sequence[int]) -> str:
    """Stable hash of the immutable system prefix (KV cache identity)."""
    blob = ",".join(str(token) for token in system_prefix).encode()
    return hashlib.sha256(blob).hexdigest()


def compact_history(
    system_prefix: Sequence[int],
    tool_state: Sequence[int],
    history: Sequence[HistoryBlock],
    *,
    window: int = 4,
) -> CompactionResult:
    """Return system prefix + tool state + surviving history blocks.

    A block is pruned only when ALL of these hold: it is a tool output, it
    was superseded by a later block, it lies beyond the sliding ``window``
    (counted in blocks from the end), and it is not pinned. Everything else
    — pinned facts, recent blocks, ordinary turns — is kept verbatim, in
    order. The system prefix and tool state are emitted byte-for-byte.
    """
    if window < 0:
        raise ValueError("window must be non-negative")
    total = len(history)
    kept: list[HistoryBlock] = []
    pruned: list[HistoryBlock] = []
    for index, block in enumerate(history):
        beyond_window = (total - 1 - index) >= window
        if beyond_window and block.kind == "tool_output" and block.superseded and not block.pinned:
            pruned.append(block)
        else:
            kept.append(block)
    tokens = (
        tuple(system_prefix)
        + tuple(tool_state)
        + tuple(token for block in kept for token in block.tokens)
    )
    return CompactionResult(
        tokens=tokens,
        kept_blocks=tuple(kept),
        pruned_blocks=tuple(pruned),
        original_history_tokens=sum(len(block.tokens) for block in history),
        compacted_history_tokens=sum(len(block.tokens) for block in kept),
    )
