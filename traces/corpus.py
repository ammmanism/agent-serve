"""Corpus I/O helpers (RFC 005).

JSONL is written with ``\\n`` line endings and no trailing spaces so the
committed bytes are identical on every platform (see .gitattributes).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path
from statistics import mean

from traces.schema import TurnRecord, WorkloadType

WORKLOADS: tuple[WorkloadType, ...] = ("linear", "superlinear", "tool_call")
STATS_COLUMNS = (
    "workload_type",
    "n_sessions",
    "n_turns",
    "turns_per_session_mean",
    "tokens_per_turn_p50",
    "tokens_per_turn_p95",
    "shared_prefix_sessions",
    "shared_prefix_tokens_mean",
)


def write_jsonl(path: Path, records: Iterable[TurnRecord]) -> None:
    """Write records as JSONL (LF endings, field order pinned by the schema)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for record in records:
            fh.write(record.model_dump_json())
            fh.write("\n")


def load_jsonl(path: Path) -> list[TurnRecord]:
    """Read a committed corpus without touching a tokenizer."""
    records: list[TurnRecord] = []
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                records.append(TurnRecord.model_validate_json(line))
    return records


def _percentile(values: Sequence[int], pct: float) -> int:
    """Nearest-rank percentile; deterministic and dependency-free."""
    if not values:
        return 0
    ordered = sorted(values)
    rank = max(1, int(round(pct / 100.0 * len(ordered) + 0.5)) - 1)
    return ordered[min(rank, len(ordered) - 1)]


def _session_first_turns(records: Sequence[TurnRecord]) -> dict[str, tuple[int, ...]]:
    """First-turn prompt per session (the session's full initial context)."""
    first: dict[str, TurnRecord] = {}
    for record in records:
        current = first.get(record.session_id)
        if current is None or record.turn < current.turn:
            first[record.session_id] = record
    return {sid: tuple(record.token_ids) for sid, record in first.items()}


def _shared_prefix_stats(records: Sequence[TurnRecord]) -> tuple[int, int]:
    """(sessions sharing the dominant system prompt, its token length).

    Sessions are grouped by the first 64 tokens of their first prompt. With a
    32k vocabulary that key is collision-free in practice, so the largest
    group is exactly the sessions generated with the shared prefix.
    """
    firsts = _session_first_turns(records)
    groups: dict[tuple[int, ...], list[tuple[int, ...]]] = {}
    for tokens in firsts.values():
        groups.setdefault(tokens[:64], []).append(tokens)
    if not groups:
        return 0, 0
    dominant = max(groups.values(), key=lambda group: (len(group), sorted(group)[0]))
    common = min(len(tokens) for tokens in dominant)
    for index in range(common):
        if len({tokens[index] for tokens in dominant}) > 1:
            common = index
            break
    return len(dominant), common


def _row(
    workload: str,
    subset: Sequence[TurnRecord],
    shared_sessions: int,
    shared_tokens: float,
) -> dict[str, str]:
    turns_per_session: dict[str, int] = {}
    for record in subset:
        turns_per_session[record.session_id] = turns_per_session.get(record.session_id, 0) + 1
    token_counts = [len(r.token_ids) for r in subset]
    return {
        "workload_type": workload,
        "n_sessions": str(len(turns_per_session)),
        "n_turns": str(len(subset)),
        "turns_per_session_mean": f"{mean(turns_per_session.values()):.2f}"
        if turns_per_session
        else "0.00",
        "tokens_per_turn_p50": str(_percentile(token_counts, 50)),
        "tokens_per_turn_p95": str(_percentile(token_counts, 95)),
        "shared_prefix_sessions": str(shared_sessions),
        "shared_prefix_tokens_mean": f"{shared_tokens:.2f}",
    }


def stats_rows(records: Sequence[TurnRecord]) -> list[dict[str, str]]:
    """Build the committed corpus_stats.csv rows (one per workload + all)."""
    rows: list[dict[str, str]] = []
    per_workload_shared: list[tuple[int, int]] = []
    for workload in WORKLOADS:
        subset = [r for r in records if r.workload_type == workload]
        shared_sessions, shared_tokens = _shared_prefix_stats(subset)
        per_workload_shared.append((shared_sessions, shared_tokens))
        rows.append(_row(workload, subset, shared_sessions, shared_tokens))

    total_shared_sessions = sum(sessions for sessions, _ in per_workload_shared)
    if total_shared_sessions:
        weighted = sum(sessions * tokens for sessions, tokens in per_workload_shared)
        mean_shared_tokens = weighted / total_shared_sessions
    else:
        mean_shared_tokens = 0.0
    overall = _row("all", records, total_shared_sessions, mean_shared_tokens)
    rows.append(overall)
    return rows


def write_stats_csv(path: Path, rows: Sequence[dict[str, str]]) -> None:
    """Write corpus stats with LF endings (deterministic across platforms)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        fh.write(",".join(STATS_COLUMNS) + "\n")
        for row in rows:
            fh.write(",".join(row[column] for column in STATS_COLUMNS) + "\n")


__all__ = [
    "STATS_COLUMNS",
    "WORKLOADS",
    "load_jsonl",
    "stats_rows",
    "write_jsonl",
    "write_stats_csv",
]
