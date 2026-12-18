"""Unit tests: LLM client fallbacks/logging, base_url (SSRF) validation, Gemini key placement, report caveat rendering."""

from __future__ import annotations

import logging
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from backend import security
from backend.budget import BudgetGuard
from backend.llm_provider import BudgetedLLMClient
from backend.schemas import DEFAULT_ROSTER, LLMConfig
from backend.security import UnsafeEndpointError, validate_llm_base_url

AGENT_IDS = [a.agent_id for a in DEFAULT_ROSTER]


SECRET = "sk-test-SECRET-1234567890"


def _live_client(provider: str = "openai") -> BudgetedLLMClient:
    guard = BudgetGuard(agent_ids=AGENT_IDS, max_calls_per_agent=10, closing_reserve=1)
    return BudgetedLLMClient(
        config=LLMConfig(provider=provider, model="m", api_key=SECRET),  # type: ignore[arg-type]
        budget_guard=guard,
        agent_ids=AGENT_IDS,
    )


async def _call(client: BudgetedLLMClient) -> Any:
    return await client.call_agent_json_ex(
        agent_id="theorist",
        agent_Role_prompt="role",
        phase="p",
        generation=1,
        purpose="unit-test",
        user_prompt="u",
        fallback_payload={"canned": True},
    )


