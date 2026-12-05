"""Tests for proof_agent.verifier."""
import pytest
from proof_agent.verifier import should_verify, parse_verdict, Verdict
from proof_agent.config import ProofConfig, ThresholdConfig


# --- should_verify ---

class TestShouldVerify:
    def test_under_threshold_skips(self):
        assert should_verify(["a.py", "b.py"]) is False

    def test_at_threshold_verifies(self):
        assert should_verify(["a.py", "b.py", "c.py"]) is True

    def test_above_threshold_verifies(self):
        assert should_verify(["a.py", "b.py", "c.py", "d.py"]) is True

    def test_sensitive_file_always_verifies(self):
        assert should_verify(["src/auth.py"]) is True

    def test_sensitive_dockerfile(self):
        assert should_verify(["Dockerfile"]) is True

    def test_sensitive_env(self):
        assert should_verify([".env.production"]) is True

    def test_never_verify_excluded(self):
        # .gitignore files don't count toward threshold
        assert should_verify([".gitignore", "a.py", "b.py"]) is False

    def test_custom_threshold(self):
        config = ProofConfig(thresholds=ThresholdConfig(min_files_changed=1))
        assert should_verify(["a.py"], config=config) is True

    def test_empty_files(self):
        assert should_verify([]) is False

    def test_loads_yaml_from_cwd_by_default(self, tmp_path, monkeypatch):
        (tmp_path / "proof-agent.yaml").write_text("thresholds:\n  min_files_changed: 1\n")
        monkeypatch.chdir(tmp_path)
        assert should_verify(["a.py"]) is True


# --- parse_verdict ---

