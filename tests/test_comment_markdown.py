"""Tests for Markdown formatting of verifier comments."""
import os
import subprocess
import sys
from pathlib import Path


COMMENT_MARKDOWN = (
    Path(__file__).resolve().parent.parent / "scripts" / "comment_markdown.py"
)


def _run_helper(command, text):
    return subprocess.run(
        [sys.executable, "-I", str(COMMENT_MARKDOWN), command],
        input=text,
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def test_close_open_fence_uses_matching_backtick_length():
    text = "````python\ntruncated code"
    assert _run_helper("close-open-fence", text) == (
        "````python\ntruncated code\n````\n"
    )


def test_close_open_fence_supports_tilde_fences():
    text = "~~~python\ntruncated code"
    assert _run_helper("close-open-fence", text) == (
        "~~~python\ntruncated code\n~~~\n"
    )


def test_close_open_fence_accepts_trailing_tabs():
    text = "~~~python\ncode\n~~~\t\nfooter"
    assert _run_helper("close-open-fence", text) == text


def test_close_open_fence_tracks_list_item_indentation():
    text = "- ```python\n  truncated code"
    assert _run_helper("close-open-fence", text) == (
        "- ```python\n  truncated code\n  ```\n"
    )


def test_close_open_fence_does_not_close_top_level_fence_from_quote():
    text = "~~~python\n> ~~~\ntruncated code"
    assert _run_helper("close-open-fence", text) == (
        "~~~python\n> ~~~\ntruncated code\n~~~\n"
    )


def test_close_open_fence_ends_with_blockquote_container():
    text = "> ```python\n> code\noutside quote"
    assert _run_helper("close-open-fence", text) == text


def test_indented_code_block_is_not_treated_as_open_fence():
    text = "    ```python\ntruncated code"
    assert _run_helper("close-open-fence", text) == text


def test_safe_fence_exceeds_longest_content_run():
    assert _run_helper("safe-fence", "code\n````\n") == "`````"


def test_safe_fence_has_minimum_length():
    assert _run_helper("safe-fence", "plain text") == "````"


def test_fact_check_strips_inline_code_backticks(tmp_path):
    script = Path(__file__).resolve().parent.parent / "scripts" / "fact-check.sh"
    markdown = tmp_path / "claims.md"
    markdown.write_text("See `https://github.com` for details.\n")

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    curl = fake_bin / "curl"
    curl.write_text(
        "#!/bin/sh\n"
        "printf '<%s>\\n' \"$@\" >> \"$CURL_ARGS_LOG\"\n"
        "printf '200'\n"
    )
    curl.chmod(0o755)
    args_log = tmp_path / "curl-args"
    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ['PATH']}",
        "CURL_ARGS_LOG": str(args_log),
    }

    result = subprocess.run(
        ["bash", str(script), str(markdown)],
        capture_output=True,
        text=True,
        env=env,
    )

    assert result.returncode == 0, result.stderr
    assert "URL https://github.com → 200" in result.stdout
    assert "<https://github.com>" in args_log.read_text()
    assert "<https://github.com`>" not in args_log.read_text()
