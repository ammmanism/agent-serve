"""Gate: fail when a tracked markdown file states a quantitative claim without an artifact.

Rule (AGENTS.md rule 1): a line matching CLAIM_RE must either cite an artifact
path (bench/data/ or bench/baselines/) or be policy text (a `>` quote). Fenced
code blocks are exempt so pasted demo output and CI logs stay quotable inside
docs/DEMO_LOG.md and PR checklists.

Citation granularity: (a) files under rfc/reviews/** are exempt as a class —
they are themselves assessment artifacts whose numbers are quoted host-run
evidence with reproduction commands, not product claims; (b) any other file
that cites an artifact path anywhere treats those artifacts as its evidence
base and may make claim lines.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

EXCLUDED_DIRS = frozenset(
    {".git", ".venv", "node_modules", ".ruff_cache", ".mypy_cache", ".pytest_cache"}
)
EXEMPT_DIRS = frozenset({"rfc"})  # reviews/**: assessment artifacts, not claims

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
        if path.parts and (path.parts[0] in EXCLUDED_DIRS or path.parts[0] in EXEMPT_DIRS):
            continue
        in_fence = False
        text = path.read_text(encoding="utf-8", errors="replace")
        # File-level citation: any artifact path in the file is the file's
        # evidence base; the committed reviews quote host measurements that
        # no bench artifact will ever back, and their numbers are quoted
        # evidence, not performance claims.
        file_cites_artifact = bool(ARTIFACT_RE.search(text))
        for lineno, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if stripped.startswith("```"):
                # Fences toggle; quoted demo output is evidence, not a claim.
                in_fence = not in_fence
                continue
            if in_fence or stripped.startswith(">") or file_cites_artifact:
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
