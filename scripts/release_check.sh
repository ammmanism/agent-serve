#!/usr/bin/env bash
# scripts/release_check.sh — local release gate
#
# Runs all checks that must pass before tagging a release.
# CI's no-claims-without-artifact is the remote gate; this is the local gate.
#
# Usage: ./scripts/release_check.sh

set -euo pipefail

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

log() { echo -e "${GREEN}[release_check]${NC} $*"; }
warn() { echo -e "${YELLOW}[release_check]${NC} $*"; }
err() { echo -e "${RED}[release_check]${NC} $*" >&2; }

# 1. make verify (all checks green)
log "Running make verify..."
if ! make verify; then
    err "make verify failed"
    exit 1
fi
log "make verify: PASS"

# 2. drift-check (nano parity)
log "Running drift-check..."
if ! make drift-check; then
    err "drift-check failed"
    exit 1
fi
log "drift-check: PASS"

# 3. golden-compare (benchmark baseline)
log "Running golden-compare..."
if ! make golden-compare; then
    err "golden-compare failed"
    exit 1
fi
log "golden-compare: PASS"

# 4. Adversary reviews exist
log "Checking adversary reviews..."
for review in \
    "rfc/reviews/adversary-pr-3.md" \
    "rfc/reviews/bench-regression-review.md" \
    "rfc/reviews/demo-gif-review.md" \
    "rfc/reviews/launch-review.md"; do
    if [[ ! -f "$review" ]]; then
        err "Missing adversary review: $review"
        exit 1
    fi
    log "Found: $review"
done
log "Adversary reviews: PASS"

# 5. Every numeric claim in docs/ has a CSV citation within 2 lines
log "Checking numeric claims have CSV citations..."
if ! uv run python scripts/check_citations.py; then
    err "Citation check failed"
    exit 1
fi
log "Citation check: PASS"

log "=== ALL RELEASE CHECKS PASSED ==="
exit 0