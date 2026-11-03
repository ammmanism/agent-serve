"""Byte-exact freeze gate: nano must stay a snapshot of the core.

Regenerates the marked region of nano/nano_router.py from
agent_serve/consistent_hash.py and compares the result byte-for-byte against
the committed nano file. Exits 1 with a unified diff on drift,
0 on no drift. `--fix` rewrites the nano file instead of failing.
"""

from __future__ import annotations

import difflib
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CORE = REPO / "agent_serve" / "consistent_hash.py"
NANO = REPO / "nano" / "nano_router.py"

# Full marker LINES (byte-stable): everything between them in the core is
# copied verbatim between the nano's markers; everything outside is nano's.
CORE_BEGIN = "# >>> freeze:nano_router"
CORE_END = "# <<< freeze:nano_router"
NANO_BEGIN = "# >>> frozen — regenerate via scripts/freeze_nano.py; do not hand-edit"
NANO_END = "# <<< frozen"


def line_bounds(text: str, marker: str, start: int = 0) -> tuple[int, int, int]:
    """Return (line-start, line-content-start, index-after-line) of the marker line."""
    begin = text.index(marker, start)
    line_start = text.rfind("\n", 0, begin) + 1
    end = text.find("\n", begin)
    return line_start, begin, (len(text) if end == -1 else end + 1)


def sliced(text: str, begin_marker: str, end_marker: str) -> tuple[str, str, str, int]:
    """Split into (head-before, interior-between-markers, tail-after, end-line index)."""
    _, begin, after_begin = line_bounds(text, begin_marker)
    end_start, _, after_end = line_bounds(text, end_marker, after_begin)
    head = text[:begin]
    terminator = "" if after_end == len(text) else "\n"
    return head, text[after_begin:end_start], terminator + text[after_end:], after_begin


def regenerate() -> str:
    """Render the expected nano file: nano head + frozen core + nano tail."""
    _, frozen, _, _ = sliced(CORE.read_text(encoding="utf-8"), CORE_BEGIN, CORE_END)
    head, _, tail, _ = sliced(NANO.read_text(encoding="utf-8"), NANO_BEGIN, NANO_END)
    return head + NANO_BEGIN + "\n" + frozen + NANO_END + tail


def main() -> int:
    expected = regenerate()
    actual = NANO.read_text(encoding="utf-8")
    if expected == actual:
        print("freeze_nano: no drift (nano matches agent_serve/consistent_hash.py)")
        return 0
    diff = difflib.unified_diff(
        actual.splitlines(keepends=True),
        expected.splitlines(keepends=True),
        fromfile="nano/nano_router.py (committed)",
        tofile="nano/nano_router.py (expected)",
    )
    sys.stdout.writelines(diff)
    if "--fix" in sys.argv[1:]:
        NANO.write_text(expected, encoding="utf-8", newline="")
        print("freeze_nano: nano/nano_router.py regenerated with --fix")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
