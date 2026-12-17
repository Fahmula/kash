"""AI phase A: provider presets, client, Test connection, Settings (docs/AI_PLAN.md)."""

import json

import httpx
import pytest

from kash.owner import OWNER_USER_ID
from kash.services.ai import providers
from kash.services.ai.providers import (
    AIClient,
    AIProviderError,
    Connection,
    check_connection,
    is_plain_http_to_remote,
)
from kash.services.security import decrypt_credentials, encrypt_credentials

KEY = "sk-test-0123456789abcdef"


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def _chat(content: str, usage: dict | None = None) -> httpx.Response:
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": content}}], "usage": usage or {}},
    )


# --- Presets and connection details -------------------------------------------------


def test_fixed_url_presets_ignore_the_address_field() -> None:
    conn = Connection.build("openai", "http://evil.example/v1", "gpt-x", KEY)
    assert conn.base_url == "https://api.openai.com/v1"
    gemini = Connection.build("gemini", "", "gemini-x", KEY)
    assert gemini.base_url.startswith("https://generativelanguage.googleapis.com/")


def test_custom_url_providers_and_validation() -> None:
    ollama = Connection.build("ollama", "http://192.168.1.20:11434/v1/", "llama3", "")
    assert ollama.base_url == "http://192.168.1.20:11434/v1" and ollama.api_key == ""
    assert Connection.build("ollama", "", "llama3", "").base_url == "http://localhost:11434/v1"
    with pytest.raises(AIProviderError, match="address"):
        Connection.build("openai_compatible", "ftp://x", "m", "")
    with pytest.raises(AIProviderError, match="needs an API key"):
        Connection.build("openai", "", "gpt-x", "  ")
    with pytest.raises(AIProviderError, match="provider"):
        Connection.build("nope", "", "m", "")


def test_plain_http_warning_only_for_public_hosts() -> None:
    assert not is_plain_http_to_remote("http://localhost:11434/v1")
    assert not is_plain_http_to_remote("http://192.168.1.20:11434/v1")
    assert not is_plain_http_to_remote("http://ollama.lan:11434/v1")
    assert not is_plain_http_to_remote("https://api.example.com/v1")
    assert is_plain_http_to_remote("http://api.example.com/v1")
    assert is_plain_http_to_remote("http://8.8.8.8/v1")


# --- Client -------------------------------------------------------------------------


async def test_client_sends_key_only_as_bearer_and_parses_json() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "models/gemini-x"}, {"id": "b"}]})
        body = json.loads(request.content)
        assert body["response_format"] == {"type": "json_object"} and body["temperature"] == 0
        return _chat('{"ok": true}', {"prompt_tokens": 12, "completion_tokens": 3})

    conn = Connection.build("openai", "", "gpt-x", KEY)
    async with _client(handler) as http:
        client = AIClient(conn, http)
        assert await client.list_models() == ["b", "gemini-x"]  # "models/" prefix removed
        result = await client.chat_json("system", "user")
    assert result.data == {"ok": True}
    assert (result.prompt_tokens, result.completion_tokens) == (12, 3)
    assert all(r.headers["authorization"] == f"Bearer {KEY}" for r in seen)
    assert {r.url.host for r in seen} == {"api.openai.com"}


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (httpx.Response(401, text=f"bad key {KEY}"), "api.openai.com rejected the API key"),
        (httpx.Response(404), "check the address and model"),
        (httpx.Response(429), "rate-limiting"),
        (httpx.Response(500, text="boom"), "(500: boom)"),
        (httpx.ConnectError("[Errno -3] name resolution"), "Couldn't reach"),
        (httpx.ReadTimeout("slow"), "No answer"),
        (_chat("not json"), "didn't answer with JSON"),
        (_chat("[1, 2]"), "JSON object"),
    ],
)
async def test_client_errors_are_plain_and_never_leak_the_key(failure, message) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if isinstance(failure, Exception):
            raise failure
        return failure

    async with _client(handler) as http:
        with pytest.raises(AIProviderError) as exc:
            await AIClient(Connection.build("openai", "", "gpt-x", KEY), http).chat_json("s", "u")
    assert message in str(exc.value) and KEY not in str(exc.value)


async def test_redirects_are_not_followed_by_default_client(monkeypatch) -> None:
    captured = {}
    real = httpx.AsyncClient

    def spy(**kwargs):
        captured.update(kwargs)
        return real(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})), **kwargs)

    monkeypatch.setattr(providers.httpx, "AsyncClient", spy)
    await AIClient(Connection.build("ollama", "", "m", "")).list_models()
    assert captured["follow_redirects"] is False


# --- Test connection ----------------------------------------------------------------


