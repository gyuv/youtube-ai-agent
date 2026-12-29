#!/usr/bin/env python3
"""Carry out a dashboard button. Buttons open a GitHub issue; yt-button.yml runs this for the
repository owner's issues only. The title (env TITLE) is untrusted text and has to match exactly.

  Approve: CHANNEL/VIDEO_ID @ first 12 characters of the render's SHA-256
  Make: CHANNEL | topic

Writes what to start next to GITHUB_OUTPUT and prints a sentence for the reply.
"""
from __future__ import annotations

import os
import re

import pipeline
from ytos.core import YtosError, channel, cli, env
from ytos.state import approve, load


def act(title: str, by: str) -> tuple[str, dict[str, str]]:
    if match := re.fullmatch(r"Approve: ([a-z0-9-]+)/([a-z0-9-]+) @ ([0-9a-f]{12})", title):
        name, video_id, sha = match.groups()
        cfg, state = channel(name), load(name, video_id)
        if not ((state.get("render") or {}).get("final_sha256") or "").startswith(sha):
            raise YtosError("This video was rendered again after you opened the page. Watch the new one, then approve it.")
        if state["status"] not in ("RENDERED", "APPROVED"):
            raise YtosError(f"This video is already {state['status']}")
        pipeline.fetch(state)
        approve(state, by)
        ready = name in env("CONNECTED").split() and cfg.get("youtube_channel_id")
        text = f"Approved {name}/{video_id}. " + ("Scheduling it on YouTube now." if ready else "It will wait: this channel is not connected to YouTube yet.")
        return text, {"start": "post" if ready else "", "channel": name, "video_id": video_id}
    if match := re.fullmatch(r"Make: ([a-z0-9-]+) \| (.{3,120})", title):
        channel(match[1])
        return "Making it now. It shows up on the dashboard when it is ready to watch.", {"start": "render", "channel": match[1], "topic": match[2].strip()}
    raise YtosError("The title doesn't match a dashboard button")


def main() -> int:
    text, outputs = act(env("TITLE"), env("BY") or "owner")
    print(text)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.writelines(f"{k}={v}\n" for k, v in {"reply": text, **outputs}.items())
    return 0


if __name__ == "__main__":
    cli(main)
