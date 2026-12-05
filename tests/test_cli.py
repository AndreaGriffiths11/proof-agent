"""Tests for proof_agent.cli."""
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


class TestParseVerdictCLI:
    """Test the proof-agent-parse-verdict CLI command."""
    
    def test_pass_verdict(self):
        """CLI should output PASS for pass verdict."""
        input_text = "Everything ok\n### PASS\nAll good"
        result = subprocess.run(
            [sys.executable, "-m", "proof_agent.cli", "parse-verdict"],
            input=input_text,
            capture_output=True,
            text=True
        )
        assert result.returncode == 0
        assert result.stdout.strip() == "PASS"
    
    def test_fail_verdict(self):
        """CLI should output FAIL for fail verdict."""
        input_text = "Review:\n### FAIL\n- Bug found\n"
        result = subprocess.run(
            [sys.executable, "-m", "proof_agent.cli", "parse-verdict"],
            input=input_text,
            capture_output=True,
            text=True
        )
        assert result.returncode == 0
        assert result.stdout.strip() == "FAIL"
    
    def test_partial_verdict(self):
        """CLI should output PARTIAL for partial verdict."""
        input_text = "Some things\n### PARTIAL\nSome passed"
        result = subprocess.run(
            [sys.executable, "-m", "proof_agent.cli", "parse-verdict"],
            input=input_text,
            capture_output=True,
            text=True
        )
        assert result.returncode == 0
        assert result.stdout.strip() == "PARTIAL"
    
    def test_no_verdict_defaults_partial(self):
        """CLI should output PARTIAL when no structured verdict found."""
        input_text = "No structured verdict here"
        result = subprocess.run(
            [sys.executable, "-m", "proof_agent.cli", "parse-verdict"],
            input=input_text,
            capture_output=True,
            text=True
        )
        assert result.returncode == 0
        assert result.stdout.strip() == "PARTIAL"
    
    def test_prompt_echo_fail_takes_priority(self):
        """A complete FAIL heading takes priority over an example PASS."""
        input_text = """Here's an example of a FAIL verdict:

### FAIL
Critical issues found.

But actually, the code is fine:

### PASS
No security issues found.
Code is safe to merge.
"""
        result = subprocess.run(
            [sys.executable, "-m", "proof_agent.cli", "parse-verdict"],
            input=input_text,
            capture_output=True,
            text=True
        )
        assert result.returncode == 0
        assert result.stdout.strip() == "FAIL"
    
    def test_empty_input_fallback(self):
        """CLI should handle empty input gracefully."""
        result = subprocess.run(
            [sys.executable, "-m", "proof_agent.cli", "parse-verdict"],
            input="",
            capture_output=True,
            text=True
        )
        assert result.returncode == 0
        assert result.stdout.strip() == "PARTIAL"  # Safe fallback

    def test_exception_fallback_exits_zero(self, monkeypatch):
        """Regression: CLI must exit 0 even when parse_verdict raises.

        Under ``set -e``, a nonzero exit from a command substitution aborts
        the caller before it can assign the fallback. The CLI must always
        exit 0 and emit PARTIAL to stdout so the caller keeps running.
        """
        # Invoke the function directly so we can monkeypatch and inspect
        # the SystemExit code, without shelling out.
        from proof_agent import cli

        def boom(_response):
            raise RuntimeError("simulated failure")

        monkeypatch.setattr(cli, "parse_verdict", boom)
        monkeypatch.setattr(sys, "stdin", _StringIO("anything"))

        with pytest.raises(SystemExit) as exc_info:
            cli.parse_verdict_cli()

        assert exc_info.value.code == 0


