#!/usr/bin/env python3
"""Create videos and move them through the state machine.

  pipeline.py new CHANNEL "Topic" [--format short|long]   -> IDEATED, prints the video id
  pipeline.py submit CHANNEL VIDEO_ID                     check the script files -> SCRIPTED
  pipeline.py status [CHANNEL]                            every video and what it is waiting for
  pipeline.py fetch CHANNEL VIDEO_ID                      download the cloud-rendered final.mp4
  pipeline.py approve CHANNEL VIDEO_ID --by NAME          -> APPROVED (only after a person watched it)
  pipeline.py unapprove CHANNEL VIDEO_ID
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

import preflight_check
from ytos import script
from ytos.core import YtosError, channel, channels, cli, now, sha256, slug
from ytos.state import all_states, approval_problems, approve, create, folder_of, invalidate, load, transition

NEXT = {
    "IDEATED": "write the script (/yt-script)", "SCRIPTED": "render (/yt-run)", "RENDERED": "your review and approval",
    "APPROVED": "upload (/yt-post)", "SCHEDULED": "its publish time", "PUBLISHED": "30 days of stats", "MONITORED": "nothing, done",
}


def new(channel_name: str, topic: str, fmt: str | None = None) -> dict:
    base = f"{now():%Y%m%d}-{slug(topic)}"
    taken = {s["video_id"] for s in all_states() if s["channel"] == channel_name}
    video_id = next(v for v in [base, *(f"{base}-{n}" for n in range(2, 100))] if v not in taken)
    return create(channel_name, video_id, topic, fmt)


def submit(state: dict) -> None:
    folder = folder_of(state)
    if not (folder / "script.md").is_file():
        raise YtosError(f"Missing {folder / 'script.md'}")
    if state["status"] not in ("IDEATED", "SCRIPTED"):
        invalidate(state, "script resubmitted")
    script.sync(state)
    failures = [c["message"] for c in preflight_check.run(state) if c["level"] == "FAIL"]
    if failures:
        raise YtosError("; ".join(failures))
    if state["status"] == "IDEATED":
        transition(state, "SCRIPTED")


def fetch(state: dict) -> None:
    render = state.get("render") or {}
    final = folder_of(state) / "final.mp4"
    if final.is_file() and sha256(final) == render.get("final_sha256"):
        print("final.mp4 is already here")
        return
    if not render.get("run_id"):
        raise YtosError("This video was not rendered in GitHub Actions. Run scripts/render.py")
    if not shutil.which("gh"):
        raise YtosError("The GitHub CLI (gh) is needed to download the render")
    with tempfile.TemporaryDirectory() as tmp:
        done = subprocess.run(["gh", "run", "download", render["run_id"], "--name", f"yt-render-{render['run_id']}", "--dir", tmp], capture_output=True, text=True)
        if done.returncode:
            raise YtosError(f"Download failed (renders are kept 30 days; render again if it expired): {done.stderr.strip()[:300]}")
        found = Path(tmp) / state["channel"] / state["video_id"] / "final.mp4"
        if not found.is_file() or sha256(found) != render["final_sha256"]:
            raise YtosError("The downloaded file is not the render recorded in state.json")
        shutil.copyfile(found, final)
    print(f"Downloaded {final}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("new")
    p.add_argument("channel")
    p.add_argument("topic")
    p.add_argument("--format")
    p = sub.add_parser("status")
    p.add_argument("channel", nargs="?")
    for name in ("submit", "fetch", "approve", "unapprove"):
        p = sub.add_parser(name)
        p.add_argument("channel")
        p.add_argument("video_id")
        if name == "approve":
            p.add_argument("--by", required=True)
    args = parser.parse_args()
    if args.command == "new":
        print(new(args.channel, args.topic, args.format)["video_id"])
        return 0
    if args.command == "status":
        if args.channel:
            channel(args.channel)
        for name in [args.channel] if args.channel else channels():
            states = [s for s in all_states() if s["channel"] == name]
            print(f"{name}: {len(states)} video(s)")
            for s in states:
                note = NEXT[s["status"]]
                if s["status"] == "APPROVED":
                    problems = [x for x in approval_problems(s) if x != "final.mp4 is missing"]
                    note = "approval is void: " + "; ".join(problems) if problems else note
                if (s.get("upload") or {}).get("status") == "in_progress":
                    note = "an upload that never reported back: check YouTube Studio (see /yt-post)"
                print(f"  {s['status']:<10} {s['video_id']}  waiting for {note}")
        return 0
    state = load(args.channel, args.video_id)
    if args.command == "submit":
        submit(state)
    elif args.command == "fetch":
        fetch(state)
        return 0
    elif args.command == "approve":
        approve(state, args.by)
    elif args.command == "unapprove":
        invalidate(state, "approval withdrawn", "RENDERED" if state["status"] == "APPROVED" else state["status"])
    print(f"{state['status']} {args.channel}/{args.video_id}")
    return 0


if __name__ == "__main__":
    cli(main)
