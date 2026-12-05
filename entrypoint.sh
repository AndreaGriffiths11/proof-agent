#!/bin/bash
set -e

ACTION_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Random delimiter so verifier text can't close the block and inject other outputs.
set_multiline_output() {
    local name="$1" value="$2" delim
    delim="ghadelim_$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')"
    {
        printf '%s<<%s\n' "$name" "$delim"
        printf '%s\n' "$value"
        printf '%s\n' "$delim"
    } >> "$GITHUB_OUTPUT"
}

# Close an unclosed Markdown fence left open by truncation.
close_open_fence() {
    printf '%s' "$1" | python3 -I "$ACTION_DIR/scripts/comment_markdown.py" close-open-fence
}

markdown_fence() {
    printf '%s' "$1" | python3 -I "$ACTION_DIR/scripts/comment_markdown.py" safe-fence
}

post_pr_comment() {
    local body="$1" response
    if response=$(jq -n --arg body "$body" '{body: $body}' | curl -sS --fail-with-body -X POST \
        -H "Accept: application/vnd.github+json" \
        -H "Authorization: Bearer ${INPUT_GITHUB_TOKEN}" \
        -H "X-GitHub-Api-Version: 2022-11-28" \
        "${GITHUB_API_URL:-https://api.github.com}/repos/$GITHUB_REPOSITORY/issues/$PR_NUMBER/comments" \
        -d @-); then
        echo "✅ Comment posted!"
    else
        echo "::warning::Could not post PR comment"
        printf '%s\n' "$response" | head -5
    fi
}

echo "🤖 Proof Agent — Adversarial Verification"
echo "=========================================="
echo ""

# Read verification prompt
if [ ! -f "verification_prompt.txt" ]; then
    echo "❌ Error: verification_prompt.txt not found"
    exit 1
fi

PROMPT_CONTENT=$(cat verification_prompt.txt)

# Check if this is a SKIP case
if echo "$PROMPT_CONTENT" | grep -q "^SKIP:"; then
    echo "⏭️  Verification skipped (threshold not met)"
    echo "$PROMPT_CONTENT"
    echo ""
    
    VERDICT_TYPE="SKIP"
    VERDICT="$PROMPT_CONTENT"
    
    # Set outputs
    echo "verdict=$VERDICT_TYPE" >> "$GITHUB_OUTPUT"
    set_multiline_output summary "$VERDICT"
    
    # Post as PR comment if requested
    if [ "$INPUT_POST_COMMENT" = "true" ] && [ -n "$PR_NUMBER" ]; then
        echo "💬 Posting skip notice as PR comment..."
        SKIP_REASON=$(printf "%s\n" "$VERDICT" | sed -n '1s/^SKIP:[[:space:]]*//p')
        
        COMMENT_BODY="## 🤖 Proof Agent Verification

⏭️ **SKIPPED**

> $SKIP_REASON

Proof Agent runs when the file-count threshold (default 3) is met or a sensitive file is touched.