async def test_check_connection_outcomes() -> None:
    def handler(answer: str):
        def inner(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/models"):
                return httpx.Response(200, json={"data": [{"id": "llama3"}]})
            return _chat(answer)

        return inner

    async with _client(handler('{"ok": true}')) as http:
        ok = await check_connection(Connection.build("ollama", "", "llama3", ""), http)
        missing = await check_connection(Connection.build("ollama", "", "gpt-9", ""), http)
        no_model = await check_connection(Connection.build("ollama", "", "", ""), http)
    assert ok.ok and ok.models == ["llama3"] and "works" in ok.message
    assert not missing.ok and 'no model "gpt-9"' in missing.message
    assert no_model.ok and "choose a model" in no_model.message

    async with _client(handler('{"ok": "maybe"}')) as http:
        odd = await check_connection(Connection.build("ollama", "", "llama3", ""), http)
    assert not odd.ok and "wasn't as expected" in odd.message


# --- Settings page and routes -------------------------------------------------------


def _save(client, **fields):
    data = {
        "ai_provider": "openai",
        "model": "gpt-x",
        "threshold": "90",
    }
    return client.post("/settings/ai", data=data | fields, follow_redirects=False)


def test_ai_is_off_by_default_and_the_card_explains_what_is_sent(client, run, provider) -> None:
    saved = run(provider.settings.get_settings, OWNER_USER_ID)
    assert saved.ai_enabled is False and saved.ai_api_key_encrypted is None
    html = client.get("/settings").text
    assert "AI categorization" in html and "What Kash sends" in html
    toggle = html.split('id="ai" method="post"', 1)[1].split('name="enabled"', 1)[1].split(">")[0]
    assert 'role="switch"' in toggle and "checked" not in toggle


def test_key_is_encrypted_and_never_shown(client, run, provider) -> None:
    resp = _save(client, api_key=KEY, enabled="1")
    assert "notice=AI+settings+saved" in resp.headers["location"]
    saved = run(provider.settings.get_settings, OWNER_USER_ID)
    assert saved.ai_enabled and saved.ai_model == "gpt-x"
    assert KEY not in saved.ai_api_key_encrypted
    assert decrypt_credentials(saved.ai_api_key_encrypted) == KEY

    html = client.get("/settings").text
    assert KEY not in html and "••••cdef" in html

    _save(client, api_key="", enabled="1")  # empty field keeps the saved key
    again = run(provider.settings.get_settings, OWNER_USER_ID)
    assert decrypt_credentials(again.ai_api_key_encrypted) == KEY


def test_only_a_complete_setup_can_be_enabled(client, run, provider) -> None:
    assert "needs+an+API+key" in _save(client, enabled="1").headers["location"]
    assert "choose+a+model" in _save(client, api_key=KEY, model="", enabled="1").headers["location"]
    assert "confidence" in _save(client, threshold="42").headers["location"]
    assert "Unknown" in _save(client, ai_provider="skynet").headers["location"]
    assert run(provider.settings.get_settings, OWNER_USER_ID).ai_enabled is False

    # Saving while off is fine (e.g. to fill things in first).
    _save(client, ai_provider="ollama", base_url="http://192.168.1.20:11434/v1", model="")
    saved = run(provider.settings.get_settings, OWNER_USER_ID)
    assert saved.ai_provider == "ollama" and saved.ai_base_url == "http://192.168.1.20:11434/v1"


def test_threshold_and_advanced_settings(client, run, provider) -> None:
    from kash.services.ai.options import from_stored
    from kash.services.ai.prompt import DEFAULT_INSTRUCTIONS

    html = client.get("/settings").text
    assert '<option value="90" selected>90% (recommended)</option>' in html  # default
    assert (
        "Advanced" in html and "You categorize bank transactions" in html
    )  # built-in prompt shown

    _save(client, threshold="95", temperature="0.2", max_tokens="1500", batch_size="10",
          system_prompt="  Only food.  ", send_examples="1")  # fmt: skip
    saved = run(provider.settings.get_settings, OWNER_USER_ID)
    opts = from_stored(saved.ai_options)
    assert saved.ai_auto_apply_threshold == 0.95
    assert (opts.system_prompt, opts.temperature, opts.max_tokens, opts.batch_size) == (
        "Only food.", 0.2, 1500, 10,
    )  # fmt: skip
    assert opts.send_examples is True

    # The unchanged built-in prompt is not stored (improvements to it reach everyone).
    _save(client, system_prompt=DEFAULT_INSTRUCTIONS)
    saved = run(provider.settings.get_settings, OWNER_USER_ID)
    assert saved.ai_options == {"send_examples": False}  # everything else default

    # A browser sends "\r\n"; that must not turn the default into a custom prompt either.
    _save(client, system_prompt=DEFAULT_INSTRUCTIONS.replace("\n", "\r\n"))
    saved = run(provider.settings.get_settings, OWNER_USER_ID)
    assert saved.ai_options == {"send_examples": False}

    for bad in ({"temperature": "3"}, {"max_tokens": "5"}, {"batch_size": "7"},
                {"temperature": "hot"}):  # fmt: skip
        assert "error=" in _save(client, **bad).headers["location"]


def test_a_stored_copy_of_an_old_default_prompt_follows_the_current_default() -> None:
    from kash.services.ai.options import from_stored
    from kash.services.ai.prompt import PREVIOUS_DEFAULTS

    for old in PREVIOUS_DEFAULTS:
        stored = {"system_prompt": old.replace("\n", "\r\n")}  # as a browser saved it
        assert from_stored(stored).system_prompt is None
    assert from_stored({"system_prompt": "Only food."}).system_prompt == "Only food."
    # The version that said "be conservative" (no guesses) counts too.
    assert any("Be conservative" in old for old in PREVIOUS_DEFAULTS)
    # The version that shipped before bank-generated charges were mentioned counts too.
    assert any(
        "Point Of Sale Withdrawal" in old and "Charges the bank itself" not in old
        for old in PREVIOUS_DEFAULTS
    )


def test_old_never_setting_now_means_the_default_threshold() -> None:
    from kash.services.ai.options import DEFAULT_THRESHOLD, threshold

    assert threshold(None) == DEFAULT_THRESHOLD and threshold(0.85) == 0.85
    assert threshold(0.42) == DEFAULT_THRESHOLD


def test_test_connection_uses_form_values_or_the_saved_key(client, monkeypatch) -> None:
    from kash.web.routes import ai as ai_routes

    calls: list[Connection] = []

    async def fake_check(conn: Connection):
        calls.append(conn)
        return providers.ConnectionCheck(True, "Connection works.", ["gpt-x", "gpt-y"], 0.4)

    monkeypatch.setattr(ai_routes, "check_connection", fake_check)
    _save(client, api_key=KEY)
    html = client.post(
        "/settings/ai/test", data={"ai_provider": "openai", "model": "gpt-x", "api_key": ""}
    ).text
    assert "✓ Connection works." in html and '<option value="gpt-y">' in html
    assert calls[-1].api_key == KEY  # the saved key, since the field was empty
    assert KEY not in html

    n = len(calls)
    bad = client.post(
        "/settings/ai/test",
        data={"ai_provider": "openai_compatible", "base_url": "not a url", "model": "m"},
    ).text
    assert "✕" in bad and "address" in bad and len(calls) == n  # rejected before any request


def test_remove_key_turns_off_providers_that_need_one(client, run, provider) -> None:
    _save(client, api_key=KEY, enabled="1")
    client.post("/settings/ai/key/remove")
    saved = run(provider.settings.get_settings, OWNER_USER_ID)
    assert saved.ai_api_key_encrypted is None and saved.ai_enabled is False


def test_unreadable_saved_key_is_reported(client, run, provider) -> None:
    saved = run(provider.settings.get_settings, OWNER_USER_ID)
    garbage = encrypt_credentials("x", key="another-encryption-key-entirely")
    run(provider.settings.save_settings, saved.model_copy(update={"ai_api_key_encrypted": garbage}))
    assert "can't be read anymore" in client.get("/settings").text


# --- Provider reasons and key hints (OpenRouter report) -----------------------------


async def test_errors_quote_the_providers_reason_without_the_key() -> None:
    body = {"error": {"message": f"Key {KEY} is not valid. User not found.", "code": 401}}

    async with _client(lambda r: httpx.Response(401, json=body)) as http:
        with pytest.raises(AIProviderError) as exc:
            conn = Connection.build("openrouter", "", "openai/gpt-4o-mini", KEY)
            await AIClient(conn, http).chat_json("s", "u")
    message = str(exc.value)
    assert message.startswith("openrouter.ai rejected the API key (401: Key [key] is not valid.")
    assert KEY not in message


async def test_hint_when_the_key_belongs_to_another_provider() -> None:
    async with _client(lambda r: httpx.Response(401, json={"error": {"message": "nope"}})) as http:
        with pytest.raises(AIProviderError, match="looks like an OpenRouter key"):
            await AIClient(Connection.build("openai", "", "m", "sk-or-v1-abc"), http).list_models()
        with pytest.raises(AIProviderError, match="looks like a Google Gemini key"):
            await AIClient(Connection.build("openai", "", "m", "AIzaSyXYZ"), http).list_models()
        with pytest.raises(AIProviderError, match="No API key was entered"):
            conn = Connection.build("openai_compatible", "https://x.example/v1", "m", "")
            await AIClient(conn, http).chat_json("s", "u")


def test_openrouter_preset() -> None:
    conn = Connection.build("openrouter", "https://ignored.example", "openai/gpt-4o-mini", KEY)
    assert conn.base_url == "https://openrouter.ai/api/v1"
    with pytest.raises(AIProviderError, match="OpenRouter needs an API key"):
        Connection.build("openrouter", "", "m", "")
