"""Determinism contract (RFC 005).

Two runs, same seed, same committed token-ID corpus -> byte-identical CSV.
Asserted with filecmp.cmp(shallow=False), in two separate processes with
PYTHONHASHSEED=0. The replay NEVER re-tokenizes: tokenizer drift is the most
common silent corruption, so the corpus stores token IDs only.
"""

from __future__ import annotations

import filecmp
import os
import subprocess
import sys
from pathlib import Path

from agent_serve.score import RouteCandidate, score

REPO = Path(__file__).resolve().parents[1]
CORPUS = REPO / "traces" / "recorded" / "corpus-v1.jsonl"
GOLDEN = REPO / "bench" / "baselines" / "strategy_matrix-golden.csv"


def _env() -> dict[str, str]:
    return {**os.environ, "PYTHONHASHSEED": "0"}


def _replay(out: Path) -> None:
    subprocess.run(
        [sys.executable, "-m", "replay.matrix", "--out", str(out)],
        cwd=REPO,
        env=_env(),
        check=True,
    )


def test_replay_is_byte_identical_across_processes(tmp_path: Path) -> None:
    first = tmp_path / "run-a.csv"
    second = tmp_path / "run-b.csv"
    _replay(first)
    _replay(second)
    assert filecmp.cmp(first, second, shallow=False), "replay is not deterministic"


def test_fresh_run_matches_committed_golden(tmp_path: Path) -> None:
    out = tmp_path / "matrix.csv"
    _replay(out)
    assert filecmp.cmp(out, GOLDEN, shallow=False), (
        "strategy_matrix drifted from bench/baselines/strategy_matrix-golden.csv"
    )


def test_committed_matrix_matches_golden() -> None:
    matrix = REPO / "bench" / "data" / "strategy_matrix.csv"
    assert filecmp.cmp(matrix, GOLDEN, shallow=False)


def test_corpus_regeneration_is_byte_identical(tmp_path: Path) -> None:
    out = tmp_path / "corpus.jsonl"
    stats = tmp_path / "stats.csv"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "scripts.build_corpus",
            "--out",
            str(out),
            "--stats-out",
            str(stats),
        ],
        cwd=REPO,
        env=_env(),
        check=True,
    )
    assert filecmp.cmp(out, CORPUS, shallow=False), "corpus-v1 is not reproducible"


def test_score_is_pure() -> None:
    candidate = RouteCandidate(
        instance_id="i-0",
        inflight=3,
        prefix_match_tokens=64,
        context_tokens=256,
    )
    assert score(candidate) == score(candidate)
    assert score(candidate) == score(
        RouteCandidate(
            instance_id="i-0",
            inflight=3,
            prefix_match_tokens=64,
            context_tokens=256,
        )
    )
    # Stale entries are never routable.
    assert score(
        RouteCandidate(
            instance_id="i-0",
            inflight=0,
            prefix_match_tokens=0,
            context_tokens=1,
            stale=True,
        )
    ) == float("inf")


def _shadow(out: Path) -> None:
    subprocess.run(
        [sys.executable, "-m", "sim.shadow", "--out", str(out)],
        cwd=REPO,
        env=_env(),
        check=True,
    )


def test_shadow_race_is_byte_identical_across_processes(tmp_path: Path) -> None:
    first = tmp_path / "shadow-a.csv"
    second = tmp_path / "shadow-b.csv"
    _shadow(first)
    _shadow(second)
    assert filecmp.cmp(first, second, shallow=False), "shadow race is not deterministic"


def test_shadow_race_matches_golden(tmp_path: Path) -> None:
    out = tmp_path / "shadow.csv"
    _shadow(out)
    assert filecmp.cmp(
        out, REPO / "bench" / "baselines" / "shadow_race-golden.csv", shallow=False
    )