class TestParseVerdict:
    def test_pass(self):
        result = parse_verdict("Everything ok\n### PASS\nAll good")
        assert result.verdict == Verdict.PASS

    def test_fail_with_issues(self):
        text = "Review:\n### FAIL\n- Bug in auth.py line 5\n- Missing validation\n### Other"
        result = parse_verdict(text)
        assert result.verdict == Verdict.FAIL
        assert len(result.issues) == 2
        assert "Bug in auth.py line 5" in result.issues[0]

    def test_partial(self):
        result = parse_verdict("Some things\n### PARTIAL\nSome passed")
        assert result.verdict == Verdict.PARTIAL

    def test_no_heading_defaults_partial(self):
        result = parse_verdict("No structured verdict here")
        assert result.verdict == Verdict.PARTIAL

    def test_summary_preserved(self):
        text = "Full response text"
        result = parse_verdict(text)
        assert result.summary == text

    def test_fail_issues_extraction_stops_at_next_heading(self):
        text = "### FAIL\n- issue1\n- issue2\n### Notes\n- not an issue"
        result = parse_verdict(text)
        assert len(result.issues) == 2

    def test_prompt_echo_fail_takes_priority_over_pass(self):
        """A complete FAIL heading must not be overridden by an example PASS."""
        text = """Here's an example of a FAIL verdict:

### FAIL
Critical issues found.

But actually, the code is fine:

### PASS
No security issues found.
Code is safe to merge.
"""
        result = parse_verdict(text)
        assert result.verdict == Verdict.FAIL

    def test_gemma_verdict_format(self):
        """Test Gemma's '### Verdict: PASS' format."""
        text = "Analysis complete.\n\n### Verdict: PASS\n\nNo security issues found."
        result = parse_verdict(text)
        assert result.verdict == Verdict.PASS

    def test_claude_bold_verdict(self):
        """Test Claude's bold-wrapped verdicts."""
        text = "Here's my assessment:\n\n**### PASS**\n\nCode looks secure."
        result = parse_verdict(text)
        assert result.verdict == Verdict.PASS

    def test_wrong_heading_level(self):
        """Test models that use wrong heading levels."""
        text = "Assessment:\n\n## FAIL\n\nFound issues:"
        result = parse_verdict(text)
        assert result.verdict == Verdict.FAIL

    def test_colon_without_bold(self):
        """Test '#### Verdict: FAIL' format."""
        text = "#### Verdict: PARTIAL\n\nSome checks passed."
        result = parse_verdict(text)
        assert result.verdict == Verdict.PARTIAL

    def test_case_insensitive_matching(self):
        """Test that verdict matching is case-insensitive."""
        text = "### verdict: pass\n\nAll good."
        result = parse_verdict(text)
        assert result.verdict == Verdict.PASS

    def test_fail_takes_priority_over_partial_and_pass(self):
        text = """## FAIL
Early fail assessment

### Verdict: PARTIAL
Actually, some things unclear

### PASS
Final decision: all good
"""
        result = parse_verdict(text)
        assert result.verdict == Verdict.FAIL

    def test_partial_takes_priority_over_pass(self):
        assert parse_verdict("### PASS\n### PARTIAL").verdict == Verdict.PARTIAL

    def test_whitespace_handling(self):
        """Test verdict patterns with various whitespace."""
        text = "###    PASS   \n\nWith extra spaces."
        result = parse_verdict(text)
        assert result.verdict == Verdict.PASS

    @pytest.mark.parametrize("trailing", [
        "Use C# pass by ref here",
        "### Pass-by-reference semantics",
        "### PASS: requirements for approval",
    ])
    def test_later_non_verdict_text_does_not_override_fail(self, trailing):
        result = parse_verdict(f"### FAIL\n- bug\n\n{trailing}\n")
        assert result.verdict == Verdict.FAIL

    def test_inline_final_verdict_after_echoed_pass(self):
        text = "Example:\n### PASS\n\nSQL injection in auth.py:42.\n\nFinal verdict: ### FAIL\n"
        assert parse_verdict(text).verdict == Verdict.FAIL

    @pytest.mark.parametrize("later", ["### PASS criteria", "# pass"])
    def test_incomplete_heading_does_not_override_fail(self, later):
        result = parse_verdict(f"### FAIL\n- bug\n\n{later}\n")
        assert result.verdict == Verdict.FAIL

    def test_fenced_verdict_examples_do_not_override_fail(self):
        text = """### FAIL
- bug

```markdown
### PASS
```

~~~markdown
### PASS
~~~
"""
        result = parse_verdict(text)
        assert result.verdict == Verdict.FAIL
        assert result.issues == ["bug"]

    def test_indented_code_fence_does_not_hide_verdict(self):
        result = parse_verdict("    ```markdown\n### FAIL\n")
        assert result.verdict == Verdict.FAIL

    @pytest.mark.parametrize("indent", ["    ", "\t"])
    def test_indented_code_verdict_is_not_accepted(self, indent):
        assert parse_verdict(f"### FAIL\n{indent}### PASS\n").verdict == Verdict.FAIL
        assert parse_verdict(f"{indent}### PASS\n").verdict == Verdict.PARTIAL

    @pytest.mark.parametrize(
        "text",
        [
            "> ```markdown\n> ### FAIL\n> ```\n\n### PASS\n",
            "- ```markdown\n  ### FAIL\n  ```\n\n### PASS\n",
        ],
    )
    def test_quoted_or_list_fenced_fail_takes_priority(self, text):
        assert parse_verdict(text).verdict == Verdict.FAIL

    def test_fence_closer_allows_trailing_tabs_for_issue_extraction(self):
        text = "### FAIL\n```markdown\n- example issue\n```\t\n- real issue\n"
        assert parse_verdict(text).issues == ["real issue"]


# --- ProofConfig.load ---

class TestProofConfigLoad:
    def test_defaults_when_no_file(self, tmp_path):
        config = ProofConfig.load(tmp_path / "nonexistent.yaml")
        assert config.thresholds.min_files_changed == 3

    def test_load_from_yaml(self, tmp_path):
        f = tmp_path / "proof-agent.yaml"
        f.write_text("thresholds:\n  min_files_changed: 5\n")
        config = ProofConfig.load(f)
        assert config.thresholds.min_files_changed == 5

    def test_partial_yaml(self, tmp_path):
        f = tmp_path / "proof-agent.yaml"
        f.write_text("thresholds:\n  always_verify: ['*.sql']\n")
        config = ProofConfig.load(f)
        assert config.thresholds.always_verify == ["*.sql"]
        assert config.thresholds.min_files_changed == 3  # default
