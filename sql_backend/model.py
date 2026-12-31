"""Lazy, credential-gated providers. No model client is constructed at import."""

import logging
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import SecretStr

from .config import ROOT
from .prompts import ANSWER_SYSTEM_PROMPT, SQL_SYSTEM_PROMPT
from .state import SQLGeneration

load_dotenv(ROOT / ".env")
GEMINI_MODELS = ("gemini-3.5-flash-lite", "gemini-3.6-flash")
MODELS = {"Groq": "openai/gpt-oss-120b", "Gemini": GEMINI_MODELS[0]}
_gemini_model = ContextVar("gemini_model", default=GEMINI_MODELS[0])


def model_name(provider):
    return _gemini_model.get() if provider == "Gemini" else MODELS[provider]


# Never put browser-provided credentials in the environment, graph state or a shared cache.
_session_key: ContextVar[tuple[str, SecretStr] | None] = ContextVar("session_key", default=None)


@contextmanager
def use_credentials(credentials, gemini_model=GEMINI_MODELS[0]):
    if gemini_model not in GEMINI_MODELS:
        raise ValueError("Unsupported Gemini model.")
    selection = _gemini_model.set(gemini_model)
    token = _session_key.set(credentials)
    try:
        yield
    finally:
        _session_key.reset(token)
        _gemini_model.reset(selection)


def configured():
    current = _session_key.get()
    if current:
        return [current[0]]
    return [
        name
        for name, key in [("Groq", "GROQ_API_KEY"), ("Gemini", "GOOGLE_API_KEY")]
        if os.getenv(key)
    ]


def client(provider):
    kwargs = {"model": model_name(provider), "max_retries": 0, "timeout": 30}
    current = _session_key.get()
    if current:
        if provider != current[0]:
            raise ValueError("Provider mismatch.")
        kwargs["api_key"] = current[1].get_secret_value()
    if provider == "Groq":
        from langchain_groq import ChatGroq

        return ChatGroq(**kwargs, temperature=0, max_tokens=2048)
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(**kwargs, vertexai=False, thinking_level="low")


def usage_for(provider, response):
    usage = response.usage_metadata or {}
    amount = None
    if usage:
        try:
            amount = (
                sum(
                    float(os.environ[f"{provider.upper()}_{kind.upper()}_USD_PER_MILLION"])
                    * usage[f"{kind}_tokens"]
                    for kind in ("input", "output")
                )
                / 1_000_000
            )
        except (ValueError, KeyError):
            pass
    return {
        "provider": provider,
        "model": model_name(provider),
        "tokens": usage.get("total_tokens"),
        "cost": amount,
    }


RETRYABLE_STATUS = {500, 502, 503, 504}


def _status_code(exc):
    # LangChain wraps some Google HTTP errors in an SDK-specific exception.
    for _ in range(4):
        if exc is None:
            break
        for attr in ("status_code", "code"):
            code = getattr(exc, attr, None)
            if isinstance(code, int) and 400 <= code <= 599:
                return code
        exc = exc.__cause__
    return None


def _failure_message(provider, code, attempts):
    if code in (401, 403):
        return (
            f"{provider} rejected the key or denied model access. Check permissions and try again."
        )
    if code == 429:
        return f"{provider} rate limit or quota reached. Retry later or switch providers."
    if code == 404:
        return f"{provider} could not find the configured model."
    if code == 400:
        return f"{provider} rejected the key or request. Check your key and model access."
    if code in RETRYABLE_STATUS:
        return f"{provider} returned a server error (HTTP {code}) after {attempts} attempt(s). Try again shortly."
    return f"{provider} is unavailable. Check your connection and retry."


def _invoke(provider, messages, answer):
    model = client(provider)
    if answer:
        raw = model.invoke(messages, timeout=12)
        return raw.text, raw
    options = {"strict": True} if provider == "Groq" else {}
    result = model.with_structured_output(
        SQLGeneration, method="json_schema", include_raw=True, **options
    ).invoke(messages)
    return result["parsed"], result["raw"]


def request(context, *, answer=False):
    messages = [
        SystemMessage(content=ANSWER_SYSTEM_PROMPT if answer else SQL_SYSTEM_PROMPT),
        HumanMessage(content=context),
    ]
    failure = "Live providers unavailable. Connect a key or choose Offline."
    # SQL already succeeded when summarizing. Prefer the local summary over a long retry.
    attempts = 1 if answer else 3
    for provider in configured():
        for attempt in range(1, attempts + 1):
            try:
                response, raw = _invoke(provider, messages, answer)
                if response:
                    return response, usage_for(provider, raw)
                failure = f"{provider} returned an unreadable response. Please retry."
                break
            except Exception as exc:  # noqa: BLE001 - contain SDK errors without exposing credentials
                code = _status_code(exc)
                logging.getLogger(__name__).warning(
                    "%s failed (%s, HTTP %s, attempt %d)",
                    provider,
                    type(exc).__name__,
                    code or "unknown",
                    attempt,
                )
                if code in RETRYABLE_STATUS and attempt < attempts:
                    time.sleep(2 ** (attempt - 1))
                    continue
                failure = _failure_message(provider, code, attempt)
                break
    raise RuntimeError(failure)


def verify_key(provider, key):
    key = key.strip()
    if (
        provider not in MODELS
        or not key
        or not key.isascii()
        or not key.isprintable()
        or " " in key
    ):
        raise ValueError("Paste a single API key with no spaces.")
    credentials = (provider, SecretStr(key))
    with use_credentials(credentials):
        request('{"question":"Hello","database_schema":{},"recent_approved":[]}')
    return credentials
