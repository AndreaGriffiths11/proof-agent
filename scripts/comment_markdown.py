#!/usr/bin/env python3
"""Markdown fence helpers used when formatting verifier comments."""

import re
import sys

_FENCE_OPEN = re.compile(
    r"^(?P<prefix> {0,3}(?:>[ ]{0,3})*)(?P<marker>`{3,}|~{3,})(?P<info>.*)$"
)
_FENCE_CLOSE = re.compile(r"^ {0,3}(?:>[ ]{0,3})*(?P<marker>`+|~+)[ ]*$")


def close_open_fence(text: str) -> str:
    """Append a matching closer if text ends inside a fenced code block."""
    fence = None

    for line in text.splitlines():
        if fence:
            closing = _FENCE_CLOSE.fullmatch(line)
            if (
                closing
                and closing.group("marker")[0] == fence[1][0]
                and len(closing.group("marker")) >= len(fence[1])
            ):
                fence = None
            continue

        opening = _FENCE_OPEN.fullmatch(line)
        if opening:
            marker = opening.group("marker")
            info = opening.group("info")
            if marker[0] != "`" or "`" not in info:
                fence = (opening.group("prefix"), marker)

    if fence is None:
        return text

    prefix, marker = fence
    separator = "" if not text or text.endswith("\n") else "\n"
    return f"{text}{separator}{prefix}{marker}\n"


def safe_fence(text: str) -> str:
    """Choose a backtick fence longer than any run in text."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    return "`" * max(4, longest + 1)


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in {"close-open-fence", "safe-fence"}:
        print("Usage: comment_markdown.py {close-open-fence|safe-fence}", file=sys.stderr)
        return 2

    text = sys.stdin.read()
    result = close_open_fence(text) if sys.argv[1] == "close-open-fence" else safe_fence(text)
    sys.stdout.write(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