To force verification, set \`force: true\` in the action or run \`--force\` from the CLI.

[🔗 View logs]($RUN_URL)"
        
        post_pr_comment "$COMMENT_BODY"
    fi
    
    echo "✨ Verification complete (skipped)!"
    exit 0
fi

echo ""

# Select GitHub Copilot or the SDK's named BYOK provider.
if [ -n "$PROOF_AGENT_PROVIDER_BASE_URL" ]; then
    VERIFIER_MODEL="${PROOF_AGENT_VERIFIER_MODEL:-${PROOF_AGENT_MODEL:-not configured}}"
    echo "🔑 BYOK Mode Enabled"
    echo "   Provider: $PROOF_AGENT_PROVIDER_TYPE"
    # Mask potential credentials in URL
    MASKED_URL=$(echo "$PROOF_AGENT_PROVIDER_BASE_URL" | sed 's/\?.*$//' | sed 's/:[^@]*@/:***@/')
    echo "   Base URL: $MASKED_URL"
    echo "   Model: $VERIFIER_MODEL"
    echo ""
    echo "📝 Running verification via Copilot SDK BYOK..."
else
    COPILOT_MODEL="${PROOF_AGENT_COPILOT_MODEL:-${PROOF_AGENT_MODEL:-auto}}"
    if [ -n "$PROOF_AGENT_FUSION_TIER" ]; then
        COPILOT_MODEL="Fusion (${PROOF_AGENT_FUSION_TIER})"
    fi
    echo "📝 Sending verification prompt via GitHub Copilot SDK ($COPILOT_MODEL)..."
fi

COPILOT_EXIT=0
VERDICT=$(echo "$PROMPT_CONTENT" | proof-agent-verify-copilot 2>&1) || COPILOT_EXIT=$?

if [ "$COPILOT_EXIT" -ne 0 ]; then
    echo "⚠️ Copilot SDK verification failed (exit $COPILOT_EXIT)"
    echo "Error output:"
    echo "$VERDICT"
    echo ""
    echo "Falling back to manual review mode — prompt saved to verification_prompt.txt"
    echo "Review the prompt manually and assign a verdict."
    echo ""
    VERDICT="### PARTIAL\nCopilot SDK verification failed (exit $COPILOT_EXIT).\nError: $VERDICT\n\nSee verification_prompt.txt for the full prompt."
    VERDICT=$(printf '%b' "$VERDICT")
fi

# Save full verdict
echo "$VERDICT" > verdict.txt
echo "$VERDICT"
echo ""

# Parse verdict using the Python CLI (single source of truth)
VERDICT_TYPE=$(echo "$VERDICT" | proof-agent-parse-verdict)

case "$VERDICT_TYPE" in
    PASS)    echo "✅ Verification: PASS" ;;
    FAIL)    echo "❌ Verification: FAIL" ;;
    PARTIAL) echo "⚠️ Verification: PARTIAL" ;;
    *)       VERDICT_TYPE="PARTIAL"; echo "⚠️ Verification: PARTIAL (unexpected parse result)" ;;
esac

# Set outputs
echo "verdict=$VERDICT_TYPE" >> "$GITHUB_OUTPUT"
set_multiline_output summary "$VERDICT"

# Post as PR comment if requested
if [ "$INPUT_POST_COMMENT" = "true" ] && [ -n "$PR_NUMBER" ]; then
    echo ""
    echo "💬 Posting verification result as PR comment..."
    
    # Get comment mode and max length
    COMMENT_MODE="${INPUT_COMMENT_MODE:-collapse}"
    MAX_LENGTH="${INPUT_MAX_COMMENT_LENGTH:-2000}"
    
    # Truncate the analysis before wrapping it, so the fence and <details> stay closed.
    VERDICT_BODY="$VERDICT"
    TRUNCATED=false
    if [ ${#VERDICT_BODY} -gt "$MAX_LENGTH" ]; then
        VERDICT_BODY="${VERDICT_BODY:0:$MAX_LENGTH}"
        TRUNCATED=true
    fi

    # Format verdict for PR comment based on mode.
    VERDICT_FENCE=$(markdown_fence "$VERDICT_BODY")
    case "$COMMENT_MODE" in
        summary)
            VERDICT_SUMMARY=$(close_open_fence "$(echo "$VERDICT_BODY" | head -20)")
            VERDICT_FORMATTED="$VERDICT_SUMMARY

<details>
<summary>Full analysis</summary>

$VERDICT_FENCE
$VERDICT_BODY
$VERDICT_FENCE

[View full output in action logs]($RUN_URL)
</details>"
            ;;
        collapse)
            VERDICT_FIRST_PARA=$(close_open_fence "$(echo "$VERDICT_BODY" | head -10)")
            VERDICT_FORMATTED="$VERDICT_FIRST_PARA

<details>
<summary>📋 Full verification details</summary>

$VERDICT_FENCE
$VERDICT_BODY
$VERDICT_FENCE
</details>

[🔗 View full logs]($RUN_URL)"
            ;;
        *)
            VERDICT_FORMATTED=$(close_open_fence "$VERDICT_BODY")
            ;;
    esac
    
    if [ "$TRUNCATED" = true ]; then
        VERDICT_FORMATTED="$VERDICT_FORMATTED

...*[truncated]* [📋 View full output in action logs]($RUN_URL)"
    fi
    
    # Verdict badge
    case "$VERDICT_TYPE" in
        PASS)    VERDICT_BADGE="✅ **PASS**" ;;
        FAIL)    VERDICT_BADGE="❌ **FAIL**" ;;
        PARTIAL) VERDICT_BADGE="⚠️ **PARTIAL**" ;;
        SKIP)    VERDICT_BADGE="⏭️ **SKIPPED**" ;;
        *)       VERDICT_BADGE="❓ **$VERDICT_TYPE**" ;;
    esac
    
    # Provider info
    PROVIDER_INFO=""
    if [ "$COPILOT_EXIT" -ne 0 ]; then
        PROVIDER_INFO="*Copilot SDK verification failed; review the saved prompt manually.*"
    elif [ -n "$PROOF_AGENT_PROVIDER_BASE_URL" ]; then
        PROVIDER_INFO="*Verified using [Proof Agent](https://github.com/AndreaGriffiths11/proof-agent) with $VERIFIER_MODEL via BYOK*"
    elif [ -n "$PROOF_AGENT_FUSION_TIER" ]; then
        PROVIDER_INFO="*Verified using [Proof Agent](https://github.com/AndreaGriffiths11/proof-agent) with Copilot Fusion (${PROOF_AGENT_FUSION_TIER})*"
    else
        PROVIDER_INFO="*Verified using [Proof Agent](https://github.com/AndreaGriffiths11/proof-agent) with GitHub Copilot*"
    fi
    
    COMMENT_BODY="## 🤖 Proof Agent Verification

$VERDICT_BADGE

$VERDICT_FORMATTED

---
$PROVIDER_INFO"
    
    post_pr_comment "$COMMENT_BODY"
fi

# Block merge if FAIL and block-on-fail is true
if [ "$VERDICT_TYPE" = "FAIL" ] && [ "$INPUT_BLOCK_ON_FAIL" = "true" ]; then
    echo ""
    echo "🚫 Blocking merge due to verification failure"
    exit 1
fi

echo ""
echo "✨ Verification complete!"
