"""Free text models, tried in order: Gemini, Groq, then Pollinations (needs no key)."""
from __future__ import annotations

import json
import random
import time

import requests

from .core import YtosError, env


def _gemini(prompt: str) -> str:
    last = None
    for model in (env("GEMINI_MODEL") or "gemini-3.7-flash", env("GEMINI_FALLBACK_MODEL") or "gemini-3.5-flash-lite"):
        try:
            res = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                headers={"x-goog-api-key": env("GEMINI_API_KEY")},
                json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"responseMimeType": "application/json"}},
                timeout=240,
            )
        except requests.RequestException as error:  # busy: the lighter model may still answer
            last = f"{model}: {type(error).__name__}"
            continue
        if res.ok:
            return "".join(p.get("text", "") for p in res.json()["candidates"][0]["content"]["parts"])
        last = f"{model}: HTTP {res.status_code}"
    raise RuntimeError(last)


def _chat(url: str, model: str, prompt: str, token: str, **extra) -> str:
    res = requests.post(
        url, headers={"Authorization": f"Bearer {token}"} if token else {},
        json={"model": model, "messages": [{"role": "user", "content": prompt}], "response_format": {"type": "json_object"}, **extra},
        timeout=180,
    )
    res.raise_for_status()
    return res.json()["choices"][0]["message"]["content"]


def _groq(prompt: str) -> str:
    return _chat("https://api.groq.com/openai/v1/chat/completions", env("GROQ_MODEL") or "llama-3.3-70b-versatile", prompt, env("GROQ_API_KEY"))


def _pollinations(prompt: str) -> str:
    return _chat("https://text.pollinations.ai/openai", env("POLLINATIONS_TEXT_MODEL") or "openai", prompt, env("POLLINATIONS_TOKEN"),
                 seed=random.randrange(10**6))  # without a seed it repeats its last answer


def keyless() -> bool:
    return not (env("GEMINI_API_KEY") or env("GROQ_API_KEY"))


def ask_json(prompt: str, check=lambda data: data, attempts: int = 2):
    """First provider whose JSON passes `check` wins; check errors are fed back for the retry."""
    providers = [("Gemini", _gemini)] * bool(env("GEMINI_API_KEY")) + [("Groq", _groq)] * bool(env("GROQ_API_KEY"))
    providers.append(("Pollinations", _pollinations))
    errors = []
    for name, call in providers:
        feedback = ""
        for attempt in range(attempts):
            if attempt:
                time.sleep(45)  # free services limit how often you may ask
            try:
                text = call(prompt + feedback)
                result = check(json.JSONDecoder(strict=False).raw_decode(text[text.index("{"):])[0])
                print(f"Text from {name}")
                return result
            except (requests.RequestException, RuntimeError, ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
                reason = str(error)[:300].replace(env("GEMINI_API_KEY") or "\0", "***")
                errors.append(f"{name}: {reason}")
                print(f"  {errors[-1]}")
                feedback = f"\n\nYour last reply was rejected: {reason}. Fix that."
    raise YtosError("Every text provider failed. " + " | ".join(errors)[:600])
