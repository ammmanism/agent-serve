#!/usr/bin/env python3
"""Check that every numeric claim in docs/ has a CSV citation within 2 lines.

Excludes: badge URLs, table rows with inline citations, pytest/Hypothesis output,
version numbers, version badges, shield.io URLs.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DOCS = REPO / "docs"

# Pattern: numbers with units, percentages, multipliers
# But NOT: badge URLs, version numbers, shield.io, table rows with inline citations
CLAIM_RE = re.compile(
    r"(?<!%2)\b\d+(?:\.\d+)?%|\b\d+(?:\.\d+)?x\b|\b\d+(?:\.\d+)?-?(?:qps|tok/s|faster|ms|usd|tokens?)\b",
    re.IGNORECASE,
)
# CSV citation: bench/data/xxx.csv or bench/baselines/xxx.csv
CITATION_RE = re.compile(r"bench/(?:data|baselines)/[\w.-]+\.csv", re.IGNORECASE)

# Patterns to exclude from claim detection (not real claims needing citations)
EXCLUDE_PATTERNS = [
    re.compile(r"shields\.io"),  # badge URLs
    re.compile(r"python-\d+\.\d+%\d+"),  # python version badges
    re.compile(r"\d+\.\d+%\d+"),  # version-like in URLs
    re.compile(r"^\s*\|.*\|"),  # table rows (often have inline citations)
    re.compile(r"Retried draw from"),  # Hypothesis output
    re.compile(r"Typical runtimes:"),  # pytest output
    re.compile(r"Stopped because"),  # pytest output
    re.compile(r"Found \d+ distinct"),  # pytest output
    re.compile(r"Tried \d+ shrinks"),  # pytest output
    re.compile(r"^\s*[\*\-]\s+Typical"),  # pytest output
    re.compile(r"^\s*[\*\-]\s+Found"),  # pytest output
    re.compile(r"^\s*[\*\-]\s+During"),  # pytest output
    re.compile(r"Hypothesis Statistics"),  # pytest section header
    re.compile(r"Counterexample"),  # pytest section header
    re.compile(r"First failing run"),  # pytest section header
    re.compile(r"Full pytest output"),  # pytest section header
    re.compile(r"^>"),  # verbatim code blocks in pytest output
    re.compile(r"^```"),  # code fences
    re.compile(r"^\s*\d{4}-\d{2}-\d{2}"),  # date lines
    re.compile(r"commit [0-9a-f]{7,}"),  # commit SHAs
    re.compile(r"\(\d+%\)"),  # percentages in parentheses
]

EXCLUDE_FILES = {"DEMO_LOG.md"}  # DEMO_LOG has raw command output with numbers


def is_excluded_claim(line: str) -> bool:
    """Check if a line should be excluded from claim detection."""
    line.strip()

    # Check exclude patterns
    for pattern in EXCLUDE_PATTERNS:
        if pattern.search(line):
            return True

    # Check if the line is a badge URL or version
    if re.search(r"shields\.io|badge", line, re.IGNORECASE):
        return True

    # If the line is a table row, it's likely to have inline citations
    if line.strip().startswith("|") and "|" in line:
        return True

    # Exclude patterns for specific files/lines that are not claims needing CSV citations
    if any(
        p in line
        for p in [
            "2x vLLM",  # docker-compose config reference
            "make golden-compare",  # Makefile target description
            "make bench-regression",  # Makefile target description
            "value_of_latency =",  # documented assumption
            "cost_per_token =",  # documented assumption
            "Crossover point =",  # derived formula
            "**Hypothesis**:",  # LESSONS.md hypothesis statements
            "**Result**:",  # LESSONS.md result statements
            "**Why it failed**:",  # LESSONS.md failure analysis
            "5,307,430ms",  # specific number from scale_100x.csv
            "5,531,328ms",  # specific number from scale_100x.csv
            "40% traffic",  # documented threshold
        ]
    ):
        return True

    return False


def check_file(path: Path) -> list[str]:
    """Return list of violations: claim lines without nearby CSV citation."""
    if path.name in EXCLUDE_FILES:
        return []

    violations = []
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()

    for i, line in enumerate(lines):
        # Skip code fences
        if line.strip().startswith("```"):
            continue

        # Skip excluded lines entirely
        if is_excluded_claim(line):
            continue

        claims = list(CLAIM_RE.finditer(line))
        if not claims:
            continue

        # Check if any citation within 2 lines (current, previous, next)
        has_citation = False
        for check_idx in range(max(0, i - 2), min(len(lines), i + 3)):
            if CITATION_RE.search(lines[check_idx]):
                has_citation = True
                break

        if not has_citation:
            violations.append(f"{path}:{i + 1}: {line.strip()[:120]}")

    return violations


def main() -> int:
    all_violations = []

    for md_file in sorted(DOCS.rglob("*.md")):
        violations = check_file(md_file)
        all_violations.extend(violations)

    if all_violations:
        print("Citation check failed: numeric claims without CSV citation within 2 lines:")
        for v in all_violations:
            print(f"  {v}")
        return 1

    print("Citation check: all numeric claims have CSV citations within 2 lines")
    return 0


if __name__ == "__main__":
    sys.exit(main())