class TestBuildPromptCLI:
    """Test the proof-agent-build-prompt CLI command."""

    def _run(self, files, diff, commits):
        """Invoke the build-prompt CLI with env vars."""
        env = {
            **os.environ,
            "PROOF_FILES": files,
            "PROOF_DIFF": diff,
            "PROOF_COMMITS": commits,
        }
        return subprocess.run(
            [sys.executable, "-m", "proof_agent.cli", "build-prompt"],
            capture_output=True,
            text=True,
            env=env,
        )

    def test_basic_prompt(self):
        """Builds a prompt containing changed files and diff."""
        result = self._run(
            files="src/auth.py\ntests/test_auth.py\n",
            diff="diff --git a/src/auth.py b/src/auth.py\n+PASSWORD = 'hunter2'\n",
            commits="abc123 add login",
        )
        assert result.returncode == 0
        assert "src/auth.py" in result.stdout
        assert "tests/test_auth.py" in result.stdout
        assert "PASSWORD = 'hunter2'" in result.stdout
        assert "abc123 add login" in result.stdout

    def test_triple_quote_in_diff_does_not_crash(self):
        """Regression: diff containing triple quotes must not break parsing.

        This was the original Python injection bug in scripts/verify.sh —
        a diff that touched a Python docstring would break the inline
        ``python3 -c '''...$DIFF...'''`` call. Passing via env vars makes
        the contents opaque to the Python parser.
        """
        evil_diff = """diff --git a/m.py b/m.py
+def foo():
+    '''docstring with triple quotes'''
+    return 42
"""
        result = self._run(
            files="m.py",
            diff=evil_diff,
            commits="deadbee add module",
        )
        assert result.returncode == 0, result.stderr
        assert "docstring with triple quotes" in result.stdout

    def test_shell_metachars_in_diff_are_safe(self):
        """Regression: $(...), backticks, and $VAR in diff must be inert.

        Proves the env-var pipeline is not re-evaluated by any shell or
        Python parser downstream.
        """
        evil_diff = (
            "diff --git a/x.sh b/x.sh\n"
            "+echo $(whoami)\n"
            "+echo `id`\n"
            "+VAR=${HOME}\n"
            "+''' + __import__('os').system('touch /tmp/pwned') + '''\n"
        )
        result = self._run(
            files="x.sh",
            diff=evil_diff,
            commits="cafef00d add script",
        )
        assert result.returncode == 0
        # The literal text should pass through unchanged — nothing executed.
        assert "$(whoami)" in result.stdout
        assert "__import__" in result.stdout
        assert not os.path.exists("/tmp/pwned"), "injection executed"

    def test_empty_inputs(self):
        """Empty env vars produce a prompt with zero files, no crash."""
        result = self._run(files="", diff="", commits="")
        assert result.returncode == 0
        assert "0 file(s)" in result.stdout

    def test_missing_env_vars(self):
        """Missing env vars are treated as empty strings."""
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in (
                "PROOF_FILES",
                "PROOF_FILES_FILE",
                "PROOF_DIFF",
                "PROOF_DIFF_FILE",
                "PROOF_COMMITS",
                "PROOF_COMMITS_FILE",
            )
        }
        result = subprocess.run(
            [sys.executable, "-m", "proof_agent.cli", "build-prompt"],
            capture_output=True,
            text=True,
            env=env,
        )
        assert result.returncode == 0
        assert "0 file(s)" in result.stdout

    def test_reads_diff_from_file(self, tmp_path):
        diff_file = tmp_path / "diff"
        diff_file.write_text("+from_diff_file = True\n")
        env = {**os.environ, "PROOF_FILES": "a.py", "PROOF_DIFF_FILE": str(diff_file)}
        env.pop("PROOF_DIFF", None)
        result = subprocess.run(
            [sys.executable, "-m", "proof_agent.cli", "build-prompt"],
            capture_output=True,
            text=True,
            env=env,
        )
        assert result.returncode == 0, result.stderr
        assert "from_diff_file = True" in result.stdout

    def test_reads_large_metadata_from_files(self, tmp_path):
        files_file = tmp_path / "files"
        files_file.write_text(f"{'x' * (140 * 1024)}.py\n")
        commits_file = tmp_path / "commits"
        commits_file.write_text(f"abc123 {'y' * (140 * 1024)}\n")
        env = {
            **os.environ,
            "PROOF_FILES_FILE": str(files_file),
            "PROOF_COMMITS_FILE": str(commits_file),
        }
        env.pop("PROOF_FILES", None)
        env.pop("PROOF_COMMITS", None)

        result = subprocess.run(
            [sys.executable, "-m", "proof_agent.cli", "build-prompt"],
            capture_output=True,
            text=True,
            env=env,
        )

        assert result.returncode == 0, result.stderr
        assert f"{'x' * (140 * 1024)}.py" in result.stdout
        assert f"abc123 {'y' * (140 * 1024)}" in result.stdout


VERIFY_SH = Path(__file__).resolve().parent.parent / "scripts" / "verify.sh"


