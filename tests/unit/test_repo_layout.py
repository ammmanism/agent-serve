"""P0 sanity: the committed skeleton exists — guards against accidental deletion."""

from __future__ import annotations

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

SKELETON_DIRS = [
    "agent_serve",
    "agent_serve/backends",
    "nano",
    "sim",
    "traces",
    "traces/recorded",
    "replay",
    "evals",
    "bench/data",
    "bench/baselines",
    "tests/unit",
    "tests/property",
    "tests/chaos",
    "tests/gpu",
    "deploy",
    "scripts",
    "docs",
    "decisions",
    "rfc/reviews",
    "launch",
    "experiments",
    ".github/rulesets",
    ".github/workflows",
    ".opencode/agents",
]


@pytest.mark.parametrize("directory", SKELETON_DIRS)
def test_skeleton_directory_exists(directory: str) -> None:
    assert (REPO / directory).is_dir(), f"missing skeleton dir: {directory}"
