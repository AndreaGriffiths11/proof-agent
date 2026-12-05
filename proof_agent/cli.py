"""Command-line interface for proof-agent tools."""

import os
import sys

from .verifier import (
    VerificationRequest,
    build_verification_prompt,
    parse_verdict,
)


def parse_verdict_cli():
    """Parse verdict from stdin and output verdict type.

    Reads verifier response from stdin, parses it, and prints
    the verdict type (PASS, FAIL, or PARTIAL) to stdout.

    Always exits 0 so that a caller running under ``set -e`` can safely
    capture the verdict in a command substitution — the CLI guarantees a
    usable fallback ("PARTIAL") on any internal error.

    Usage:
        echo "$VERDICT" | proof-agent-parse-verdict
    """
    try:
        response = sys.stdin.read()
        result = parse_verdict(response)
        print(result.verdict.value.upper())
    except Exception as e:
        # Safe fallback: still emit a valid verdict so callers under set -e
        # don't abort on a nonzero exit from the command substitution.
        print("PARTIAL")
        print(f"Error parsing verdict: {e}", file=sys.stderr)
    sys.exit(0)


def build_prompt_cli():
    """Build a verification prompt from environment variables.

    Reads metadata and diff files (not argv or inline string interpolation)
    to avoid per-variable size limits and prevent shell/Python injection.

    Environment variables:
        PROOF_FILES_FILE — file containing changed files, one per line
        PROOF_FILES      — newline-separated list of changed files (fallback)
        PROOF_DIFF_FILE  — path to a file containing the git diff (preferred;
                           avoids the per-variable size limit on Linux)
        PROOF_DIFF       — full git diff output (used when PROOF_DIFF_FILE
                           is unset)
        PROOF_COMMITS_FILE — file containing the commit log (one per line)
        PROOF_COMMITS    — commit log (fallback)

    Writes the built prompt to stdout.

    Usage:
        PROOF_FILES_FILE="$FILES_FILE" PROOF_DIFF_FILE="$DIFF_FILE" \\
            PROOF_COMMITS_FILE="$COMMITS_FILE" proof-agent-build-prompt
    """
    files_file = os.environ.get("PROOF_FILES_FILE")
    if files_file:
        with open(files_file, encoding="utf-8", errors="replace") as f:
            files_raw = f.read()
    else:
        files_raw = os.environ.get("PROOF_FILES", "")
    diff_file = os.environ.get("PROOF_DIFF_FILE")
    if diff_file:
        with open(diff_file, encoding="utf-8", errors="replace") as f:
            diff_text = f.read()
    else:
        diff_text = os.environ.get("PROOF_DIFF", "")
    commits_file = os.environ.get("PROOF_COMMITS_FILE")
    if commits_file:
        with open(commits_file, encoding="utf-8", errors="replace") as f:
            commits = f.read()
    else:
        commits = os.environ.get("PROOF_COMMITS", "")

    files_changed = [line.strip() for line in files_raw.splitlines() if line.strip()]

    request = VerificationRequest(
        original_request=(
            f"Code changes across {len(files_changed)} file(s):\n{commits}"
        ),
        files_changed=files_changed,
        approach=f"Changes made via git commits.\n\nDiff output:\n{diff_text}",
        attempt=1,
        previous_failures=[],
    )

    print(build_verification_prompt(request))
    sys.exit(0)


def main():
    """Main CLI entry point (for future subcommands)."""
    if len(sys.argv) > 1 and sys.argv[1] == "parse-verdict":
        parse_verdict_cli()
    elif len(sys.argv) > 1 and sys.argv[1] == "build-prompt":
        build_prompt_cli()
    else:
        print("Usage: proof-agent {parse-verdict|build-prompt}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