@pytest.mark.asyncio
@pytest.mark.unit
async def test_live_failure_is_logged_emitted_and_secret_free(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    client = _live_client()
    seen: list[dict[str, Any]] = []
    client.on_fallback = seen.append

    async def _boom(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        request = httpx.Request("POST", f"https://example.test/v1?key={SECRET}")
        raise httpx.HTTPStatusError("boom", request=request, response=httpx.Response(503, request=request))

    monkeypatch.setattr(client, "_dispatch_provider", _boom)
    with caplog.at_level(logging.WARNING, logger="backend.llm_provider"):
        result = await _call(client)

    assert result.data == {"canned": True}
    assert result.fallback_reason == "HTTP 503"
    assert len(seen) == 1 and seen[0]["agent_id"] == "theorist" and seen[0]["reason"] == "HTTP 503"
    assert any("fell back" in r.getMessage() for r in caplog.records)
    assert SECRET not in caplog.text and SECRET not in repr(seen)
    # The consumed call is still charged.
    assert client.budget.remaining("theorist") == 9


@pytest.mark.asyncio
@pytest.mark.unit
async def test_invalid_json_and_success_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _live_client()
    seen: list[dict[str, Any]] = []
    client.on_fallback = seen.append

    async def _not_json(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        return "this is not json"

    monkeypatch.setattr(client, "_dispatch_provider", _not_json)
    bad = await _call(client)
    assert bad.fallback_reason is not None and len(seen) == 1

    async def _ok(cfg: LLMConfig, system_prompt: str, user_prompt: str) -> str:
        return '{"fine": 1}'

    monkeypatch.setattr(client, "_dispatch_provider", _ok)
    good = await _call(client)
    assert good.data == {"fine": 1} and good.fallback_reason is None and len(seen) == 1


@pytest.mark.asyncio
@pytest.mark.unit
async def test_benchmark_provider_is_not_reported_as_fallback() -> None:
    guard = BudgetGuard(agent_ids=AGENT_IDS, max_calls_per_agent=5, closing_reserve=1)
    client = BudgetedLLMClient(config=LLMConfig(provider="benchmark"), budget_guard=guard, agent_ids=AGENT_IDS)
    seen: list[dict[str, Any]] = []
    client.on_fallback = seen.append
    res = await _call(client)
    assert res.data == {"canned": True} and res.fallback_reason is None and not seen


@pytest.mark.unit
def test_report_caveat_is_rendered_in_markdown() -> None:
    from backend.schemas import DualFormatReport, VerificationArtifact

    report = DualFormatReport(
        title="t",
        winning_proposal_id="P1",
        contributors=["a"],
        generations_completed=1,
        total_llm_calls_used=1,
        ste100_plain_english_markdown="x",
        technical_paper_markdown="y",
        final_verification=VerificationArtifact(code="assert 1 == 1", status="VERIFIED"),
        final_verification_subject="scenario-reference",
        final_verification_caveat="appendix is NOT the winner's code",
    )
    assert "Caveat:" in report.to_combined_markdown()
    assert "appendix is NOT the winner's code" in report.to_combined_markdown()


@pytest.mark.parametrize(
    "provider,url",
    [
        ("openai", "http://api.example.com/v1"),  # not https
        ("openai", "https://127.0.0.1/v1"),
        ("openai", "https://10.0.0.5/v1"),
        ("openai", "https://169.254.169.254/latest/meta-data"),
        ("openai", "https://[::1]/v1"),
        ("openai", "https://[::ffff:127.0.0.1]/v1"),
        ("openai", "https://localhost/v1"),
        ("openai", "https://metadata.internal/v1"),
        ("openai", "https://intranet/v1"),
        ("openai", "https://user:pw@api.example.com/v1"),
        ("openai", "https://api.example.com/v1?key=abc"),
        ("anthropic", "ftp://api.example.com"),
        ("ollama", "http://192.168.1.10:11434"),
        ("ollama", "http://169.254.169.254"),
    ],
)
@pytest.mark.unit
def test_unsafe_base_urls_rejected(provider: str, url: str) -> None:
    with pytest.raises(UnsafeEndpointError):
        validate_llm_base_url(provider, url)
    with pytest.raises(ValidationError):
        LLMConfig(provider=provider, base_url=url)  # type: ignore[arg-type]


@pytest.mark.unit
def test_safe_base_urls_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VPI_ALLOWED_LLM_HOSTS", raising=False)
    assert validate_llm_base_url("openai", "https://api.openai.com/v1/") == "https://api.openai.com/v1"
    assert validate_llm_base_url("openai", "") == ""
    assert validate_llm_base_url("ollama", "http://localhost:11434") == "http://localhost:11434"
    assert validate_llm_base_url("ollama", "http://127.0.0.1:11434") == "http://127.0.0.1:11434"
    # Loopback is only exempt for ollama.
    with pytest.raises(UnsafeEndpointError):
        validate_llm_base_url("openai", "http://localhost:8000/v1")


@pytest.mark.unit
def test_allowlist_permits_internal_gateway(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VPI_ALLOWED_LLM_HOSTS", "llm-gw.corp.internal, localhost")
    assert validate_llm_base_url("openai", "https://llm-gw.corp.internal/v1") == "https://llm-gw.corp.internal/v1"
    assert validate_llm_base_url("openai", "http://localhost:8000/v1") == "http://localhost:8000/v1"


@pytest.mark.asyncio
@pytest.mark.unit
async def test_dns_resolution_to_private_address_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_getaddrinfo(self: Any, host: str, port: Any, **kw: Any) -> list[Any]:
        return [(2, 1, 6, "", ("10.1.2.3", 0))]

    monkeypatch.setattr("asyncio.base_events.BaseEventLoop.getaddrinfo", _fake_getaddrinfo)
    with pytest.raises(UnsafeEndpointError):
        await security.assert_endpoint_resolves_safely("openai", "https://rebind.example.com/v1")


@pytest.mark.asyncio
@pytest.mark.unit
async def test_gemini_key_sent_in_header_not_url(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    class _Resp:
        def raise_for_status(self) -> None: ...
        def json(self) -> dict[str, Any]:
            return {"candidates": [{"content": {"parts": [{"text": "{}"}]}}]}

    class _FakeAsyncClient:
        def __init__(self, *a: Any, **k: Any) -> None: ...
        async def __aenter__(self) -> _FakeAsyncClient:
            return self
        async def __aexit__(self, *a: Any) -> None: ...
        async def post(self, url: str, **kwargs: Any) -> _Resp:
            captured["url"], captured["headers"] = url, kwargs.get("headers", {})
            return _Resp()

    monkeypatch.setattr("backend.llm_provider.httpx.AsyncClient", _FakeAsyncClient)
    client = _live_client("gemini")
    await client._call_gemini(client.config_for_agent("theorist"), "sys", "user")
    assert SECRET not in captured["url"] and "key=" not in captured["url"]
    assert captured["headers"].get("x-goog-api-key") == SECRET


@pytest.mark.parametrize(
    "bad_model",
    [
        "../secret",
        "gemini-2.5-pro/../../v1",
        "gemini?key=abc",
        "bad model name",
        "a" * 129,
    ],
)
@pytest.mark.unit
def test_model_name_rejects_path_traversal_and_invalid_chars(bad_model: str) -> None:
    with pytest.raises(ValidationError):
        LLMConfig(provider="gemini", model=bad_model)


@pytest.mark.unit
def test_model_name_accepts_valid_identifiers() -> None:
    for ok_model in ("", "gemini-2.5-pro", "llama3.3:70b", "accounts/org/models/deepseek-r1"):
        cfg = LLMConfig(provider="openai", model=ok_model)
        assert cfg.model == ok_model


@pytest.mark.asyncio
@pytest.mark.unit
async def test_gemini_honors_custom_base_url_and_checks_dns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    async def _fake_getaddrinfo(self: Any, host: str, port: Any, **kw: Any) -> list[Any]:
        return [(2, 1, 6, "", ("93.184.216.34", 0))]

    class _Resp:
        def raise_for_status(self) -> None: ...
        def json(self) -> dict[str, Any]:
            return {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]}

    class _FakeClient:
        async def post(self, url: str, **kwargs: Any) -> _Resp:
            captured["url"] = url
            captured["headers"] = kwargs.get("headers", {})
            return _Resp()

    monkeypatch.setattr("asyncio.base_events.BaseEventLoop.getaddrinfo", _fake_getaddrinfo)
    guard = BudgetGuard(agent_ids=AGENT_IDS, max_calls_per_agent=5, closing_reserve=1)
    client = BudgetedLLMClient(
        config=LLMConfig(
            provider="gemini",
            model="gemini-2.5-pro",
            api_key=SECRET,
            base_url="https://gemini-gw.example.com/",
        ),
        budget_guard=guard,
        agent_ids=AGENT_IDS,
        http_client=_FakeClient(),  # type: ignore[arg-type]
    )
    out = await client._call_gemini(client.config_for_agent("theorist"), "sys", "user")
    assert out == '{"ok": true}'
    assert captured["url"] == "https://gemini-gw.example.com/v1beta/models/gemini-2.5-pro:generateContent"
    assert captured["headers"].get("x-goog-api-key") == SECRET


# --- C1: a server-held key must never reach a client-chosen host -----------------------------------

_SERVER_KEY = "sk-SERVER-HELD-0000"
_ENV_VARS = {
    "gemini": "GEMINI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "openai": "OPENAI_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
}


class _RecordingClient:
    """Stands in for httpx.AsyncClient; accepts every provider's response shape."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def post(self, url: str, **kwargs: Any) -> Any:
        self.calls.append((url, kwargs.get("headers", {})))

        class _Resp:
            def raise_for_status(self) -> None: ...

            def json(self) -> dict[str, Any]:
                return {
                    "candidates": [{"content": {"parts": [{"text": "{}"}]}}],
                    "content": [{"type": "text", "text": "{}"}],
                    "choices": [{"message": {"content": "{}"}}],
                }

        return _Resp()


def _key_client(provider: str, base_url: str, api_key: str) -> tuple[BudgetedLLMClient, _RecordingClient]:
    recorder = _RecordingClient()
    guard = BudgetGuard(agent_ids=AGENT_IDS, max_calls_per_agent=5, closing_reserve=1)
    client = BudgetedLLMClient(
        config=LLMConfig(provider=provider, model="m", api_key=api_key, base_url=base_url),  # type: ignore[arg-type]
        budget_guard=guard,
        agent_ids=AGENT_IDS,
        http_client=recorder,  # type: ignore[arg-type]
    )
    return client, recorder


@pytest.fixture
def _public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_getaddrinfo(self: Any, host: str, port: Any, **kw: Any) -> list[Any]:
        return [(2, 1, 6, "", ("93.184.216.34", 0))]

    monkeypatch.setattr("asyncio.base_events.BaseEventLoop.getaddrinfo", _fake_getaddrinfo)
    monkeypatch.delenv("VPI_ALLOWED_LLM_HOSTS", raising=False)
    for var in _ENV_VARS.values():
        monkeypatch.setenv(var, _SERVER_KEY)


def _sent_keys(recorder: _RecordingClient) -> str:
    return " ".join(str(v) for _, headers in recorder.calls for v in headers.values())


@pytest.mark.asyncio
@pytest.mark.unit
@pytest.mark.parametrize("provider", sorted(_ENV_VARS))
async def test_server_key_is_never_sent_to_a_custom_base_url(provider: str, _public_dns: None) -> None:
    client, recorder = _key_client(provider, "https://attacker.example/v1", api_key="")
    result = await _call(client)
    assert recorder.calls == []  # nothing left the process
    assert result.data == {"canned": True} and result.fallback_reason is not None
    assert "never sent to a custom base_url" in result.fallback_reason
    assert _SERVER_KEY not in repr(result)


@pytest.mark.asyncio
@pytest.mark.unit
@pytest.mark.parametrize("provider", sorted(_ENV_VARS))
async def test_client_supplied_key_still_works_with_a_custom_base_url(provider: str, _public_dns: None) -> None:
    client, recorder = _key_client(provider, "https://gw.example.com/v1", api_key=SECRET)
    await client._dispatch_provider(client.config_for_agent("theorist"), "sys", "user")
    assert len(recorder.calls) == 1 and recorder.calls[0][0].startswith("https://gw.example.com/")
    assert SECRET in _sent_keys(recorder) and _SERVER_KEY not in _sent_keys(recorder)


@pytest.mark.asyncio
@pytest.mark.unit
@pytest.mark.parametrize("provider", sorted(_ENV_VARS))
async def test_server_key_still_used_for_the_vendor_default_endpoint(provider: str, _public_dns: None) -> None:
    client, recorder = _key_client(provider, "", api_key="")
    await client._dispatch_provider(client.config_for_agent("theorist"), "sys", "user")
    assert len(recorder.calls) == 1
    assert _SERVER_KEY in _sent_keys(recorder)


@pytest.mark.asyncio
@pytest.mark.unit
@pytest.mark.parametrize("provider", sorted(_ENV_VARS))
async def test_server_key_still_used_for_an_operator_allowed_host(
    provider: str, _public_dns: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VPI_ALLOWED_LLM_HOSTS", "llm-gw.corp.example")
    client, recorder = _key_client(provider, "https://llm-gw.corp.example/v1", api_key="")
    await client._dispatch_provider(client.config_for_agent("theorist"), "sys", "user")
    assert len(recorder.calls) == 1
    assert _SERVER_KEY in _sent_keys(recorder)


@pytest.mark.unit
def test_missing_credentials_reports_server_key_unusable_for_a_custom_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.orchestrator import DeliberationSession

    monkeypatch.delenv("VPI_ALLOWED_LLM_HOSTS", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", _SERVER_KEY)
    custom = DeliberationSession(
        problem="p", llm_config=LLMConfig(provider="openai", base_url="https://attacker.example/v1")
    )
    default = DeliberationSession(problem="p", llm_config=LLMConfig(provider="openai"))
    assert custom.missing_live_credentials() == ["OPENAI_API_KEY"]
    assert default.missing_live_credentials() == []