class TestVerifyScript:
    """Run scripts/verify.sh against a throwaway git repo."""

    @pytest.fixture
    def repo(self, tmp_path):
        env = {
            **os.environ,
            "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
        }
        env.pop("INPUT_FORCE", None)

        def git(*args):
            subprocess.run(["git", *args], cwd=tmp_path, env=env, check=True,
                           capture_output=True)

        def commit(files, message):
            for name, content in files.items():
                (tmp_path / name).write_text(content)
            git("add", "-A")
            git("commit", "-qm", message)

        def verify(base):
            return subprocess.run(["bash", str(VERIFY_SH), base], cwd=tmp_path,
                                  env=env, capture_output=True, text=True)

        git("init", "-q", "-b", "main")
        commit({"README": "base\n"}, "base")
        git("checkout", "-qb", "feature")
        return SimpleNamespace(git=git, commit=commit, verify=verify, path=tmp_path)

    def test_missing_base_fails_closed(self, repo):
        repo.commit({"a.py": "1", "b.py": "2", "c.py": "3"}, "work")
        result = repo.verify("origin/does-not-exist")
        assert result.returncode != 0
        assert "fetch-depth: 0" in result.stderr
        assert "SKIP" not in result.stdout

    def test_pr_cannot_raise_its_own_threshold(self, repo):
        repo.commit({
            "proof-agent.yaml": "thresholds:\n  min_files_changed: 99\n",
            "a.py": "1", "b.py": "2",
        }, "loosen rules")
        result = repo.verify("main")
        assert result.returncode == 0, result.stderr
        assert "SKIP" not in result.stdout
        assert "proof-agent.yaml" in result.stdout

    def test_base_config_is_used(self, repo):
        repo.git("checkout", "-q", "main")
        repo.commit({"proof-agent.yaml": "thresholds:\n  min_files_changed: 1\n"}, "config")
        repo.git("checkout", "-qb", "feature2")
        repo.commit({"a.py": "1"}, "one file")
        result = repo.verify("main")
        assert result.returncode == 0, result.stderr
        assert "SKIP" not in result.stdout

    @pytest.mark.parametrize("kind", ["symlink", "directory"])
    def test_invalid_base_config_fails_closed(self, repo, kind):
        repo.git("checkout", "-q", "main")
        config_path = repo.path / "proof-agent.yaml"
        if kind == "symlink":
            config_path.symlink_to("missing-target.yaml")
        else:
            config_path.mkdir()
            (config_path / "nested").write_text("not a file")
        repo.git("add", "proof-agent.yaml")
        repo.git("commit", "-qm", "invalid config")
        repo.git("checkout", "-q", "feature")
        repo.commit({"a.py": "1", "b.py": "2", "c.py": "3"}, "work")

        result = repo.verify("main")

        assert result.returncode != 0
        assert "proof-agent.yaml" in result.stderr
        assert "SKIP" not in result.stdout

    def test_upstream_changes_are_excluded(self, repo):
        repo.commit({"a.py": "1", "b.py": "2", "c.py": "3"}, "work")
        repo.git("checkout", "-q", "main")
        repo.commit({"upstream_only.py": "x"}, "upstream")
        repo.git("checkout", "-q", "feature")
        result = repo.verify("main")
        assert result.returncode == 0, result.stderr
        assert "a.py" in result.stdout
        assert "upstream_only.py" not in result.stdout

    def test_checkout_cannot_shadow_threshold_import(self, repo, tmp_path):
        repo.commit({"a.py": "1", "b.py": "2", "c.py": "3"}, "work")
        shadow = tmp_path / "proof_agent"
        shadow.mkdir()
        (shadow / "__init__.py").write_text("")
        (shadow / "config.py").write_text(
            "class ProofConfig:\n"
            "    @staticmethod\n"
            "    def load(_path):\n"
            "        return None\n"
        )
        (shadow / "verifier.py").write_text(
            "def should_verify(_files, _config):\n"
            "    return False\n"
        )

        result = repo.verify("main")

        assert result.returncode == 0, result.stderr
        assert "SKIP" not in result.stdout
        assert "a.py" in result.stdout


class _StringIO:
    """Tiny stdin stand-in for the monkeypatched exception test."""
    def __init__(self, data):
        self._data = data

    def read(self):
        return self._data
