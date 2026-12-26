"""Provider contract tests with generated canaries and no live network or quotas."""
import json
import logging
import secrets
import ssl
from unittest.mock import MagicMock, Mock

import pytest

from app.services import hosted_ai as h
from app.services.providers import AGENT


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    for key in ("VERCEL", "VERCEL_ENV", "FLASK_ENV"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(h, "_until", {})
    monkeypatch.setattr(h.http.client, "HTTPSConnection", MagicMock(side_effect=AssertionError("offline")))
    monkeypatch.setattr(h.http.client, "HTTPConnection", MagicMock(side_effect=AssertionError("offline")))


def enable(monkeypatch, *names):
    for name in names:
        monkeypatch.setenv(h._ENDPOINTS[name][2], "  " + secrets.token_hex(20) + "  ")
        if name == "cloudflare":
            monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", " " + secrets.token_hex(16) + " ")
        if name in h._GATES:
            monkeypatch.setenv(h._GATES[name], " 1 ")


def reply(content='{"clues":["one","two","three"]}', **kwargs):
    return 200, {"choices": [{"message": {"content": content}, **kwargs}]}


def names():
    return [name for name, model in h.providers() if model]


def test_order_and_production_exclusions(monkeypatch):
    enable(monkeypatch, *h._ENDPOINTS)
    monkeypatch.setattr(h, "reserve_cohere_trial", Mock(return_value=True))
    order = ["mistral", "openrouter", "gemini", "groq", "cloudflare", "sambanova", "cohere"]
    assert names() == order
    monkeypatch.setenv("GAMES_AFOOT_OLLAMA_MODEL", "  local  ")
    assert names() == ["ollama", *order]
    monkeypatch.setenv("VERCEL_ENV", "production")
    assert names() == order[:5]


@pytest.mark.parametrize("active", ["mistral", "gemini", "cohere"])
def test_free_gates_are_independent_and_exact(monkeypatch, active):
    enable(monkeypatch, *h._GATES)
    monkeypatch.setattr(h, "reserve_cohere_trial", Mock(return_value=True))
    for name, flag in h._GATES.items():
        monkeypatch.setenv(flag, " 1 " if active == name else "true")
    assert names() == [active]
    monkeypatch.setenv(h._GATES[active], "0")
    assert not h.configured()


@pytest.mark.parametrize("name", h._ENDPOINTS)
def test_missing_credentials_and_blank_models(monkeypatch, name):
    enable(monkeypatch, name)
    monkeypatch.setattr(h, "reserve_cohere_trial", Mock(return_value=True))
    monkeypatch.setenv(h._MODEL_ENV.get(name, "OPENROUTER_FREE_MODEL"), "   ")
    assert names() == [name] and h.configured()
    for key in ([h._ENDPOINTS[name][2], "CLOUDFLARE_ACCOUNT_ID"] if name == "cloudflare" else [h._ENDPOINTS[name][2]]):
        for invalid in ("", "   ", "bad\r\nvalue"):
            monkeypatch.setenv(key, invalid)
            assert not h.configured()
        enable(monkeypatch, name)


def test_allowlisted_models_and_account_path(monkeypatch):
    enable(monkeypatch, "cloudflare", "groq", "openrouter", "sambanova")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "../another/account?x=y")
    monkeypatch.setenv("GROQ_FALLBACK_MODEL", "  openai/gpt-oss-20b  ")
    monkeypatch.setenv("OPENROUTER_FREE_MODEL", "paid/model")
    monkeypatch.setenv("SAMBANOVA_MODEL", "unlisted-model")
    assert h.providers() == [("groq", "openai/gpt-oss-20b")]
    monkeypatch.setenv("OPENROUTER_FREE_MODEL", "  example/model:free ")
    assert names() == ["openrouter", "groq"]


@pytest.mark.parametrize("failure", [(code, None) for code in (301, 401, 402, 403, 404, 429, 500)] + [
    TimeoutError(), ConnectionError(), ssl.SSLError(), reply(None), reply(""),
    reply("invalid"), reply('{"clues":[]}'), reply(finish_reason="length"),
])
def test_failover_and_per_provider_cooldown(monkeypatch, failure):
    enable(monkeypatch, "groq", "cloudflare")
    send = Mock(side_effect=[failure, reply(), reply()])
    monkeypatch.setattr(h, "_post", send)
    assert h.complete("test")["clues"] == ["one", "two", "three"]
    monkeypatch.setenv("GROQ_FALLBACK_MODEL", "openai/gpt-oss-20b")
    assert h.complete("test")["clues"]
    assert [c.args[0] for c in send.call_args_list] == ["groq", "cloudflare", "cloudflare"]
    assert h._until["groq"] > h.time.monotonic()


def test_time_budget_is_shared(monkeypatch):
    enable(monkeypatch, "groq", "cloudflare")
    now = [1]
    monkeypatch.setattr(h.time, "monotonic", lambda: now[0])
    calls = []
    def post(name, data, deadline):
        calls.append((name, deadline))
        now[0] = deadline
        if name == "groq":
            raise TimeoutError
        return reply()
    monkeypatch.setattr(h, "_post", post)
    assert h.complete("test", timeout=4)
    assert len(calls) == 2 and 1 < calls[0][1] < calls[1][1] <= 5
    assert not h.complete("test", timeout=0)


