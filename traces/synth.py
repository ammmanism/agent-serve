"""Synthetic workload generators (RFC 005).

Three workload types, all seeded and deterministic:

- ``linear``: prompt grows linearly with turn index.
- ``superlinear``: context-bloat — prompt grows quadratically.
- ``tool_call``: alternating short prompts and long tool-result prompts.

Token IDs are drawn from a synthetic vocabulary space. They are not
reversible to text: the corpus is anonymized by construction.
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass

from traces.schema import TurnRecord, WorkloadType

WORKLOADS: tuple[WorkloadType, ...] = ("linear", "superlinear", "tool_call")

_BASE_TOKENS = 64
_SHARED_PREFIX_SALT = 0xC0FFEE


@dataclass(frozen=True)
class SynthConfig:
    """Generator parameters (all deterministic given ``seed``)."""

    sessions_per_type: int = 20
    turns_per_session: int = 12
    growth_rate: float = 24.0
    shared_prefix_fraction: float = 0.5
    burstiness: float = 1.0
    seed: int = 42
    vocab_size: int = 32_000
    shared_prefix_tokens: int = 200


def _stable_seed(*parts: object) -> int:
    """PYTHONHASHSEED-independent integer seed."""
    digest = hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def _shared_prefix(config: SynthConfig) -> list[int]:
    rng = random.Random(_stable_seed(config.seed, "shared-prefix", _SHARED_PREFIX_SALT))
    return [rng.randrange(config.vocab_size) for _ in range(config.shared_prefix_tokens)]


def _new_tokens(workload: WorkloadType, turn: int, config: SynthConfig) -> int:
    """Tokens appended by this turn, before the prompt's cumulative context."""
    if workload == "linear":
        return _BASE_TOKENS + int(config.growth_rate * turn)
    if workload == "superlinear":
        return _BASE_TOKENS + turn * turn
    # tool_call: short assistant turns interleaved with long tool results.
    if turn % 2 == 0:
        return 48
    return 192 + 16 * (turn // 2)


def generate_session(
    workload_type: WorkloadType,
    session_id: str,
    config: SynthConfig,
    *,
    start_ms: int = 0,
) -> list[TurnRecord]:
    """Generate one deterministic session of ``turns_per_session`` turns.

    ``token_ids`` is the full prompt for the turn: cumulative context, exactly
    what an engine would see. This is what makes within-session prefix reuse
    measurable at all.
    """
    rng = random.Random(_stable_seed(config.seed, workload_type, session_id))
    context = _shared_prefix(config) if rng.random() < config.shared_prefix_fraction else []
    records: list[TurnRecord] = []
    timestamp_ms = start_ms
    for turn in range(config.turns_per_session):
        new_tokens = max(1, _new_tokens(workload_type, turn, config))
        context = context + [rng.randrange(config.vocab_size) for _ in range(new_tokens)]
        if turn > 0:
            gap_ms = rng.randint(50, 2000)
            # Burstiness > 1 compresses the inter-arrival gaps.
            timestamp_ms += max(1, int(gap_ms / config.burstiness))
        records.append(
            TurnRecord(
                session_id=session_id,
                turn=turn,
                token_ids=list(context),
                timestamp=timestamp_ms / 1000.0,
                workload_type=workload_type,
            )
        )
    return records


def generate_corpus(config: SynthConfig | None = None) -> list[TurnRecord]:
    """Generate 3 workloads x ``sessions_per_type`` sessions in stable order."""
    cfg = config or SynthConfig()
    session_gap_ms = max(1, int(1000 / cfg.burstiness))
    records: list[TurnRecord] = []
    for workload in WORKLOADS:
        for index in range(cfg.sessions_per_type):
            session_id = f"{workload}-{index:03d}"
            records.extend(
                generate_session(
                    workload,
                    session_id,
                    cfg,
                    start_ms=index * session_gap_ms,
                )
            )
    return records
