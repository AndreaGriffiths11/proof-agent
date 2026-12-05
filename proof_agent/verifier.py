"""
Core verification logic.

Determines whether work needs verification, builds verification prompts,
and parses verifier responses.
"""

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from .config import ProofConfig


class Verdict(Enum):
    """Possible verification outcomes."""
    PASS = "pass"
    FAIL = "fail"
    PARTIAL = "partial"


@dataclass
class VerificationRequest:
    """Everything the verifier needs to review."""
    original_request: str
    files_changed: list[str]
    approach: str
    previous_failures: list[str] = field(default_factory=list)
    attempt: int = 1


@dataclass
class VerificationResult:
    """The verifier's verdict and evidence."""
    verdict: Verdict
    summary: str
    issues: list[str] = field(default_factory=list)
    unverifiable: list[str] = field(default_factory=list)


def should_verify(
    files_changed: list[str],
    config: Optional[ProofConfig] = None,
) -> bool:
    """Determine if work requires verification.

    Returns True if:
    - Any file matches always_verify patterns, OR
    - Number of non-excluded files >= min_files_changed threshold
    """
    if config is None:
        config = ProofConfig.load()

    # Check always_verify first
    for f in files_changed:
        if config.matches_always_verify(f):
            return True

    # Count files excluding never_verify
    significant = [f for f in files_changed if not config.matches_never_verify(f)]
    return len(significant) >= config.thresholds.min_files_changed


def build_verification_prompt(request: VerificationRequest) -> str:
    """Build the prompt for the verifier agent.

    Optimized for small models: concise, direct, task-focused.
    """
    files_list = "\n".join(f"- `{f}`" for f in request.files_changed)

    previous = ""
    if request.previous_failures:
        items = "\n".join(f"- {f}" for f in request.previous_failures)
        previous = f"\n\n**Previous Issues (Attempt {request.attempt}):**\n{items}\n\nCheck these FIRST, then review all code."

    return f"""You are a security auditor. Find ALL vulnerabilities in this code diff.

**Request:** {request.original_request}
**Files:** {files_list}
**Approach:** {request.approach}{previous}

**Find these issues:**
- SQL injection (string formatting in queries)
- Hardcoded secrets (API keys, passwords)
- Authentication bypasses
- Path traversal vulnerabilities
- Command injection
- Exposed credentials in logs
- Missing input validation
- Insecure cryptography

**For each issue found:**
- **File:** path/file.js, **Line:** X
- **Issue:** Brief description
- **Code:** `problematic code snippet`
- **Severity:** CRITICAL/HIGH/MEDIUM

**Conclude with exactly ONE of:** ### PASS, ### FAIL, or ### PARTIAL

**Review the actual diff. Be specific. Cite exact code. The author CANNOT verify their own work. Default to FAIL if you find ANY critical security issue.**"""


# Match complete verdict headings, not headings that merely begin with a verdict
# word. A single # is intentionally excluded so prose such as "# pass" cannot
# override an earlier verdict.
_VERDICT_HEADING = re.compile(
    r"^(?: {0,3}>[ \t]?)* {0,3}(?:final[ \t]+verdict[ \t]*:[ \t]*)?"
    r"\*{0,2}[ \t]*#{2,6}[ \t]*(?:verdict[ \t]*:[ \t]*)?"
    r"(pass|fail|partial)(?P<suffix>.*?)[ \t]*\*{0,2}[ \t]*$",
    re.IGNORECASE,
)
_VERDICT_DECORATION = re.compile(
    r"(?:[ \t]+#+)?[ \t]*(?:✅|❌|⚠️)?[ \t]*"
)
_FENCE_OPEN = re.compile(r"^ {0,3}(?:>[ ]{0,3})*(`{3,}|~{3,})(.*)$")
_FENCE_CLOSE = re.compile(r"^ {0,3}(?:>[ ]{0,3})*(`+|~+)[ \t]*$")


def _lines_outside_fenced_blocks(response: str) -> list[str]:
    """Return Markdown lines outside fenced code blocks."""
    visible_lines = []
    fence: tuple[str, int] | None = None

    for line in response.splitlines():
        if fence:
            closing = _FENCE_CLOSE.fullmatch(line)
            if (
                closing
                and closing.group(1)[0] == fence[0]
                and len(closing.group(1)) >= fence[1]
            ):
                fence = None
            continue

        opening = _FENCE_OPEN.fullmatch(line)
        if opening:
            marker, info = opening.groups()
            if marker[0] != "`" or "`" not in info:
                fence = (marker[0], len(marker))
                continue

        visible_lines.append(line)

    return visible_lines


def parse_verdict(response: str) -> VerificationResult:
    """Parse a verifier's response into a structured result.

    Any complete FAIL heading takes priority, followed by PARTIAL and PASS.
    This fails closed when examples or quoted/fenced headings are present.
    Indented code headings are excluded; fences are not needed to select a
    verdict. Issues and unverifiable items are extracted outside fenced blocks.
    """
    visible_lines = _lines_outside_fenced_blocks(response)
    matches = []
    for line in response.splitlines():
        if line.startswith("\t") or line.startswith("    "):
            continue
        match = _VERDICT_HEADING.fullmatch(line)
        if match and _VERDICT_DECORATION.fullmatch(match.group("suffix")):
            matches.append(Verdict(match.group(1).lower()))
    verdict = next(
        (candidate for candidate in (Verdict.FAIL, Verdict.PARTIAL, Verdict.PASS)
         if candidate in matches),
        Verdict.PARTIAL,
    )

    # Extract issues (lines starting with - after FAIL section)
    issues: list[str] = []
    in_fail = False
    for line in visible_lines:
        if "FAIL" in line and "#" in line:
            in_fail = True
            continue
        if in_fail and line.strip().startswith("-"):
            issues.append(line.strip().lstrip("- "))
        if in_fail and line.strip().startswith("#"):
            in_fail = False

    # Extract unverifiable items (for PARTIAL)
    unverifiable: list[str] = []
    in_unverified = False
    for line in visible_lines:
        if "could not be verified" in line.lower() or "unverifiable" in line.lower():
            in_unverified = True
            continue
        if in_unverified and line.strip().startswith("-"):
            unverifiable.append(line.strip().lstrip("- "))
        if in_unverified and line.strip().startswith("#"):
            in_unverified = False

    return VerificationResult(
        verdict=verdict,
        summary=response,
        issues=issues,
        unverifiable=unverifiable,
    )
