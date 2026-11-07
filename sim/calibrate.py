"""Prefill-timing calibration harness (RFC 006).

Measures an OpenAI-compatible engine (vLLM, SGLang, or any compatible server)
at several prompt lengths and compares the measurement with the simulator's
linear prefill model. The output CSV is the calibration artifact.

A simulator without calibration error bounds is a video game, not a benchmark.
Bounds are produced by running this harness against a live engine; the
committed `bench/data/calibration.csv` is the evidence (see sim/README.md).

No GPU is needed to *use* the simulator; a GPU is needed only to calibrate it.
"""

from __future__ import annotations

import argparse
import csv
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[1]
DEFAULT_OUT = REPO / "bench" / "data" / "calibration.csv"

CALIBRATION_COLUMNS = (
    "engine",
    "model",
    "prompt_tokens",
    "measured_prefill_ms",
    "predicted_prefill_ms",
    "error_pct",
)


@dataclass(frozen=True)
class CalibrationRow:
    """One measured/predicted prefill pair."""

    engine: str
    model: str
    prompt_tokens: int
    measured_prefill_ms: float
    predicted_prefill_ms: float
    error_pct: float


def predicted_prefill_ms(
    prompt_tokens: int,
    tokens_per_second: float = 2000.0,
    overhead_ms: float = 0.0,
) -> float:
    """Simulator's linear prefill model, in milliseconds."""
    if tokens_per_second <= 0:
        raise ValueError("tokens_per_second must be positive")
    return overhead_ms + (prompt_tokens / tokens_per_second) * 1000.0


def error_pct(measured: float, predicted: float) -> float:
    """Signed relative error of the prediction, in percent."""
    if predicted == 0:
        return 0.0 if measured == 0 else float("inf")
    return (measured - predicted) / predicted * 100.0


def measure_once(
    endpoint: str,
    model: str,
    prompt: str,
    *,
    timeout: float = 120.0,
) -> tuple[int, float]:
    """Send one minimal-completion request; return (prompt_tokens, elapsed_ms)."""
    url = f"{endpoint.rstrip('/')}/v1/chat/completions"
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": 1,
        "temperature": 0,
        "stream": False,
    }
    started = time.perf_counter()
    response = httpx.post(url, json=payload, timeout=timeout)
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    response.raise_for_status()
    usage = response.json().get("usage", {})
    return int(usage.get("prompt_tokens", len(prompt.split()))), elapsed_ms


def calibrate(
    endpoint: str,
    model: str,
    token_counts: Iterable[int],
    engine: str,
    *,
    tokens_per_second: float = 2000.0,
    overhead_ms: float = 0.0,
) -> list[CalibrationRow]:
    """Measure prefill at each prompt length and compare to the model."""
    rows: list[CalibrationRow] = []
    for count in token_counts:
        prompt = "hello " * int(count)
        prompt_tokens, measured = measure_once(endpoint, model, prompt)
        predicted = predicted_prefill_ms(prompt_tokens, tokens_per_second, overhead_ms)
        rows.append(
            CalibrationRow(
                engine=engine,
                model=model,
                prompt_tokens=prompt_tokens,
                measured_prefill_ms=measured,
                predicted_prefill_ms=predicted,
                error_pct=error_pct(measured=measured, predicted=predicted),
            )
        )
    return rows


def write_calibration_csv(path: Path, rows: Sequence[CalibrationRow]) -> None:
    """Write calibration rows with LF endings."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(CALIBRATION_COLUMNS)
        for row in rows:
            writer.writerow(
                [
                    row.engine,
                    row.model,
                    row.prompt_tokens,
                    f"{row.measured_prefill_ms:.2f}",
                    f"{row.predicted_prefill_ms:.2f}",
                    f"{row.error_pct:.2f}",
                ]
            )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Calibrate the sim against a live engine.")
    parser.add_argument("--endpoint", required=True, help="e.g. http://127.0.0.1:8000")
    parser.add_argument("--model", required=True)
    parser.add_argument("--engine", default="openai-compat")
    parser.add_argument("--counts", default="128,512,2048")
    parser.add_argument("--tokens-per-second", type=float, default=2000.0)
    parser.add_argument("--overhead-ms", type=float, default=0.0)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)

    counts = [int(value) for value in args.counts.split(",") if value.strip()]
    rows = calibrate(
        args.endpoint,
        args.model,
        counts,
        args.engine,
        tokens_per_second=args.tokens_per_second,
        overhead_ms=args.overhead_ms,
    )
    write_calibration_csv(args.out, rows)
    for row in rows:
        print(
            f"{row.engine}/{row.model} {row.prompt_tokens} tokens: "
            f"measured={row.measured_prefill_ms:.1f}ms "
            f"predicted={row.predicted_prefill_ms:.1f}ms error={row.error_pct:+.1f}%"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
