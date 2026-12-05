"""Tests for Copilot SDK verification."""

import asyncio
import os
import sys
from types import SimpleNamespace

import pytest

from proof_agent import copilot_sdk


def test_model_prefers_copilot_model(monkeypatch):
    monkeypatch.setenv("PROOF_AGENT_COPILOT_MODEL", "gpt-5")
    monkeypatch.setenv("PROOF_AGENT_MODEL", "ignored")

    assert copilot_sdk._model() == "gpt-5"


def test_model_falls_back_to_auto(monkeypatch):
    monkeypatch.delenv("PROOF_AGENT_COPILOT_MODEL", raising=False)
    monkeypatch.delenv("PROOF_AGENT_MODEL", raising=False)

    assert copilot_sdk._model() == "auto"


def test_main_requires_prompt(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", _StringIO(""))

    with pytest.raises(SystemExit) as exc_info:
        copilot_sdk.main()

    assert exc_info.value.code == 1
    assert "No verification prompt provided" in capsys.readouterr().err


def test_main_short_circuits_skip(monkeypatch, capsys):
    async def unexpected_verify(_prompt):
        raise AssertionError("SKIP must not create a Copilot session")

    skip = "SKIP: Threshold not met.\nUse --force to verify anyway."
    monkeypatch.setattr("sys.stdin", _StringIO(skip))
    monkeypatch.setattr(copilot_sdk, "verify", unexpected_verify)

    copilot_sdk.main()

    assert capsys.readouterr().out.strip() == skip


def test_github_token_uses_same_precedence(monkeypatch):
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "copilot-token")
    monkeypatch.setenv("GITHUB_TOKEN", "github-token")
    monkeypatch.setenv("GH_TOKEN", "gh-token")

    assert copilot_sdk._github_token() == "copilot-token"


def test_github_token_empty_mapping_ignores_ambient_env(monkeypatch):
    monkeypatch.setenv("COPILOT_GITHUB_TOKEN", "ambient-token")

    assert copilot_sdk._github_token({}) is None


def test_github_token_treats_empty_values_as_absent():
    env = {
        "COPILOT_GITHUB_TOKEN": "",
        "GITHUB_TOKEN": "",
        "GH_TOKEN": "",
    }

    assert copilot_sdk._github_token(env) is None