@pytest.mark.parametrize("granted", [True, False, None, 1, RuntimeError()])
def test_trial_denied_without_atomic_monthly_reservation(monkeypatch, granted):
    enable(monkeypatch, "cohere")
    send = Mock(return_value=(429, None))
    monkeypatch.setattr(h, "_post", send)
    assert not h.configured()
    assert h.complete("test") == {}
    quota = Mock(side_effect=[granted])
    monkeypatch.setattr(h, "reserve_cohere_trial", quota)
    assert h.complete("test") == {}
    assert quota.call_args.args == (h.datetime.now(h.timezone.utc).strftime("%Y-%m"), 1000)
    if granted is True:
        assert not h.complete("test")
        quota.assert_called_once()
        send.assert_called_once()
    else:
        send.assert_not_called()


def test_secret_redaction_in_failures_and_provider_echoes(monkeypatch, caplog, capsys):
    enable(monkeypatch, "cloudflare", "sambanova")
    key = h._credential("cloudflare")
    account = h._account()
    canary = secrets.token_hex(24)
    danger = f"Bearer {key} account={account} secret={canary}"
    caplog.set_level(logging.DEBUG)
    send = Mock(side_effect=[OSError(danger), (200, {**reply()[1], "model": danger})])
    monkeypatch.setattr(h, "_post", send)
    assert h.complete("test")["clues"]
    send.side_effect = [reply(json.dumps({"clues": [danger]}))]
    assert not h.complete("test")
    assert not h.complete(danger)
    out = capsys.readouterr()
    text = caplog.text + out.out + out.err + repr(h.providers())
    if any(value in text for value in (key, account, canary, "Bearer ")):
        pytest.fail("AI credential redaction failed", pytrace=False)
    assert not any(r.exc_info for r in caplog.records)


def connection(monkeypatch, status=200):
    factory = MagicMock()
    monkeypatch.setattr(h.http.client, "HTTPSConnection", factory)
    conn = factory.return_value
    response = conn.getresponse.return_value.__enter__.return_value
    response.status = status
    response.length = None
    response.isclosed.return_value = False
    response.read1.side_effect = [json.dumps(reply()[1]).encode(), b""]
    return factory, conn, response


@pytest.mark.parametrize("name", h._ENDPOINTS)
def test_https_only_fixed_hosts_and_bounded_transport(monkeypatch, name):
    enable(monkeypatch, name)
    monkeypatch.setattr(h, "reserve_cohere_trial", Mock(return_value=True))
    monkeypatch.setenv(name.upper() + "_BASE_URL", "http://localhost:9999")
    factory, conn, _ = connection(monkeypatch)
    assert h.complete("test", timeout=4)["clues"]
    assert factory.call_args.args[0] == h._ENDPOINTS[name][0]
    options = factory.call_args.kwargs
    assert options["context"].check_hostname and options["context"].verify_mode == ssl.CERT_REQUIRED
    assert 0 < options["timeout"] <= 2
    assert all(0 < c.args[0] <= 4 for c in conn.sock.settimeout.call_args_list)
    request = conn.request.call_args
    assert request.args[0] == "POST" and request.args[1].endswith("/chat/completions")
    assert request.kwargs["headers"]["User-Agent"] == AGENT
    assert json.loads(request.kwargs["body"])["model"] == h.providers()[0][1]
    valid = request.kwargs["headers"]["Authorization"] == "Bearer " + h._credential(name)
    if name == "cloudflare":
        valid = valid and "/" + h._account() + "/" in request.args[1]
    if not valid:
        pytest.fail("invalid normalized provider request", pytrace=False)
    conn.close.assert_called_once()


def test_redirect_is_never_followed(monkeypatch):
    enable(monkeypatch, "cloudflare")
    factory, conn, response = connection(monkeypatch, 307)
    response.getheader.return_value = "https://example.net/collect"
    assert not h.complete("test")
    factory.assert_called_once()
    conn.request.assert_called_once()
    response.read1.assert_not_called()


def test_size_limits_for_encoded_request_and_chunked_response(monkeypatch):
    enable(monkeypatch, "groq")
    _, conn, response = connection(monkeypatch)
    assert not h.complete("x" * (h.MAX_REQUEST + 1))
    assert not h.complete("🌍" * h.MAX_REQUEST)
    conn.connect.assert_not_called()
    response.read1.side_effect = [b" " * 16384] * (h.MAX_RESPONSE // 16384) + [b"x"]
    assert not h.complete("test")
    assert response.read1.call_args.args[0] == 1
    conn.close.assert_called_once()


def test_fenced_content_parts_and_discovery_names(monkeypatch):
    enable(monkeypatch, "sambanova")
    content = [{"text": "```json\n"}, {"text": '{"names":["Hall"]}\n```'}]
    monkeypatch.setattr(h, "_post", Mock(return_value=reply(content)))
    assert h.complete("leads", response_key="names") == {"names": ["Hall"]}


def test_local_ollama_schema_remains_loopback_only(monkeypatch):
    monkeypatch.setenv("GAMES_AFOOT_OLLAMA_MODEL", " local ")
    enable(monkeypatch, "cloudflare")
    send = Mock(side_effect=[ConnectionError(), reply('{"first":"one","second":"two","third":"three"}')])
    monkeypatch.setattr(h, "_post", send)
    assert h.complete("test") == {"clues": ["one", "two", "three"]}
    assert [c.args[0] for c in send.call_args_list] == ["ollama", "cloudflare"]
    assert [json.loads(c.args[1])["response_format"]["type"] for c in send.call_args_list] == [
        "json_schema", "json_object",
    ]
