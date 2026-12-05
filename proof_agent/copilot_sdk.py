"""GitHub Copilot SDK verifier for Proof Agent."""

import asyncio
import os
import sys


SYSTEM_PROMPT = """You are an independent code verifier.

Analyze the provided code changes and give a detailed security and correctness
assessment. Static review only: do not execute commands, read extra files, edit
files, or call tools. Cite specific files, line numbers, and snippets when
assigning a verdict.

End with exactly one structured verdict heading: ### PASS, ### FAIL, or
### PARTIAL.
"""

SEND_TIMEOUT_SECONDS = 300.0
FUSION_TIERS = {"standard", "high", "max"}


def _model() -> str:
    """Return the Copilot SDK model to use for verification."""
    return os.getenv("PROOF_AGENT_COPILOT_MODEL") or os.getenv("PROOF_AGENT_MODEL") or "auto"


def _github_token(env: dict[str, str] | None = None) -> str | None:
    """Return the token used for Copilot SDK verification, if configured."""
    env = dict(os.environ) if env is None else env
    return (
        env.get("COPILOT_GITHUB_TOKEN")
        or env.get("GITHUB_TOKEN")
        or env.get("GH_TOKEN")
    ) or None


def _use_logged_in_user(env: dict[str, str]) -> bool:
    """Select explicit token auth or an interactive Copilot CLI login."""
    if _github_token(env):
        return False
    if (
        env.get("PROOF_AGENT_USE_CLI_LOGIN") == "1"
        or env.get("CI", "").lower() != "true"
    ):
        return True
    raise RuntimeError(
        "Copilot SDK verification requires COPILOT_GITHUB_TOKEN, GITHUB_TOKEN, "
        "or GH_TOKEN in CI. To explicitly use a Copilot CLI login, set "
        "PROOF_AGENT_USE_CLI_LOGIN=1."
    )


def _fusion_tier(env: dict[str, str]) -> str | None:
    """Return a configured Fusion tier or reject unsupported values."""
    tier = env.get("PROOF_AGENT_FUSION_TIER", "").strip().lower()
    if not tier:
        return None
    if tier not in FUSION_TIERS:
        raise ValueError(
            "PROOF_AGENT_FUSION_TIER must be one of: standard, high, max"
        )
    return tier


def _byok_provider(env: dict[str, str]) -> tuple[str, dict] | None:
    """Build SDK provider settings from the existing BYOK environment variables."""
    base_url = env.get("PROOF_AGENT_PROVIDER_BASE_URL")
    if not base_url:
        return None

    model = env.get("PROOF_AGENT_VERIFIER_MODEL") or env.get("PROOF_AGENT_MODEL")
    if not model:
        raise ValueError("PROOF_AGENT_MODEL is required for BYOK mode")

    provider_type = env.get("PROOF_AGENT_PROVIDER_TYPE", "openai").lower()
    if provider_type not in {"openai", "anthropic", "azure"}:
        provider_type = "openai"
    if provider_type == "openai":
        base_url = base_url.rstrip("/")
        if not base_url.endswith("/v1"):
            base_url = f"{base_url}/v1"

    provider = {
        "name": "proof-agent-byok",
        "type": provider_type,
        "base_url": base_url,
    }
    bearer_token = env.get("PROOF_AGENT_PROVIDER_BEARER_TOKEN")
    api_key = env.get("PROOF_AGENT_PROVIDER_API_KEY")
    if bearer_token:
        provider["bearer_token"] = bearer_token
    elif api_key:
        provider["api_key"] = api_key

    if provider_type == "azure":
        provider["azure"] = {
            "api_version": env.get(
                "PROOF_AGENT_PROVIDER_AZURE_API_VERSION", "2024-02-15-preview"
            )
        }

    return model, provider


def _session_options(
    byok: tuple[str, dict] | None, fusion_tier: str | None
) -> dict:
    options = {
        "model": byok[0] if byok else ("fusion" if fusion_tier else _model()),
        "system_message": {"mode": "replace", "content": SYSTEM_PROMPT},
        "tools": {"available_tools": []},
    }
    if byok:
        options["github"] = {"capi": {"enabled": False}}
        options["inference"] = {
            "default_provider": "proof-agent-byok",
            "providers": [byok[1]],
        }
    elif fusion_tier:
        options["github"] = {"capi": {"fusion_tier": fusion_tier}}
    return options


def _runtime_connection():
    from copilot import RuntimeConnection

    base_directory = os.getenv("COPILOT_HOME") or os.path.join(
        os.path.expanduser("~"), ".copilot"
    )
    return RuntimeConnection.for_inprocess(base_directory=base_directory)


async def verify(prompt: str) -> str:
    """Send a verification prompt through the GitHub Copilot SDK."""
    from copilot import CopilotClient

    env = dict(os.environ)
    byok = _byok_provider(env)
    fusion_tier = _fusion_tier(env)
    if byok and fusion_tier:
        raise ValueError("Copilot Fusion cannot be used with a BYOK provider")

    github_options = (
        {"use_logged_in_user": False}
        if byok
        else {
            "token": _github_token(env),
            "use_logged_in_user": _use_logged_in_user(env),
        }
    )
    client = CopilotClient(
        mode="empty", runtime=_runtime_connection(), github=github_options
    )
    await client.start()
    try:
        session = await client.create_session(
            **_session_options(byok, fusion_tier)
        )
        try:
            response = await session.send_and_wait(prompt, timeout=SEND_TIMEOUT_SECONDS)
            content = getattr(getattr(response, "data", None), "content", None)
            if not content:
                raise RuntimeError("Copilot SDK returned no verification content")
            return content
        finally:
            await session.disconnect()
    finally:
        await client.stop()


def main():
    """CLI entry point for Copilot SDK verification."""
    prompt = sys.stdin.read().strip()
    if not prompt:
        print("### PARTIAL\nNo verification prompt provided", file=sys.stderr)
        sys.exit(1)
    if prompt.startswith("SKIP:"):
        print(prompt)
        return

    try:
        print(asyncio.run(verify(prompt)))
    except Exception as e:
        print(f"### PARTIAL\nCopilot SDK verification error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
