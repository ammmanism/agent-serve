#!/usr/bin/env python3
"""Drift check: exactly one score definition in agent_serve/score.py."""

import os
import re
import sys


def main() -> int:
    pattern = re.compile(r"def score\s*\(")
    hits = []
    for root in ["agent_serve", "sim"]:
        for dirpath, _dirnames, filenames in os.walk(root):
            for fn in filenames:
                if fn.endswith(".py"):
                    path = os.path.join(dirpath, fn)
                    try:
                        content = open(path, encoding="utf-8").read()
                        if pattern.search(content):
                            hits.append(path)
                    except Exception as e:
                        print(f"error reading {path}: {e}", file=sys.stderr)
                        return 1
    if len(hits) != 1:
        print(
            f"drift: expected exactly one score definition under "
            f"agent_serve/ and sim/, found {len(hits)}",
            file=sys.stderr,
        )
        for h in hits:
            print(h, file=sys.stderr)
        return 1
    if not any(os.path.normpath(h) == os.path.normpath("agent_serve/score.py") for h in hits):
        print("drift: the single def score must be in agent_serve/score.py", file=sys.stderr)
        return 1
    # Check import
    try:
        with open("sim/strategies.py", encoding="utf-8") as f:
            if "from agent_serve.score import" not in f.read():
                print("drift: sim/strategies.py must import agent_serve.score", file=sys.stderr)
                return 1
    except FileNotFoundError:
        print("drift: sim/strategies.py not found", file=sys.stderr)
        return 1
    print(
        "drift-check: exactly one def score in agent_serve/score.py; "
        "sim imports agent_serve.score"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
