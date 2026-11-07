"""Single source of truth for nano line budgets (adversary MAJOR 8).

Both consumers read from here: the Makefile's nano-parity gate and
tests/unit/test_nano_router.py::test_line_budget. A budget change is one
line in one file, never two divergent literals.

Usage: `python scripts/nano_budgets.py nano/nano_router.py` prints the
budget for that path (a fail-closed lookup: unknown paths get DEFAULT).
"""

from __future__ import annotations

import sys
from pathlib import Path

BUDGETS: dict[str, int] = {
    "nano_router.py": 200,
    "nano_queue_externality.py": 120,
    "nano_queue.py": 215,
    "nano_sim.py": 175,
}

DEFAULT = 120


def max_for(path: str | Path) -> int:
    """Budget for a nano file, matched by filename; unknown files get DEFAULT."""
    return BUDGETS.get(Path(path).name, DEFAULT)


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: python scripts/nano_budgets.py <nano file>", file=sys.stderr)
        return 2
    print(max_for(sys.argv[1]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
