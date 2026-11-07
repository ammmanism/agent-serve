"""Price provenance (RFC 006) — prices are data, not code.

`docs/PRICES.md` is the only place dollar values live. Change a row, re-run
`python -m sim.shadow`, and the CSV changes. There are no price constants in
this module: only column names and the model-class keys used for lookup.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_PRICES = REPO / "docs" / "PRICES.md"

PRICE_CLASSES: tuple[str, ...] = ("budget", "standard", "premium")

_REQUIRED_COLUMNS = (
    "provider",
    "model_class",
    "$/1K_input_tokens",
    "$/1K_output_tokens",
    "source_url",
    "as_of_date",
)


@dataclass(frozen=True)
class Price:
    """One list-price row, captured from the provider on ``as_of_date``."""

    provider: str
    model_class: str
    usd_per_1k_input: float
    usd_per_1k_output: float
    source_url: str
    as_of_date: str


def load_prices(path: str | Path | None = None) -> dict[str, Price]:
    """Parse the markdown price table, keyed by ``model_class``."""
    source = Path(path) if path is not None else DEFAULT_PRICES
    lines = source.read_text(encoding="utf-8").splitlines()
    header: list[str] | None = None
    prices: dict[str, Price] = {}
    for line in lines:
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if header is None:
            header = cells
            missing = [column for column in _REQUIRED_COLUMNS if column not in header]
            if missing:
                raise ValueError(f"{source}: missing price columns {missing}")
            continue
        if all(set(cell) <= {"-", ":", " "} for cell in cells):
            continue  # markdown separator
        row = dict(zip(header, cells, strict=False))
        model_class = row["model_class"]
        if model_class not in PRICE_CLASSES:
            continue
        prices[model_class] = Price(
            provider=row["provider"],
            model_class=model_class,
            usd_per_1k_input=float(row["$/1K_input_tokens"]),
            usd_per_1k_output=float(row["$/1K_output_tokens"]),
            source_url=row["source_url"],
            as_of_date=row["as_of_date"],
        )
    missing_classes = [c for c in PRICE_CLASSES if c not in prices]
    if missing_classes:
        raise ValueError(f"{source}: missing model classes {missing_classes}")
    return prices
