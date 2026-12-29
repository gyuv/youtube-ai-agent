"""Free text models, tried in order: Gemini, Groq, GitHub Models (the workflow's own token), Pollinations (no key)."""
from __future__ import annotations

import json
import time
import urllib.parse

import requests

from .core import YtosError, env


def _gemini(prompt: str) -> str:
    last = None
    for model in (env("GEMINI_MODEL") or "gemini-3.7-flash", env("GEMINI_FALLBACK_MODEL") or "gemini-3.5-flash-lite"):
        res = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key": env("GEMINI_API_KEY")},
            json={"contents": [{"parts": [{"text": prompt}]}], "generationConfig": {"responseMimeType": "application/json"}},
            timeout=180,
        )
        if res.ok:
            return "".join(p.get("text", "") for p in res.json()["candidates"][0]["content"]["parts"])
        last = f"{model}: HTTP {res.status_code}"
    raise RuntimeError(last)


def _chat(url: str, model: str, prompt: str, token: str) -> str:
    res = requests.post(
        url, headers={"Authorization": f"Bearer {token}"} if token else {},
        json={"model": model, "messages": [{"role": "user", "content": prompt}], "response_format": {"type": "json_object"}},
        timeout=180,
    )
    res.raise_for_status()
    return res.json()["choices"][0]["message"]["content"]


def _groq(prompt: str) -> str:
    return _chat("https://api.groq.com/openai/v1/chat/completions", env("GROQ_MODEL") or "llama-3.3-70b-versatile", prompt, env("GROQ_API_KEY"))


def _pollinations(prompt: str) -> str:
    return _chat("https://text.pollinations.ai/openai", env("POLLINATIONS_TEXT_MODEL") or "openai", prompt, env("POLLINATIONS_TOKEN"))


def _github(prompt: str) -> str:
    return _chat("https://models.github.ai/inference/chat/completions", env("GITHUB_MODEL") or "openai/gpt-4o-mini", prompt, env("GITHUB_MODELS_TOKEN"))


def _pollinations_get(prompt: str) -> str:
    """Pollinations' other keyless route, with its own limit. The prompt travels in the address."""
    res = requests.get("https://text.pollinations.ai/" + urllib.parse.quote(prompt[:5000], safe=""), params={"model": "openai", "json": "true"}, timeout=180)
    res.raise_for_status()
    return res.text


def ask_json(prompt: str, check=lambda data: data, attempts: int = 2):
    """First provider whose JSON passes `check` wins; check errors are fed back for the retry."""
    providers = [("Gemini", _gemini)] * bool(env("GEMINI_API_KEY")) + [("Groq", _groq)] * bool(env("GROQ_API_KEY"))
    providers += [("GitHub Models", _github)] * bool(env("GITHUB_MODELS_TOKEN"))
    providers += [("Pollinations", _pollinations), ("Pollinations (simple)", _pollinations_get)]
    errors = []
    for name, call in providers:
        feedback = ""
        for attempt in range(attempts):
            if attempt:
                time.sleep(20)  # free services limit how often you may ask
            try:
                text = call(prompt + feedback)
                result = check(json.loads(text[text.index("{"): text.rindex("}") + 1]))
                print(f"Text from {name}")
                return result
            except (requests.RequestException, RuntimeError, ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
                reason = str(error)[:300].replace(env("GEMINI_API_KEY") or "\0", "***")
                errors.append(f"{name}: {reason}")
                print(f"  {errors[-1]}")
                feedback = f"\n\nYour last reply was rejected: {reason}. Fix that."
    raise YtosError("Every text provider failed. " + " | ".join(errors)[:600])
