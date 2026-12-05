#!/usr/bin/env bash
# verify.sh — Auto-extract context for proof-agent verification
# Usage: ./verify.sh [base-ref] [--force]
# Default base-ref: HEAD~1 (last commit)
# --force: bypass file-count threshold and always verify
#
# Outputs a filled verification prompt to stdout.

set -euo pipefail

FORCE=false
BASE="HEAD~1"

# Parse arguments: [base-ref] [--force]
for arg in "$@"; do
  case "$arg" in
    --force) FORCE=true ;;
    *)       BASE="$arg" ;;
  esac
done

# Also honour the INPUT_FORCE env var set by action.yml
if [ "${INPUT_FORCE:-false}" = "true" ]; then
  FORCE=true
fi

# Fail closed: a missing base (shallow clone, typo) must not look like "no changes".
if ! git rev-parse --verify --quiet "$BASE^{commit}" >/dev/null; then
  echo "Error: base ref '$BASE' not found. In GitHub Actions, check out with fetch-depth: 0." >&2
  exit 1
fi

TMP_DIR=$(mktemp -d)
trap 'rm -rf "$TMP_DIR"' EXIT

# Three-dot range: only the changes made since HEAD diverged from BASE.
FILES=$(git diff --name-only "$BASE"...HEAD)
git diff "$BASE"...HEAD > "$TMP_DIR/diff"

# Count
if [ -z "$FILES" ]; then
  FILE_COUNT=0
else
  FILE_COUNT=$(printf '%s\n' "$FILES" | grep -c '.')
fi

# Get commit messages since base
COMMITS=$(git log --oneline "$BASE"..HEAD)

# Read proof-agent.yaml from the base ref so a change can't loosen its own rules.
git show "$BASE:proof-agent.yaml" > "$TMP_DIR/proof-agent.yaml" 2>/dev/null || : > "$TMP_DIR/proof-agent.yaml"

# Determine if verification is needed using the Python package (single source of truth)
# Pipe files over stdin to avoid shell injection from filenames.
if [ "$FORCE" = true ]; then
  SHOULD_VERIFY="true"
else
  SHOULD_VERIFY=$(printf '%s\n' "$FILES" | python3 -I -c "
import sys
from proof_agent.config import ProofConfig
from proof_agent.verifier import should_verify

files = [line.strip() for line in sys.stdin if line.strip()]
print('true' if should_verify(files, ProofConfig.load(sys.argv[1])) else 'false')
" "$TMP_DIR/proof-agent.yaml")
fi

if [ "$SHOULD_VERIFY" = false ]; then
  echo "SKIP: Only $FILE_COUNT file(s) changed, no sensitive files detected."
  echo "Use --force (CLI) or force: true (action) to verify anyway."
  exit 0
fi

# Build the prompt via the CLI. The diff goes through a file (no per-variable
# size limit) and metadata through env vars, so arbitrary diff contents
# (triple quotes, backslashes, ${...}, etc.) cannot break the parser or inject code.
PROOF_FILES="$FILES" \
PROOF_DIFF_FILE="$TMP_DIR/diff" \
PROOF_COMMITS="$COMMITS" \
  proof-agent-build-prompt
