"""Contract tests for the committed quality labels (v1.1).

Committed RED before implementation. The rubric is deterministic over the
committed corpus (token IDs only, no text by construction), the per-model
ground truth is capability-ordered, and the 80/20 session split is fixed.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from traces.corpus import load_jsonl as load_corpus
from traces.quality_labels import (
    MAX_TURN_DELTA,
    QualityLabel,
    build_labels,
    held_out_session_ids,
    load_labels,
)

REPO = Path(__file__).resolve().parents[1]
CORPUS = REPO / "traces" / "recorded" / "corpus-v1.jsonl"
LABELS = REPO / "traces" / "recorded" / "quality_labels-v1.jsonl"


def test_committed_labels_cover_the_whole_corpus() -> None:
    corpus = load_corpus(CORPUS)
    labels = load_labels(LABELS)
    assert len(labels) == len(corpus) == 720
    corpus_keys = {(r.session_id, r.turn) for r in corpus}
    label_keys = {(r.session_id, r.turn) for r in labels}
    assert corpus_keys == label_keys


def test_rubric_is_deterministic_against_the_committed_artifact() -> None:
    rebuilt = build_labels(load_corpus(CORPUS))
    committed = load_labels(LABELS)
    assert rebuilt == committed


def test_difficulty_is_the_normalized_turn_delta() -> None:
    labels = load_labels(LABELS)
    by_session: dict[str, dict[int, QualityLabel]] = {}
    for label in labels:
        by_session.setdefault(label.session_id, {})[label.turn] = label
    for _session, turns in by_session.items():
        assert 0 in turns
        for turn, label in turns.items():
            if turn == 0:
                assert label.difficulty == pytest.approx(label.new_tokens / MAX_TURN_DELTA)
            else:
                delta = label.context_tokens - turns[turn - 1].context_tokens
                assert label.new_tokens == delta
                assert label.difficulty == pytest.approx(delta / MAX_TURN_DELTA)


def test_capability_ordering_cheap_subseteq_mid_subseteq_strong() -> None:
    for label in load_labels(LABELS):
        if label.model_pass["cheap"]:
            assert label.model_pass["mid"]
            assert label.model_pass["strong"]
        if label.model_pass["mid"]:
            assert label.model_pass["strong"]


def test_previous_signal_chains_the_rubric() -> None:
    labels = load_labels(LABELS)
    by_session: dict[str, dict[int, QualityLabel]] = {}
    for label in labels:
        by_session.setdefault(label.session_id, {})[label.turn] = label
    for turns in by_session.values():
        assert turns[0].previous_signal is None
        for turn in range(1, len(turns)):
            expected = 1.0 if turns[turn - 1].rubric_pass else 0.0
            assert turns[turn].previous_signal == expected


def test_held_out_split_is_deterministic_80_20() -> None:
    corpus = load_corpus(CORPUS)
    held_out = held_out_session_ids(r.session_id for r in corpus)
    sessions = sorted({r.session_id for r in corpus})
    assert len(held_out) == 12
    assert len(sessions) - len(held_out) == 48
    per_workload: dict[str, int] = {}
    for session in held_out:
        per_workload[session.rsplit("-", 1)[0]] = per_workload.get(session.rsplit("-", 1)[0], 0) + 1
    assert per_workload == {"linear": 4, "superlinear": 4, "tool_call": 4}
    assert held_out_session_ids(r.session_id for r in corpus) == held_out


def test_label_schema_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        QualityLabel.model_validate(
            {
                "version": "v1",
                "session_id": "linear-000",
                "turn": 0,
                "workload_type": "linear",
                "context_tokens": 264,
                "token_ids": [1, 2, 3],
                "new_tokens": 64,
                "difficulty": 0.195,
                "rubric_pass": True,
                "previous_signal": None,
                "model_pass": {"cheap": True, "mid": True, "strong": True},
                "text": "leak",
            }
        )
