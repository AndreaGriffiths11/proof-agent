"""Integration tests for verifier comment formatting in entrypoint.sh."""
import json
import os
import re
import subprocess
from pathlib import Path


ENTRYPOINT = Path(__file__).resolve().parent.parent / "entrypoint.sh"


def _run_entrypoint(tmp_path, verdict, *, mode, max_length=2000, extra_env=None):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (tmp_path / "verification_prompt.txt").write_text("review\n")
    (bin_dir / "proof-agent-verify-copilot").write_text(
        "#!/bin/sh\n"
        "cat >/dev/null\n"
        "[ \"${VERIFY_EXIT:-0}\" -eq 0 ] || exit \"$VERIFY_EXIT\"\n"
        "printf '%s\\n' \"$VERDICT_OUTPUT\"\n"
    )
    (bin_dir / "proof-agent-parse-verdict").write_text(
        "#!/bin/sh\nprintf 'PASS\\n'\n"
    )
    (bin_dir / "jq").write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        "print(json.dumps({'body': sys.argv[4]}))\n"
    )
    (bin_dir / "curl").write_text(
        "#!/bin/sh\n"
        "cat > \"$CURL_CAPTURE\"\n"
        "printf '{\"id\":1}\\n'\n"
    )
    for executable in bin_dir.iterdir():
        executable.chmod(0o755)

    capture = tmp_path / "posted-comment.json"
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_OUTPUT": str(tmp_path / "github-output"),
        "GITHUB_REPOSITORY": "owner/repo",
        "PR_NUMBER": "1",
        "RUN_URL": "https://github.com/owner/repo/actions/runs/1",
        "INPUT_POST_COMMENT": "true",
        "INPUT_GITHUB_TOKEN": "test-token",
        "INPUT_BLOCK_ON_FAIL": "false",
        "INPUT_COMMENT_MODE": mode,
        "INPUT_MAX_COMMENT_LENGTH": str(max_length),
        "VERDICT_OUTPUT": verdict,
        "CURL_CAPTURE": str(capture),
    }
    for name in (
        "PROOF_AGENT_PROVIDER_BASE_URL",
        "PROOF_AGENT_PROVIDER_TYPE",
        "PROOF_AGENT_FUSION_TIER",
        "PROOF_AGENT_MODEL",
        "PROOF_AGENT_VERIFIER_MODEL",
    ):
        env.pop(name, None)
    env.update(extra_env or {})

    result = subprocess.run(
        ["bash", str(ENTRYPOINT)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(capture.read_text())["body"], result.stdout


def test_truncated_tilde_fence_is_closed_before_comment_suffix(tmp_path):
    verdict = "### PASS\n~~~python\ntruncated code continues\n"
    comment, _ = _run_entrypoint(
        tmp_path,
        verdict,
        mode="full",
        max_length=len("### PASS\n~~~python\ntruncated code"),
    )

    assert "\ntruncated code\n~~~\n\n...*[truncated]*" in comment


def test_wrapper_fence_exceeds_four_backticks_in_verdict(tmp_path):
    verdict = "### PASS\n````python\nsample\n````\n"
    comment, _ = _run_entrypoint(tmp_path, verdict, mode="summary")

    fence_lengths = [
        len(line)
        for line in comment.splitlines()
        if re.fullmatch(r"`+", line)
    ]
    assert fence_lengths == [4, 5, 4, 5]
    assert comment.count("````python") == 2


def test_byok_effective_model_matches_log_and_comment_footer(tmp_path):
    comment, output = _run_entrypoint(
        tmp_path,
        "### PASS\n",
        mode="full",
        extra_env={
            "PROOF_AGENT_PROVIDER_BASE_URL": "https://models.example.com/v1",
            "PROOF_AGENT_PROVIDER_TYPE": "openai",
            "PROOF_AGENT_MODEL": "deployment-model",
            "PROOF_AGENT_VERIFIER_MODEL": "review-model",
        },
    )

    assert "Model: review-model" in output
    assert "with review-model via BYOK" in comment
    assert "deployment-model" not in comment


def test_byok_fallback_does_not_claim_verification_succeeded(tmp_path):
    comment, output = _run_entrypoint(
        tmp_path,
        "### PASS\n",
        mode="full",
        extra_env={
            "PROOF_AGENT_PROVIDER_BASE_URL": "https://models.example.com/v1",
            "VERIFY_EXIT": "1",
        },
    )

    assert "Model: not configured" in output
    assert "Copilot SDK verification failed" in comment
    assert "via BYOK" not in comment
