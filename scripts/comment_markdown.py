#!/usr/bin/env python3
"""Markdown fence helpers used when formatting verifier comments."""

import re
import sys

_FENCE_OPEN = re.compile(
    r"^ {0,3}(?P<quotes>(?:>[ ]{0,3})*)"
    r"(?P<list>(?:[-+*]|\d{1,9}[.)])[ \t]+)?"
    r"(?P<marker>`{3,}|~{3,})(?P<info>.*)$"
)


def close_open_fence(text: str) -> str:
    """Append a matching closer if text ends inside a fenced code block."""
    fence = None

    for line in text.splitlines():
        if fence:
            quote_depth, list_indent, marker = fence
            initial_spacing = " {0,3}" if quote_depth or not list_indent else ""
            quote_prefix = r"(?:>[ \t]{0,3})" * quote_depth
            list_spacing = (
                rf" {{{list_indent},{list_indent + 3}}}"
                if list_indent
                else r" {0,3}"
            )
            closing = re.fullmatch(
                rf"^{initial_spacing}{quote_prefix}{list_spacing}"
                rf"(?P<marker>`+|~+)[ \t]*$",
                line,
            )
            if closing and closing.group("marker")[0] == marker[0] and len(
                closing.group("marker")
            ) >= len(marker):
                fence = None
                continue

            content = (
                re.sub(r"^ {0,3}", "", line, count=1) if quote_depth else line
            )
            for _ in range(quote_depth):
                quote = re.match(r">[ \t]{0,3}", content)
                if not quote:
                    fence = None
                    break
                content = content[quote.end() :]
            if fence and list_indent and line.strip() and (
                len(content) - len(content.lstrip(" ")) < list_indent
            ):
                fence = None
            if fence:
                continue

        opening = _FENCE_OPEN.fullmatch(line)
        if opening:
            marker = opening.group("marker")
            info = opening.group("info")
            if marker[0] != "`" or "`" not in info:
                fence = (
                    opening.group("quotes").count(">"),
                    len(opening.group("list") or ""),
                    marker,
                )

    if fence is None:
        return text

    quote_depth, list_indent, marker = fence
    separator = "" if not text or text.endswith("\n") else "\n"
    prefix = "> " * quote_depth + " " * list_indent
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
