"""Contract tests for the anonymized corpus (RFC 005).

Red-first: these tests were committed before traces/, replay/ and
agent_serve/score.py existed. The privacy property is the point —
token IDs without the vocabulary are not reversible; a `text` field would be.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from traces.corpus import load_jsonl
from traces.recorder import JsonlRecorder
from traces.schema import TurnRecord
from traces.synth import SynthConfig, generate_corpus, generate_session

REPO = Path(__file__).resolve().parents[1]
CORPUS = REPO / "traces" / "recorded" / "corpus-v1.jsonl"
STATS = REPO / "bench" / "data" / "corpus_stats.csv"

EXPECTED_KEYS = {
    "version",
    "session_id",
    "turn",
    "token_ids",
    "timestamp",
    "workload_type",
}


def _record(**overrides: object) -> TurnRecord:
    data: dict[str, object] = {
        "version": "v1",
        "session_id": "s1",
        "turn": 0,
        "token_ids": [1, 2, 3],
        "timestamp": 0.0,
        "workload_type": "linear",
    }
    data.update(overrides)
    return TurnRecord.model_validate(data)


def test_schema_roundtrips_with_exact_keys() -> None:
    rec = _record()
    dumped = json.loads(rec.model_dump_json())
    assert set(dumped) == EXPECTED_KEYS
    assert rec.version == "v1"
    assert rec.token_ids == [1, 2, 3]


def test_schema_rejects_text_and_unknown_fields() -> None:
    # `extra="forbid"`: the corpus cannot grow a text column by accident.
    with pytest.raises(ValidationError):
        TurnRecord.model_validate(
            {
                "version": "v1",
                "session_id": "s1",
                "turn": 0,
                "token_ids": [1],
                "timestamp": 0.0,
                "workload_type": "linear",
                "text": "the quick brown fox",
            }
        )
    assert "text" not in TurnRecord.model_fields


def test_schema_pins_version_literal() -> None:
    with pytest.raises(ValidationError):
        _record(version="v2")


def test_recorder_tokenizes_then_discards_text(tmp_path: Path) -> None:
    path = tmp_path / "rec.jsonl"
    secret = "SECRET-PROMPT-TEXT"
    seen: list[str] = []

    def tokenizer(text: str) -> list[int]:
        seen.append(text)
        return [ord(c) for c in text]

    with JsonlRecorder(path, workload_type="linear", tokenizer=tokenizer) as rec:
        rec.record(session_id="s1", turn=0, text=secret, timestamp=0.0)

    raw = path.read_text(encoding="utf-8")
    record = json.loads(raw)
    assert set(record) == EXPECTED_KEYS
    assert secret not in raw
    assert seen == [secret]
    assert record["token_ids"] == [ord(c) for c in secret]


def test_synth_is_deterministic_and_covers_three_workloads() -> None:
    cfg = SynthConfig(
        sessions_per_type=2,
        turns_per_session=4,
        shared_prefix_fraction=0.5,
        seed=7,
    )
    first = generate_corpus(cfg)
    second = generate_corpus(cfg)
    assert first == second
    assert {r.workload_type for r in first} == {"linear", "superlinear", "tool_call"}

    turns = [
        r.turn for r in first if r.session_id == first[0].session_id
    ]
    assert turns == [0, 1, 2, 3]


def test_synth_timestamps_are_monotonic_per_session() -> None:
    cfg = SynthConfig(sessions_per_type=1, turns_per_session=6, seed=11)
    records = generate_session("tool_call", "tool-0", cfg)
    times = [r.timestamp for r in records]
    assert times == sorted(times)
    assert all(t >= 0.0 for t in times)


def test_committed_corpus_is_60_sessions_20_each() -> None:
    records = load_jsonl(CORPUS)
    sessions = {(r.workload_type, r.session_id) for r in records}
    assert len(sessions) == 60
    for workload in ("linear", "superlinear", "tool_call"):
        n = len({s for w, s in sessions if w == workload})
        assert n == 20, f"{workload}: {n} sessions"


def test_committed_corpus_contains_no_text_field() -> None:
    lines = CORPUS.read_text(encoding="utf-8").splitlines()
    assert len(lines) > 0
    for line in lines:
        assert set(json.loads(line)) == EXPECTED_KEYS


def test_corpus_stats_csv_is_committed_with_coverage() -> None:
    with STATS.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert [r["workload_type"] for r in rows] == [
        "linear",
        "superlinear",
        "tool_call",
        "all",
    ]
    assert int(rows[-1]["n_sessions"]) == 60
    for row in rows:
        assert int(row["n_turns"]) > 0
        assert float(row["tokens_per_turn_p50"]) > 0
