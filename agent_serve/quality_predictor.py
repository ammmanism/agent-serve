"""Quality predictor (v1.1): P(model tier passes this turn).

Baseline: logistic regression on TF-IDF of hashed token n-grams over the
first 512 prompt tokens, plus dense routing-time features (turn index,
workload, previous turn's observed outcome, context length). Pure Python on
purpose: no numpy/sklearn in the dependency set, and the fitted weights are
frozen data, so the same inputs produce the same prediction on every run.

Honest scope (docs/MODEL_ROUTING.md): the training labels are a deterministic
rubric over the committed token-id corpus, NOT measured engine quality. On
this synthetic corpus the n-gram content is noise; the signal lives in the
dense features. The n-gram scaffold stays because it is what carries content
signal on a real (text-derived) corpus.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

WORKLOADS: tuple[str, ...] = ("linear", "superlinear", "tool_call")

_NGRAM_TOKEN_CAP = 512
_HASH_BUCKETS = 4096
_GOLDEN = 0x9E3779B1
_TURN_NORM = 12.0
_CONTEXT_NORM = 1024.0

_EPOCHS = 60
_LR = 0.2
_L2 = 5e-3


def held_out_sessions(session_ids: Iterable[str]) -> frozenset[str]:
    """Every 5th sorted session (deterministic 20%): 60 sessions -> 12."""
    ordered = sorted(set(session_ids))
    return frozenset(ordered[index] for index in range(len(ordered)) if index % 5 == 4)


def _bucket(value: int, salt: int) -> int:
    """Portable integer mixing: no PYTHONHASHSEED dependence."""
    return ((value ^ salt) * _GOLDEN) % _HASH_BUCKETS


def _pair_bucket(first: int, second: int) -> int:
    return _bucket(first * _GOLDEN + second, 3)


def _ngram_counts(tokens: Sequence[int]) -> dict[int, int]:
    """Unigram+bigram counts of the first 512 tokens, hash-bucketed."""
    counts: dict[int, int] = {}
    window = tokens[:_NGRAM_TOKEN_CAP]
    for index, token in enumerate(window):
        unigram = _bucket(token, 1)
        counts[unigram] = counts.get(unigram, 0) + 1
        if index:
            bigram = _pair_bucket(window[index - 1], token)
            counts[bigram] = counts.get(bigram, 0) + 1
    return counts


def _dense(features: TurnFeatures) -> list[float]:
    previous = features.previous_signal
    context = features.context_tokens if features.context_tokens is not None else len(
        features.token_ids
    )
    return [
        features.turn_index / _TURN_NORM,
        0.0 if previous is None else previous,
        1.0 if previous is None else 0.0,
        context / _CONTEXT_NORM,
        *(1.0 if features.workload_type == name else 0.0 for name in WORKLOADS),
    ]


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    exponent = math.exp(value)
    return exponent / (1.0 + exponent)


class LabelLike(Protocol):
    """Structural label protocol: anything the harness's label schema emits.
    Read-only properties so pydantic models satisfy it structurally."""

    @property
    def session_id(self) -> str: ...

    @property
    def turn(self) -> int: ...

    @property
    def workload_type(self) -> str: ...

    @property
    def token_ids(self) -> Sequence[int]: ...

    @property
    def context_tokens(self) -> int: ...

    @property
    def previous_signal(self) -> float | None: ...

    @property
    def model_pass(self) -> Mapping[str, bool]: ...


@dataclass(frozen=True, slots=True)
class TurnFeatures:
    """Routing-time inputs (v1.1 spec). token_ids is the full prompt; the
    n-gram window uses the first 512. ``context_tokens`` is the full prompt
    length when the caller knows it (training labels carry it); it defaults
    to ``len(token_ids)`` so short prompts need no extra field."""

    token_ids: list[int]
    turn_index: int
    workload_type: str
    previous_signal: float | None = None
    context_tokens: int | None = None

    def __post_init__(self) -> None:
        if self.turn_index < 0:
            raise ValueError(f"turn_index must be non-negative, got {self.turn_index}")
        if self.workload_type not in WORKLOADS:
            raise ValueError(f"workload_type {self.workload_type!r} not in {WORKLOADS}")
        if self.previous_signal is not None and not 0.0 <= self.previous_signal <= 1.0:
            raise ValueError("previous_signal must be None or in [0.0, 1.0]")
        if not self.token_ids:
            raise ValueError("token_ids must be non-empty")
        if self.context_tokens is not None and self.context_tokens < len(self.token_ids):
            raise ValueError("context_tokens cannot be shorter than token_ids")


class QualityPredictor:
    """Per-tier logistic models over shared TF-IDF features."""

    def __init__(
        self,
        tiers: Sequence[str],
        sparse_weights: dict[str, dict[int, float]],
        dense_weights: dict[str, list[float]],
        biases: dict[str, float],
        idf: Mapping[int, float],
        held_out: frozenset[str],
    ) -> None:
        self._tiers = tuple(tiers)
        self._sparse = {tier: dict(weights) for tier, weights in sparse_weights.items()}
        self._dense = {tier: list(weights) for tier, weights in dense_weights.items()}
        self._biases = dict(biases)
        self._idf: Mapping[int, float] = idf
        self._held_out = held_out

    @classmethod
    def fit(
        cls,
        labels: Sequence[LabelLike],
        model_tiers: Sequence[str],
        *,
        seed: int = 42,
        epochs: int = _EPOCHS,
        lr: float = _LR,
    ) -> QualityPredictor:
        """Train on 80% of sessions; the held-out 20% is never fitted.

        Zero initialization: no RNG in the learner, so ``seed`` is reserved
        for API stability and the fit is deterministic by construction.
        """
        del seed  # zero-init learner; documented above
        held_out = held_out_sessions(label.session_id for label in labels)
        train = [label for label in labels if label.session_id not in held_out]

        # Phase 1: document frequencies over the training split only.
        documents: list[dict[int, int]] = []
        document_frequency: dict[int, int] = {}
        for label in train:
            counts = _ngram_counts(label.token_ids)
            documents.append(counts)
            for bucket in counts:
                document_frequency[bucket] = document_frequency.get(bucket, 0) + 1
        n_docs = len(documents)

        def idf(bucket: int) -> float:
            return math.log((n_docs + 1) / (document_frequency.get(bucket, 0) + 1)) + 1.0

        # Phase 2: TF-IDF with the completed table, L2-normalized per sample
        # (raw idf magnitudes reach ~40 across ~1000 active features, which
        # lets the learner memorize tokens and saturate; unit norm keeps the
        # activation budget bounded so held-out probabilities stay graded).
        prepared: list[tuple[dict[int, float], list[float]]] = []
        for label, counts in zip(train, documents, strict=False):
            sparse = {
                bucket: (1.0 + math.log(count)) * idf(bucket)
                for bucket, count in counts.items()
            }
            norm = math.sqrt(sum(value * value for value in sparse.values())) or 1.0
            sparse = {bucket: value / norm for bucket, value in sparse.items()}
            prepared.append((sparse, _dense(_features_of(label))))

        sparse_weights: dict[str, dict[int, float]] = {}
        dense_weights: dict[str, list[float]] = {}
        biases: dict[str, float] = {}
        dense_width = len(prepared[0][1])
        for tier in model_tiers:
            sparse_w: dict[int, float] = {}
            dense_w = [0.0] * dense_width
            bias = 0.0
            for _ in range(epochs):
                for (sparse, dense), label in zip(prepared, train, strict=False):
                    target = 1.0 if label.model_pass[tier] else 0.0
                    activation = bias
                    activation += sum(
                        weight * value
                        for weight, value in zip(dense_w, dense, strict=False)
                    )
                    activation += sum(
                        sparse_w.get(bucket, 0.0) * value
                        for bucket, value in sparse.items()
                    )
                    error = _sigmoid(activation) - target
                    for bucket, value in sparse.items():
                        weight = sparse_w.get(bucket, 0.0)
                        sparse_w[bucket] = weight - lr * (error * value + _L2 * weight)
                    for index in range(dense_width):
                        dense_w[index] -= lr * error * dense[index]
                    bias -= lr * error
            sparse_weights[tier] = sparse_w
            dense_weights[tier] = dense_w
            biases[tier] = bias
        return cls(
            model_tiers, sparse_weights, dense_weights, biases, document_frequency, held_out
        )

    def predict(self, features: TurnFeatures) -> dict[str, float]:
        """Pure: {tier: P(pass)} for every fitted tier, deterministically."""
        counts = _ngram_counts(features.token_ids)
        dense = _dense(features)
        values = {
            bucket: (1.0 + math.log(count)) * self._idf.get(bucket, 1.0)
            for bucket, count in counts.items()
        }
        norm = math.sqrt(sum(value * value for value in values.values())) or 1.0
        predictions: dict[str, float] = {}
        for tier in self._tiers:
            activation = self._biases[tier]
            activation += sum(
                weight * value
                for weight, value in zip(self._dense[tier], dense, strict=False)
            )
            for bucket, value in values.items():
                activation += self._sparse[tier].get(bucket, 0.0) * (value / norm)
            predictions[tier] = _sigmoid(activation)
        return predictions

    @property
    def tiers(self) -> tuple[str, ...]:
        return self._tiers

    @property
    def held_out_session_ids(self) -> frozenset[str]:
        return self._held_out


def _features_of(label: LabelLike) -> TurnFeatures:
    return TurnFeatures(
        token_ids=list(label.token_ids),
        turn_index=label.turn,
        workload_type=label.workload_type,
        previous_signal=label.previous_signal,
        context_tokens=label.context_tokens,
    )
