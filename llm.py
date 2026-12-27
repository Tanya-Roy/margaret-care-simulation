"""Thin wrapper around the Groq API: speech-to-text, chat, and JSON chat.

Nothing here knows about Margaret. It is the only file that talks to the network.
Set MARGARET_MOCK=1 to run the whole app with no API key and no network calls.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

MODEL_MAIN = "openai/gpt-oss-120b"
MODEL_FAST = "openai/gpt-oss-20b"
MODEL_STT = "whisper-large-v3-turbo"
REASONING_EFFORT = "low"
MOCK = False

_client = None


class EmptyReply(RuntimeError):
    """The model answered but with no words at all - usually its reasoning used the budget."""


def load_env(path: Path) -> None:
    """Tiny .env reader so we do not need another dependency."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


# Read .env before anything below looks at the environment, so overrides in the file work.
load_env(Path(__file__).parent / ".env")

MODEL_MAIN = os.environ.get("MARGARET_MODEL", MODEL_MAIN)
MODEL_FAST = os.environ.get("MARGARET_MODEL_FAST", MODEL_FAST)
MODEL_STT = os.environ.get("MARGARET_STT_MODEL", MODEL_STT)
REASONING_EFFORT = os.environ.get("MARGARET_REASONING_EFFORT", REASONING_EFFORT).strip().lower()
MOCK = os.environ.get("MARGARET_MOCK") == "1"


def key_present() -> bool:
    return bool(os.environ.get("GROQ_API_KEY", "").strip())


def models() -> dict:
    return {"main": MODEL_MAIN, "fast": MODEL_FAST, "stt": MODEL_STT,
            "reasoning_effort": REASONING_EFFORT}


def _client_or_raise():
    global _client
    if _client is None:
        if not key_present():
            raise RuntimeError(
                "GROQ_API_KEY is not set. Put your key in the .env file next to app.py."
            )
        from groq import Groq

        _client = Groq(api_key=os.environ["GROQ_API_KEY"], timeout=45.0)
    return _client


def friendly_error(exc: Exception) -> str:
    """Turn a Groq exception into a sentence a student can act on."""
    status = getattr(exc, "status_code", None)
    text = str(exc)
    lowered = text.lower()
    if status == 401 or "invalid_api_key" in lowered or "unauthorized" in lowered:
        return ("Groq rejected the API key (401). Open .env next to app.py, check GROQ_API_KEY "
                "holds the whole key with no spaces or quotes, save, and restart the app.")
    if status == 429 or "rate_limit" in lowered or "rate limit" in lowered:
        return ("Groq's rate limit for this key (429). Wait a minute and try again - the free "
                "tier caps tokens per minute.")
    if status == 404 or "model_not_found" in lowered or "does not exist" in lowered:
        return (f"Groq does not serve that model on this key (404). The defaults are "
                f"{MODEL_MAIN}, {MODEL_FAST} and {MODEL_STT}; check any MARGARET_* override "
                f"in .env.")
    if status in (500, 502, 503) or "overloaded" in lowered or "unavailable" in lowered:
        return "Groq was briefly unavailable. Try that turn again."
    if "timed out" in lowered or "timeout" in lowered:
        return "Groq took too long to answer. Try that turn again."
    return f"Groq call failed: {text}"


def _extract_json(text: str) -> dict:
    """Models sometimes wrap JSON in prose or fences. Take the outermost object."""
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text).strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start : end + 1])
        except Exception:
            pass
    return {}


def transcribe(audio: bytes, filename: str = "turn.webm") -> str:
    """Speech to text. Audio is held in memory only and never written to disk."""
    if MOCK:
        return ""
    client = _client_or_raise()
    try:
        result = client.audio.transcriptions.create(
            file=(filename, audio),
            model=MODEL_STT,
            language="en",
            response_format="json",
            temperature=0.0,
        )
    except Exception as exc:
        raise RuntimeError(friendly_error(exc)) from exc
    return (getattr(result, "text", "") or "").strip()


def chat(messages: list[dict], *, model: str | None = None, json_mode: bool = False,
         temperature: float = 0.7, max_tokens: int = 400,
         reasoning_effort: str | None = None) -> str:
    if MOCK:
        return ""
    client = _client_or_raise()
    kwargs = dict(
        model=model or MODEL_MAIN,
        messages=messages,
        temperature=temperature,
        max_completion_tokens=max_tokens,
    )
    effort = REASONING_EFFORT if reasoning_effort is None else reasoning_effort
    if effort:
        # gpt-oss spends part of the token budget thinking. "low" keeps replies quick and
        # leaves room for the words, which is what a spoken turn needs.
        kwargs["reasoning_effort"] = effort
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    last_error: Exception | None = None
    for attempt in range(3):
        try:
            reply = client.chat.completions.create(**kwargs)
            content = (reply.choices[0].message.content or "").strip()
            if content:
                return content
            last_error = EmptyReply(
                "The model returned no words - its reasoning used the whole token budget."
            )
        except Exception as exc:
            last_error = exc
            status = getattr(exc, "status_code", None)
            if status in (429, 500, 502, 503) and attempt < 2:
                time.sleep(1.5 * (attempt + 1))
                continue
            break
        if attempt < 2:
            time.sleep(0.4)
    if isinstance(last_error, EmptyReply):
        raise last_error
    raise RuntimeError(friendly_error(last_error or RuntimeError("unknown error")))


def chat_json(messages: list[dict], *, model: str | None = None,
              temperature: float = 0.2, max_tokens: int = 500) -> dict:
    """Ask for JSON. If the model or account refuses JSON mode, ask again in plain text and
    pull the object out of whatever comes back."""
    try:
        raw = chat(messages, model=model, json_mode=True, temperature=temperature,
                   max_tokens=max_tokens)
    except EmptyReply:
        raise
    except Exception:
        raw = chat(messages, model=model, json_mode=False, temperature=temperature,
                   max_tokens=max_tokens)
    return _extract_json(raw)
