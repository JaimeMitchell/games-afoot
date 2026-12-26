"""Bounded free-tier chat completions. Only the explicit local Ollama uses loopback HTTP."""
import http.client
import json
import logging
import math
import os
import re
import ssl
import threading
import time
from datetime import datetime, timezone

from .providers import AGENT

LOG = logging.getLogger(__name__)
_lock = threading.Lock()
_until = {}
MAX_REQUEST = 64 * 1024
MAX_RESPONSE = 128 * 1024
COHERE_MONTHLY_LIMIT = 1000
# Install a shared, atomic reservation function (UTC month, limit) before enabling
# Trial. A process-local counter would reset on every Vercel cold start.
reserve_cohere_trial = None

# No environment-provided hosts, ports, paths, proxies or redirect destinations.
# Order preserves the established providers before spending scarce trial calls.
_ENDPOINTS = {
    "mistral": ("api.mistral.ai", "/v1/chat/completions", "MISTRAL_API_KEY"),
    "openrouter": ("openrouter.ai", "/api/v1/chat/completions", "OPENROUTER_API_KEY"),
    "gemini": ("generativelanguage.googleapis.com", "/v1beta/openai/chat/completions", "GEMINI_API_KEY"),
    "groq": ("api.groq.com", "/openai/v1/chat/completions", "GROQ_API_KEY"),
    "cloudflare": ("api.cloudflare.com", "/client/v4/accounts/{account}/ai/v1/chat/completions", "CLOUDFLARE_API_TOKEN"),
    "sambanova": ("api.sambanova.ai", "/v1/chat/completions", "SAMBANOVA_API_KEY"),
    "cohere": ("api.cohere.ai", "/compatibility/v1/chat/completions", "COHERE_API_KEY"),
}
_GATES = {"mistral": "MISTRAL_INCLUDED_API", "gemini": "GEMINI_FREE_TIER", "cohere": "COHERE_TRIAL_ENABLED"}
# Defaults first. Do not discover arbitrary models (including paid ones) on a 404.
_MODELS = {
    "mistral": ("mistral-small-latest",),
    "gemini": ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite"),
    "groq": ("openai/gpt-oss-120b", "openai/gpt-oss-20b", "llama-3.3-70b-versatile", "llama-3.1-8b-instant"),
    "cloudflare": ("@cf/meta/llama-3.3-70b-instruct-fp8-fast",),
    "sambanova": ("gpt-oss-120b", "gemma-4-31B-it"),
    "cohere": ("command-a-03-2025", "command-a-plus-05-2026"),
}
_MODEL_ENV = {"gemini": "GEMINI_MODEL", "groq": "GROQ_FALLBACK_MODEL",
              "sambanova": "SAMBANOVA_MODEL", "cohere": "COHERE_MODEL"}


def _env(name):
    return (os.getenv(name) or "").strip()


def _production():
    return _env("VERCEL_ENV") == "production" or _env("FLASK_ENV") == "production" or (
        _env("VERCEL") == "1" and _env("VERCEL_ENV") not in ("development", "preview")
    )


def local_model():
    if _env("VERCEL") == "1" or _production():
        return ""
    return _env("GAMES_AFOOT_OLLAMA_MODEL")


def _credential(name):
    key = _env(_ENDPOINTS[name][2])
    return key if re.fullmatch(r"[!-~]{1,4096}", key) else None


def _account():
    account = _env("CLOUDFLARE_ACCOUNT_ID")
    return account if re.fullmatch(r"[a-fA-F0-9]{32}", account) else None


def providers():
    """Return only public provider and model names, never credentials or account URLs."""
    rows = []
    if model := local_model():
        rows.append(("ollama", model))
    for name in _ENDPOINTS:
        if not _credential(name) or (name in _GATES and _env(_GATES[name]) != "1"):
            continue
        if name in ("sambanova", "cohere") and _production():
            continue
        if name == "cohere" and not callable(reserve_cohere_trial):
            continue
        if name == "cloudflare" and not _account():
            continue
        if name == "openrouter":
            model = _env("OPENROUTER_FREE_MODEL") or "openrouter/free"
            if model != "openrouter/free" and not re.fullmatch(r"[\w.-]+/[\w.-]+:free", model):
                continue
        else:
            allowed = _MODELS[name]
            model = (_env(_MODEL_ENV[name]) if name in _MODEL_ENV else "") or allowed[0]
            if model not in allowed:
                continue
        rows.append((name, model))
    return rows


def configured():
    return bool(providers())


