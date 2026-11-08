#!/usr/bin/env bash
# scripts/update_golden.sh — guarded golden baseline updater
#
# REFUSES to run unless:
#   1. Current branch's PR title is EXACTLY "bench: update golden"
#   2. PR body contains a section titled "Justification" with at least 100 chars
#
# This prevents an agent from silently regenerating the baseline after
# "optimizing" the scorer.
#
# Usage: ./scripts/update_golden.sh

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GOLDEN="$REPO_ROOT/bench/baselines/strategy_matrix-golden.csv"
MATRIX="$REPO_ROOT/bench/data/strategy_matrix.csv"

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

log() { echo -e "${GREEN}[update_golden]${NC} $*"; }
warn() { echo -e "${YELLOW}[update_golden]${NC} $*"; }
err() { echo -e "${RED}[update_golden]${NC} $*" >&2; }

# Check if we're in a CI environment with PR info
check_pr_guard() {
    log "Checking PR guard..."

    # Get PR title and body from GitHub CLI (requires gh auth)
    if ! command -v gh >/dev/null 2>&1; then
        err "GitHub CLI (gh) not installed. Cannot verify PR guard."
        err "Install gh: https://cli.github.com/"
        return 1
    fi

    # Get current branch
    BRANCH=$(git rev-parse --abbrev-ref HEAD)
    if [[ "$BRANCH" == "main" ]]; then
        err "Cannot run on main branch directly. Create a PR with title 'bench: update golden'."
        return 1
    fi

    # Get PR number for this branch
    PR_NUM=$(gh pr list --head "$BRANCH" --json number --jq '.[0].number' 2>/dev/null || echo "")
    if [[ -z "$PR_NUM" ]]; then
        err "No open PR found for branch '$BRANCH'."
        err "Create a PR with title exactly 'bench: update golden'."
        return 1
    fi

    # Get PR title
    PR_TITLE=$(gh pr view "$PR_NUM" --json title --jq '.title' 2>/dev/null || echo "")
    REQUIRED_TITLE="bench: update golden"
    if [[ "$PR_TITLE" != "$REQUIRED_TITLE" ]]; then
        err "PR title must be EXACTLY '$REQUIRED_TITLE'"
        err "Current title: '$PR_TITLE'"
        return 1
    fi

    # Get PR body and check for Justification section
    PR_BODY=$(gh pr view "$PR_NUM" --json body --jq '.body' 2>/dev/null || echo "")

    # Extract Justification section (between "## Justification" or "### Justification" and next header)
    JUSTIFICATION=$(echo "$PR_BODY" | awk '
        /^#{2,3} Justification/ { in_section=1; next }
        /^#{1,3} / && in_section { exit }
        in_section { print }
    ' | sed '/^$/d')

    JUSTIFICATION_LEN=${#JUSTIFICATION}
    if [[ $JUSTIFICATION_LEN -lt 100 ]]; then
        err "PR body must contain a 'Justification' section (## Justification or ### Justification)"
        err "with at least 100 characters of explanation."
        err "Current justification length: $JUSTIFICATION_LEN characters"
        return 1
    fi

    log "PR guard passed:"
    log "  Title: '$PR_TITLE'"
    log "  Justification length: $JUSTIFICATION_LEN chars"
    return 0
}

# Regenerate golden baseline
regenerate_golden() {
    log "Regenerating golden baseline..."

    # Run the replay to generate fresh strategy matrix
    cd "$REPO_ROOT"
    uv run python -m replay.matrix

    # Copy to golden baseline
    cp "$MATRIX" "$GOLDEN"

    log "Golden baseline updated: $GOLDEN"
    log "Contents:"
    cat "$GOLDEN"
}

# Main
main() {
    log "=== Golden Baseline Updater ==="

    if ! check_pr_guard; then
        err "PR guard failed. Aborting."
        exit 1
    fi

    regenerate_golden

    log "=== Done ==="
    log "Remember to commit the updated golden baseline:"
    log "  git add $GOLDEN"
    log "  git commit -m 'bench: update golden baseline'"
    log "  git push"
}

main "$@"