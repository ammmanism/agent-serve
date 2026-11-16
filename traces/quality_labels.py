"""Quality labels (v1.1): a deterministic rubric over the committed corpus.

The corpus is token IDs only — no text, by construction — so there is no
measured model-quality signal. This module defines the honest substitute:

- ``difficulty`` = this turn's context delta (the new content the model must
  answer) normalized by MAX_TURN_DELTA. Early turns are easy, late turns hard.
- ``rubric_pass`` = a seeded per-(session, turn) draw clears the difficulty,
  i.e. P(pass) = 1 - difficulty. Deterministic: same corpus, same labels.
- ``model_pass`` = documented capability model: strong passes iff the rubric
  passes; mid additionally requires difficulty <= 0.85; cheap <= 0.5.

These are SIMULATED outcomes, not engine measurements. Every consumer
(docs/MODEL_ROUTING.md, bench/run_model_matrix.py) must present them as the
rubric, never as measured quality.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from agent_serve.quality_predictor import held_out_sessions
from traces.schema import TurnRecord, WorkloadType

REPO = Path(__file__).resolve().parents[1]
DEFAULT_CORPUS = REPO / "traces" / "recorded" / "corpus-v1.jsonl"
DEFAULT_LABELS = REPO / "traces" / "recorded" / "quality_labels-v1.jsonl"

# Max per-turn context delta across the corpus (linear turn 11: 64 + 24*11).
MAX_TURN_DELTA = 328
# Capability thresholds: where each tier's competence ends on the difficulty
# scale. Documented modeling assumptions (docs/MODELS.md), not measurements.
CHEAP_MAX_DIFFICULTY = 0.5
MID_MAX_DIFFICULTY = 0.85

MODEL_TIERS: tuple[str, ...] = ("cheap", "mid", "strong")


class QualityLabel(BaseModel):
    """One labeled turn: rubric outcome plus per-tier ground truth."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal["v1"] = "v1"
    session_id: str = Field(min_length=1)
    turn: int = Field(ge=0)
    workload_type: WorkloadType
    context_tokens: int = Field(ge=1)
    token_ids: list[int] = Field(min_length=1)  # first 512 tokens: the n-gram window
    new_tokens: int = Field(ge=1)
    difficulty: float = Field(ge=0.0, le=1.0)
    rubric_pass: bool
    previous_signal: float | None = Field(default=None, ge=0.0, le=1.0)
    model_pass: dict[str, bool]

    @field_validator("model_pass")
    @classmethod
    def _pin_tiers(cls, value: dict[str, bool]) -> dict[str, bool]:
        if set(value) != set(MODEL_TIERS):
            raise ValueError(f"model_pass keys must be exactly {MODEL_TIERS}")
        return value


def held_out_session_ids(session_ids: Iterable[str]) -> frozenset[str]:
    """Re-export of the single 80/20 split rule (agent_serve.quality_predictor)."""
    return held_out_sessions(session_ids)


def _stable_seed(*parts: object) -> int:
    """PYTHONHASHSEED-independent seed (traces/synth.py pattern)."""
    digest = hashlib.sha256("|".join(str(part) for part in parts).encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def _shared_prefix_lens(records: Sequence[TurnRecord]) -> dict[str, int]:
    """Per-session shared-prefix length, via the corpus's dominant first-64
    token group (the traces/corpus.py stats convention)."""
    firsts: dict[str, tuple[int, ...]] = {}
    for record in records:
        if record.turn == 0 and record.session_id not in firsts:
            firsts[record.session_id] = tuple(record.token_ids)
    groups: dict[tuple[int, ...], list[str]] = {}
    for session_id, tokens in firsts.items():
        groups.setdefault(tuple(tokens[:64]), []).append(session_id)
    if not groups:
        return {}
    dominant_key = max(groups, key=lambda key: (len(groups[key]), key))
    members = [firsts[session_id] for session_id in groups[dominant_key]]
    common = min(len(tokens) for tokens in members)
    for index in range(common):
        if len({tokens[index] for tokens in members}) > 1:
            common = index
            break
    return {session_id: common for session_id in groups[dominant_key]}


def build_labels(records: Sequence[TurnRecord]) -> list[QualityLabel]:
    """Label every corpus turn; output order follows the input order."""
    shared = _shared_prefix_lens(records)
    by_session: dict[str, list[TurnRecord]] = {}
    for record in records:
        by_session.setdefault(record.session_id, []).append(record)
    for turns in by_session.values():
        turns.sort(key=lambda record: record.turn)

    new_tokens_map: dict[str, list[int]] = {}
    for session_id, turns in by_session.items():
        base = shared.get(session_id, 0)
        deltas: list[int] = []
        for index, record in enumerate(turns):
            if index == 0:
                delta = len(record.token_ids) - base
            else:
                delta = len(record.token_ids) - len(turns[index - 1].token_ids)
            if delta <= 0:
                raise ValueError(f"{session_id} turn {index}: non-positive delta {delta}")
            deltas.append(delta)
        new_tokens_map[session_id] = deltas

    def draw_pass(session_id: str, turn: int, difficulty: float) -> bool:
        draw = _stable_seed(session_id, turn, "rubric") / 2**64
        return draw >= difficulty

    labels: list[QualityLabel] = []
    for record in records:
        session_id = record.session_id
        turn = record.turn
        new_tokens = new_tokens_map[session_id][turn]
        difficulty = new_tokens / MAX_TURN_DELTA
        rubric_pass = draw_pass(session_id, turn, difficulty)
        if turn == 0:
            previous_signal = None
        else:
            previous_difficulty = new_tokens_map[session_id][turn - 1] / MAX_TURN_DELTA
            previous_signal = 1.0 if draw_pass(session_id, turn - 1, previous_difficulty) else 0.0
        labels.append(
            QualityLabel(
                session_id=session_id,
                turn=turn,
                workload_type=record.workload_type,
                context_tokens=len(record.token_ids),
                token_ids=list(record.token_ids[:512]),
                new_tokens=new_tokens,
                difficulty=difficulty,
                rubric_pass=rubric_pass,
                previous_signal=previous_signal,
                model_pass={
                    "strong": rubric_pass,
                    "mid": rubric_pass and difficulty <= MID_MAX_DIFFICULTY,
                    "cheap": rubric_pass and difficulty <= CHEAP_MAX_DIFFICULTY,
                },
            )
        )
    return labels


def write_labels(path: Path, labels: Sequence[QualityLabel]) -> None:
    """Write labels as JSONL with LF endings (byte-stable, like the corpus)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for label in labels:
            fh.write(label.model_dump_json())
            fh.write("\n")


def load_labels(path: Path) -> list[QualityLabel]:
    """Read the committed labels without touching a tokenizer."""
    labels: list[QualityLabel] = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                labels.append(QualityLabel.model_validate_json(line))
    return labels


def main() -> int:
    """CLI: regenerate the committed labels artifact from the corpus."""
    from traces.corpus import load_jsonl

    records = load_jsonl(DEFAULT_CORPUS)
    labels = build_labels(records)
    write_labels(DEFAULT_LABELS, labels)
    held_out = held_out_session_ids(record.session_id for record in records)
    passes = sum(1 for label in labels if label.rubric_pass)
    print(
        f"labels: {len(labels)} turns -> {DEFAULT_LABELS.name} "
        f"(rubric_pass={passes}, held_out_sessions={len(held_out)})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