def test_tokenless_ci_requires_explicit_cli_login(monkeypatch):
    monkeypatch.delenv("COPILOT_GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("PROOF_AGENT_USE_CLI_LOGIN", raising=False)
    monkeypatch.setenv("CI", "true")

    with pytest.raises(RuntimeError, match="requires COPILOT_GITHUB_TOKEN"):
        copilot_sdk._use_logged_in_user(dict(os.environ))


def test_explicit_cli_login_works_in_ci(monkeypatch):
    monkeypatch.delenv("COPILOT_GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.setenv("PROOF_AGENT_USE_CLI_LOGIN", "1")
    monkeypatch.setenv("CI", "true")

    assert copilot_sdk._use_logged_in_user(dict(os.environ)) is True


def test_cli_login_is_default_outside_ci(monkeypatch):
    monkeypatch.delenv("COPILOT_GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("PROOF_AGENT_USE_CLI_LOGIN", raising=False)
    monkeypatch.delenv("CI", raising=False)

    assert copilot_sdk._use_logged_in_user(dict(os.environ)) is True


def test_cli_login_is_allowed_when_ci_is_false(monkeypatch):
    monkeypatch.delenv("COPILOT_GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("PROOF_AGENT_USE_CLI_LOGIN", raising=False)
    monkeypatch.setenv("CI", "false")
    monkeypatch.delenv("COPILOT_HOME", raising=False)

    assert copilot_sdk._use_logged_in_user(dict(os.environ)) is True


@pytest.mark.parametrize(
    ("token", "use_logged_in_user"),
    [("github-token", False), (None, True)],
)
@pytest.mark.parametrize(
    ("copilot_home", "expected_base_directory"),
    [
        (None, os.path.join(os.path.expanduser("~"), ".copilot")),
        ("/tmp/custom-copilot-home", "/tmp/custom-copilot-home"),
    ],
)
def test_verify_derives_auth_from_token(
    monkeypatch, token, use_logged_in_user, copilot_home, expected_base_directory
):
    clients = []
    sent = []
    runtimes = []
    for name in (
        "PROOF_AGENT_PROVIDER_BASE_URL",
        "PROOF_AGENT_FUSION_TIER",
        "PROOF_AGENT_MODEL",
        "PROOF_AGENT_COPILOT_MODEL",
    ):
        monkeypatch.delenv(name, raising=False)

    class FakeSession:
        async def send_and_wait(self, prompt, timeout=None):
            sent.append((prompt, timeout))
            return SimpleNamespace(data=SimpleNamespace(content="### PASS"))

        async def disconnect(self):
            pass

    class FakeClient:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.session_options = None
            clients.append(self)

        async def start(self):
            pass

        async def create_session(self, **kwargs):
            self.session_options = kwargs
            return FakeSession()

        async def stop(self):
            pass

    monkeypatch.setenv("CI", "false")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    if copilot_home is None:
        monkeypatch.delenv("COPILOT_HOME", raising=False)
    else:
        monkeypatch.setenv("COPILOT_HOME", copilot_home)
    if token:
        monkeypatch.setenv("COPILOT_GITHUB_TOKEN", token)
    else:
        monkeypatch.delenv("COPILOT_GITHUB_TOKEN", raising=False)
    def for_inprocess(**kwargs):
        runtimes.append(kwargs)
        return "runtime"

    copilot_module = SimpleNamespace(
        CopilotClient=FakeClient,
        RuntimeConnection=SimpleNamespace(for_inprocess=for_inprocess),
    )
    monkeypatch.setitem(sys.modules, "copilot", copilot_module)

    assert asyncio.run(copilot_sdk.verify("review")) == "### PASS"
    assert clients[0].kwargs["mode"] == "empty"
    assert clients[0].kwargs["runtime"] == "runtime"
    assert runtimes == [
        {"base_directory": expected_base_directory}
    ]
    assert clients[0].kwargs["github"]["use_logged_in_user"] is use_logged_in_user
    assert clients[0].kwargs["github"]["token"] == token
    assert clients[0].session_options["model"] == "auto"
    assert clients[0].session_options["system_message"]["mode"] == "replace"
    assert (
        clients[0].session_options["system_message"]["content"]
        == copilot_sdk.SYSTEM_PROMPT
    )
    assert sent == [("review", copilot_sdk.SEND_TIMEOUT_SECONDS)]


def test_fusion_tier_uses_standard_as_configured():
    assert copilot_sdk._fusion_tier({"PROOF_AGENT_FUSION_TIER": "Standard"}) == "standard"


def test_azure_byok_includes_api_version():
    _, provider = copilot_sdk._byok_provider(
        {
            "PROOF_AGENT_PROVIDER_BASE_URL": "https://resource.openai.azure.com",
            "PROOF_AGENT_PROVIDER_TYPE": "azure",
            "PROOF_AGENT_PROVIDER_AZURE_API_VERSION": "2025-01-01",
            "PROOF_AGENT_MODEL": "deployment",
        }
    )

    assert provider["azure"] == {"api_version": "2025-01-01"}


def test_byok_provider_uses_existing_environment_variables():
    model, provider = copilot_sdk._byok_provider(
        {
            "PROOF_AGENT_PROVIDER_BASE_URL": "https://api.anthropic.com",
            "PROOF_AGENT_PROVIDER_TYPE": "anthropic",
            "PROOF_AGENT_PROVIDER_API_KEY": "secret",
            "PROOF_AGENT_MODEL": "claude-sonnet-4",
        }
    )

    assert model == "claude-sonnet-4"
    assert provider == {
        "name": "proof-agent-byok",
        "type": "anthropic",
        "base_url": "https://api.anthropic.com",
        "api_key": "secret",
    }


@pytest.mark.parametrize(
    ("base_url", "expected"),
    [
        ("https://api.openai.com/v1", "https://api.openai.com/v1"),
        ("http://localhost:11434", "http://localhost:11434/v1"),
        ("http://localhost:11434/v1/", "http://localhost:11434/v1"),
    ],
)
def test_openai_byok_base_url_includes_v1(base_url, expected):
    _, provider = copilot_sdk._byok_provider(
        {
            "PROOF_AGENT_PROVIDER_BASE_URL": base_url,
            "PROOF_AGENT_MODEL": "model",
        }
    )

    assert provider["base_url"] == expected


def test_byok_prefers_verifier_model_and_bearer_token():
    model, provider = copilot_sdk._byok_provider(
        {
            "PROOF_AGENT_PROVIDER_BASE_URL": "https://models.example.com/v1",
            "PROOF_AGENT_PROVIDER_BEARER_TOKEN": "bearer",
            "PROOF_AGENT_PROVIDER_API_KEY": "ignored",
            "PROOF_AGENT_MODEL": "default-model",
            "PROOF_AGENT_VERIFIER_MODEL": "review-model",
        }
    )

    assert model == "review-model"
    assert provider["bearer_token"] == "bearer"
    assert "api_key" not in provider


def test_byok_requires_model():
    with pytest.raises(ValueError, match="PROOF_AGENT_MODEL is required"):
        copilot_sdk._byok_provider(
            {"PROOF_AGENT_PROVIDER_BASE_URL": "https://models.example.com/v1"}
        )


@pytest.mark.parametrize("tier", ["standard", "high", "max"])
def test_fusion_session_options_use_selected_tier(tier):
    assert copilot_sdk._session_options(None, tier) == {
        "model": "fusion",
        "system_message": {"mode": "replace", "content": copilot_sdk.SYSTEM_PROMPT},
        "tools": {"available_tools": []},
        "github": {"capi": {"fusion_tier": tier}},
    }


def test_fusion_tier_rejects_unknown_values():
    with pytest.raises(ValueError, match="standard, high, max"):
        copilot_sdk._fusion_tier({"PROOF_AGENT_FUSION_TIER": "hydrafusion"})


def test_byok_session_disables_capi_and_uses_sdk_provider():
    provider = {
        "name": "proof-agent-byok",
        "type": "openai",
        "base_url": "https://models.example.com/v1",
    }

    assert copilot_sdk._session_options(("deployment", provider), None) == {
        "model": "deployment",
        "system_message": {"mode": "replace", "content": copilot_sdk.SYSTEM_PROMPT},
        "tools": {"available_tools": []},
        "github": {"capi": {"enabled": False}},
        "inference": {
            "default_provider": "proof-agent-byok",
            "providers": [provider],
        },
    }


class _StringIO:
    def __init__(self, data):
        self._data = data

    def read(self):
        return self._data
