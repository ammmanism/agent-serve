"""JSONL session recorder (RFC 005).

The recorder is the only place the original text exists. It is discarded
immediately after tokenization: the text is a local variable, never stored on
the recorder, never written to disk, never logged.

Records are anonymized by construction — the file contains token IDs only.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from traces.schema import TurnRecord, WorkloadType


class JsonlRecorder:
    """Record live agent sessions as anonymized JSONL."""

    def __init__(
        self,
        path: str | Path,
        *,
        workload_type: WorkloadType,
        tokenizer: Callable[[str], list[int]],
    ) -> None:
        self._path = Path(path)
        self._workload_type = workload_type
        self._tokenizer = tokenizer
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = self._path.open("w", encoding="utf-8", newline="\n")

    def record(
        self,
        *,
        session_id: str,
        turn: int,
        text: str,
        timestamp: float,
    ) -> TurnRecord:
        """Tokenize ``text``, write the token IDs, and drop the text.

        ``text`` lives only as this frame's argument; no reference is kept.
        """
        token_ids = self._tokenizer(text)
        record = TurnRecord(
            session_id=session_id,
            turn=turn,
            token_ids=token_ids,
            timestamp=timestamp,
            workload_type=self._workload_type,
        )
        self._fh.write(record.model_dump_json())
        self._fh.write("\n")
        self._fh.flush()
        return record

    def close(self) -> None:
        """Close the underlying file handle."""
        if not self._fh.closed:
            self._fh.close()

    def __enter__(self) -> JsonlRecorder:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()
