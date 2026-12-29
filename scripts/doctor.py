#!/usr/bin/env python3
"""System health check: ffmpeg, packages, YouTube tokens, API keys, workflows, pipeline state.

  python scripts/doctor.py [--offline]

Exit code 1 if anything is FAIL. Never prints a key or token.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import subprocess

import requests

from ytos.core import YtosError, channel, channels, cli, env
from ytos.state import all_states, approval_problems
from ytos.youtube import YouTube

PACKAGES = {"edge_tts": "edge-tts", "googleapiclient": "google-api-python-client", "google.oauth2": "google-auth"}
WORKFLOWS = ["yt-render.yml", "yt-post.yml", "yt-monitor.yml", "yt-site.yml", "generate.yml", "autopilot.yml", "pinterest-worker.yml"]
results: list[str] = []


def say(level: str, what: str, detail: str) -> None:
    results.append(level)
    print(f"{ {'OK': '✅', 'WARN': '⚠️ ', 'FAIL': '❌'}[level]} {what}: {detail}")


def tools() -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        say("FAIL", "FFmpeg", "not installed (apt install ffmpeg / brew install ffmpeg)")
    else:
        filters = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
        missing = [f for f in ("ass", "loudnorm", "zoompan", "blackdetect", "silencedetect") if f" {f} " not in filters]
        say("FAIL" if missing else "OK", "FFmpeg", f"built without {', '.join(missing)}" if missing else "has every filter the renderer uses")
    for module, name in PACKAGES.items():
        try:
            found = importlib.util.find_spec(module)
        except ModuleNotFoundError:
            found = None
        say("OK" if found else "FAIL", name, "installed" if found else "missing: pip install -r scripts/requirements-ytos.txt")


def pipeline_state() -> None:
    try:
        states = all_states()
    except YtosError as error:
        say("FAIL", "Pipeline state", str(error))
        return
    for s in states:
        name = f"{s['channel']}/{s['video_id']}"
        if (s.get("upload") or {}).get("status") == "in_progress":
            say("FAIL", name, "an upload never reported back; check Studio, then upload.py --recover")
        elif s["status"] == "APPROVED":
            problems = [p for p in approval_problems(s) if p != "final.mp4 is missing"]
            if problems:
                say("WARN", name, "approval is void: " + "; ".join(problems))
    say("OK", "Pipeline state", f"{len(states)} video(s), all readable")


def youtube_tokens() -> None:
    for name in channels():
        try:
            mine = YouTube(channel(name)).require_right_channel()
            say("OK", f"YouTube {name}", f"token works, channel \"{mine['snippet']['title']}\"")
        except YtosError as error:
            say("FAIL", f"YouTube {name}", str(error))


def text_models() -> None:
    for name, key, url, headers in (
        ("Gemini", "GEMINI_API_KEY", "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1", "x-goog-api-key"),
        ("Groq", "GROQ_API_KEY", "https://api.groq.com/openai/v1/models", "Authorization"),
    ):
        if not env(key):
            say("WARN", name, f"no {key}; the keyless fallback writes scripts instead")
            continue
        try:
            res = requests.get(url, headers={headers: env(key) if name == "Gemini" else f"Bearer {env(key)}"}, timeout=20)
            say("OK" if res.ok else "WARN", name, "key works" if res.ok else "rate limit reached" if res.status_code == 429 else f"HTTP {res.status_code}")
        except requests.RequestException as error:
            say("WARN", name, f"unreachable ({type(error).__name__})")


def github() -> None:
    if not shutil.which("gh"):
        say("WARN", "GitHub Actions", "install the GitHub CLI (gh) to check workflows")
        return
    repo = env("GITHUB_REPOSITORY") or "{owner}/{repo}"

    def api(path: str):
        done = subprocess.run(["gh", "api", path], capture_output=True, text=True)
        return json.loads(done.stdout) if done.returncode == 0 else None

    for name in WORKFLOWS:
        runs = api(f"repos/{repo}/actions/workflows/{name}/runs?per_page=10&status=completed")
        if runs is None:
            say("WARN", name, "not on GitHub yet, or no access")
            continue
        last = [r["conclusion"] for r in runs["workflow_runs"]]
        if not last:
            say("WARN", name, "has never run")
        elif last[0] == "success":
            say("OK", name, "last run succeeded")
        else:
            streak = next((i for i, c in enumerate(last) if c == "success"), len(last))
            say("FAIL" if streak > 2 else "WARN", name, f"last {streak} run(s) did not succeed: {runs['workflow_runs'][0]['html_url']}")
    core = (api("rate_limit") or {}).get("resources", {}).get("core")
    if core:
        say("OK" if core["remaining"] > 100 else "WARN", "GitHub API limit", f"{core['remaining']} of {core['limit']} left this hour")


def studio() -> None:
    """A blocked studio no longer fails its workflows, so say it here."""
    if not env("APP_URL"):
        return
    try:
        res = requests.get(env("APP_URL"), timeout=30)
    except requests.RequestException as error:
        say("WARN", "Vercel studio", f"unreachable ({type(error).__name__})")
        return
    if "DEPLOYMENT_DISABLED" in res.text[:2000]:
        say("WARN", "Vercel studio", "blocked by Vercel, so autopilot.yml and pinterest-worker.yml do nothing. Only the Vercel account owner can clear it")
    else:
        say("OK" if res.status_code < 500 else "WARN", "Vercel studio", f"answers (HTTP {res.status_code})")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--offline", action="store_true")
    offline = parser.parse_args().offline
    tools()
    pipeline_state()
    if not offline:
        youtube_tokens()
        text_models()
        github()
        studio()
        print("YouTube has no API for quota left; see console.cloud.google.com, APIs & Services, YouTube Data API v3, Quotas.")
    print(f"\n{results.count('OK')} ok, {results.count('WARN')} warnings, {results.count('FAIL')} failing")
    return 1 if "FAIL" in results else 0


if __name__ == "__main__":
    cli(main)
