"""Corpus schema (RFC 005) — version-pinned, anonymized by construction.

PRIVACY PROPERTY: a record stores token IDs, never text. Token IDs without the
vocabulary mapping are not reversible; text is. The schema is therefore a
one-way door: `extra="forbid"` means an accidental `text` field is a
validation error, not a silent leak.

Replay reads these committed token IDs and NEVER re-tokenizes. Tokenizer
version drift is the most common silent corruption of a benchmark corpus.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

WorkloadType = Literal["linear", "superlinear", "tool_call"]


class TurnRecord(BaseModel):
    """One turn of one anonymized session.

    Attributes:
        version: Schema version, pinned to ``"v1"``.
        session_id: Anonymized session identifier.
        turn: Zero-based turn index within the session.
        token_ids: Token IDs (vocabulary not included).
        timestamp: Seconds since the session started.
        workload_type: Synthetic workload class that produced the turn.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal["v1"] = "v1"
    session_id: str = Field(min_length=1)
    turn: int = Field(ge=0)
    token_ids: list[int] = Field(min_length=1)
    timestamp: float = Field(ge=0.0)
    workload_type: WorkloadType

    @field_validator("token_ids")
    @classmethod
    def _non_negative_token_ids(cls, value: list[int]) -> list[int]:
        if any(token < 0 for token in value):
            raise ValueError("token_ids must be non-negative")
        return value