def _body(name, model, prompt, local_riddle):
    body = {
        "model": model,
        "messages": [
            {"role": "system", "content": "Return only valid JSON. Use only supplied evidence. Never invent facts."},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2, "max_tokens": 2048, "response_format": {"type": "json_object"},
    }
    if local_riddle:
        keys = ["first", "second", "third"]
        body["max_tokens"] = 512
        body["response_format"] = {"type": "json_schema", "json_schema": {
            "name": "riddles", "schema": {
                "type": "object", "properties": {k: {"type": "string"} for k in keys},
                "required": keys, "additionalProperties": False,
            },
        }}
    if name == "openrouter":
        body.update(reasoning={"effort": "none"}, provider={"require_parameters": True})
    if name == "groq" and model.startswith("openai/gpt-oss-"):
        body["reasoning_effort"] = "low"
    return json.dumps(body, ensure_ascii=False).encode()


def _remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError
    return seconds


def _post(name, data, deadline):
    """One request, no redirects/retries. Never read error bodies or log wire data."""
    if not data or len(data) > MAX_REQUEST:
        raise ValueError
    headers = {"Content-Type": "application/json", "User-Agent": AGENT, "Accept-Encoding": "identity"}
    if name == "ollama":
        if not local_model():
            raise ValueError
        conn = http.client.HTTPConnection("127.0.0.1", 11434, timeout=min(1, _remaining(deadline)))
        path = "/v1/chat/completions"
    else:
        host, path, _ = _ENDPOINTS[name]
        key = _credential(name)
        if not key:
            raise ValueError
        if name == "cloudflare":
            account = _account()
            if not account:
                raise ValueError
            path = path.format(account=account)
        headers["Authorization"] = "Bearer " + key
        conn = http.client.HTTPSConnection(host, context=ssl.create_default_context(),
                                           timeout=min(2, _remaining(deadline)))
    try:
        conn.set_debuglevel(0)
        conn.connect()
        sock = conn.sock
        sock.settimeout(_remaining(deadline))
        conn.request("POST", path, body=data, headers=headers)
        sock.settimeout(_remaining(deadline))
        with conn.getresponse() as response:
            if response.status != 200:
                return response.status, None
            if response.length is not None and response.length > MAX_RESPONSE:
                raise ValueError
            raw = bytearray()
            while len(raw) <= MAX_RESPONSE:
                if response.isclosed():
                    break
                sock.settimeout(_remaining(deadline))
                chunk = response.read1(min(16384, MAX_RESPONSE + 1 - len(raw)))
                if not chunk:
                    break
                raw.extend(chunk)
            if len(raw) > MAX_RESPONSE or response.length:
                raise ValueError
            return 200, json.loads(raw)
    finally:
        conn.close()


def _sensitive(text):
    if re.search(r"(?i)\bbearer\s+\S+|\b(?:api[_ -]?key|access[_ -]?token|secret)\s*[:=]", text):
        return True
    return any(value and value in text for value in
               [_account(), *(_credential(name) for name in _ENDPOINTS)])


def _result(raw, response_key, local_riddle):
    choice = raw["choices"][0]
    if choice.get("finish_reason") in ("length", "content_filter"):
        raise ValueError
    content = choice["message"]["content"]
    if isinstance(content, list):
        content = "".join(item["text"] for item in content
                          if isinstance(item, dict) and isinstance(item.get("text"), str))
    content = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", content, flags=re.I)
    result = json.loads(content)
    if local_riddle and "clues" not in result:
        result = {"clues": [result[k] for k in ("first", "second", "third")]}
    items = result[response_key]
    if not isinstance(items, list) or not items or _sensitive(json.dumps(items, ensure_ascii=False)):
        raise ValueError
    return {response_key: items}


def complete(prompt, timeout=8, response_key="clues"):
    if (not isinstance(prompt, str) or not prompt.strip() or len(prompt) > MAX_REQUEST
            or not math.isfinite(timeout) or timeout <= 0 or _sensitive(prompt)):
        return {}
    end = time.monotonic() + timeout
    local_riddle = bool(local_model()) and response_key == "clues"
    with _lock:
        rows = [(name, model) for name, model in providers() if _until.get(name, 0) <= time.monotonic()]
    for index, (name, model) in enumerate(rows):
        remaining = end - time.monotonic()
        if remaining < .25:
            break
        # Reserve time for failover without dividing short hunts into unusable slices.
        seconds = remaining * (.65 if index + 1 < len(rows) else 1)
        deadline = min(end, time.monotonic() + min(20 if name == "ollama" else 12, seconds))
        with _lock:
            # A concurrent batch may have hit a limit since this request started.
            if _until.get(name, 0) > time.monotonic():
                continue
            if name == "cohere":
                _until[name] = time.monotonic() + 60
        status = None
        try:
            data = _body(name, model, prompt, local_riddle and name == "ollama")
            if len(data) > MAX_REQUEST:
                return {}
            if name == "cohere":
                month = datetime.now(timezone.utc).strftime("%Y-%m")
                if reserve_cohere_trial(month, COHERE_MONTHLY_LIMIT) is not True:
                    continue
            status, raw = _post(name, data, deadline)
            if status == 200:
                result = _result(raw, response_key, local_riddle)
                LOG.info("AI response provider=%s", name)
                return result
        except Exception:
            # Transport errors, malformed JSON and quota hooks can contain secrets.
            # Do not propagate, format, chain or attach the original exception.
            pass
        cooldown = 300 if name == "cohere" or status in (401, 402, 403, 404) else 60
        with _lock:
            _until[name] = time.monotonic() + cooldown
        LOG.warning("AI unavailable provider=%s", name)
    return {}
