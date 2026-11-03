"""Gate: fail when a tracked markdown file states a quantitative claim without an artifact.

Rule (AGENTS.md rule 1): a line matching CLAIM_RE must either cite an artifact
path (bench/data/ or bench/baselines/) or be policy text (a `>` quote). Fenced
code blocks are exempt so pasted demo output and CI logs stay quotable inside
docs/DEMO_LOG.md and PR checklists.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

EXCLUDED_DIRS = frozenset(
    {".git", ".venv", "node_modules", ".ruff_cache", ".mypy_cache", ".pytest_cache"}
)

# Covers percentage claims, multiplier claims ("12x faster"), and rate units.
CLAIM_RE: re.Pattern[str] = re.compile(
    r"\b\d+(?:\.\d+)?%|\b\d+(?:\.\d+)?x\b|\b\d+(?:\.\d+)?-?(?:qps|tok/s|faster)\b",
    re.IGNORECASE,
)
ARTIFACT_RE: re.Pattern[str] = re.compile(r"bench/(?:data|baselines)/")


def violations(root: Path = Path(".")) -> list[str]:
    """Return `path:line` strings for claim lines that cite no artifact."""
    found: list[str] = []
    for path in sorted(root.rglob("*.md")):
        if path.parts and path.parts[0] in EXCLUDED_DIRS:
            continue
        in_fence = False
        text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("```"):
                # Fences toggle; quoted demo output is evidence, not a claim.
                in_fence = not in_fence
                continue
            if in_fence or stripped.startswith(">"):
                continue
            if CLAIM_RE.search(line) and not ARTIFACT_RE.search(line):
                found.append(f"{path}:{lineno}: {stripped}")
    return found


def main() -> int:
    bad = violations()
    if bad:
        print("no-claims-without-artifact: claims citing no bench/ artifact:")
        for item in bad:
            print(f"  {item}")
        return 1
    print("no-claims-without-artifact: clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
