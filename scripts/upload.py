#!/usr/bin/env python3
"""Upload an approved video. Refuses anything not approved, or changed since approval.

  upload.py CHANNEL VIDEO_ID                            schedule at the channel's next free slot
  upload.py CHANNEL VIDEO_ID --publish-at 2027-01-05T18:30:00+05:30
  upload.py CHANNEL VIDEO_ID --now                      publish straight away
  upload.py ... --dry-run                               run every check, print the request, send nothing
  upload.py ... --reserve                               claim the upload (state is pushed before sending)
  upload.py CHANNEL VIDEO_ID --recover YOUTUBE_ID|none  after an upload that never reported back
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
from zoneinfo import ZoneInfo

import preflight_check
from ytos.core import YtosError, channel, cli, iso, now, parse_iso, read_json, write_text
from ytos.state import all_states, folder_of, load, require_approved, save, transition
from ytos.youtube import YouTube


def next_slot(cfg: dict) -> dt.datetime:
    """The channel's daily publish time, first day with nothing scheduled, at least 2 hours away."""
    zone = ZoneInfo(cfg["timezone"])
    hour, minute = map(int, cfg["publish_time"].split(":"))
    taken = {parse_iso((s.get("youtube") or s["upload"])["publish_at"]).astimezone(zone).date()
             for s in all_states() if s["channel"] == cfg["key"] and (s.get("youtube") or s.get("upload") or {}).get("publish_at")}
    day = now().astimezone(zone).date()
    while True:
        slot = dt.datetime.combine(day, dt.time(hour, minute), zone)
        if day not in taken and slot > now() + dt.timedelta(hours=2):
            return slot.astimezone(dt.timezone.utc)
        day += dt.timedelta(days=1)


def made_for_kids(cfg: dict, meta: dict) -> bool:
    return meta.get("made_for_kids", cfg["made_for_kids"])


def stamp(seconds: int) -> str:
    return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}" if seconds >= 3600 else f"{seconds // 60}:{seconds % 60:02d}"


def build_body(state: dict, publish_at: dt.datetime | None) -> dict:
    cfg, folder = channel(state["channel"]), folder_of(state)
    meta = read_json(folder / "metadata.json")
    parts = [meta["description"].strip()]
    chapters = read_json(folder / "chapters.json", []) if (folder / "chapters.json").is_file() else []
    if chapters:
        parts.append("\n".join(f"{stamp(c['start'])} {c['title']}" for c in chapters))
    tags = [t.lstrip("#") for t in meta["hashtags"]]
    if state["format"] == "short" and "shorts" not in [t.lower() for t in tags]:
        tags.append("Shorts")
    parts.append(" ".join(f"#{t}" for t in tags))
    description = "\n\n".join(p for p in parts if p)
    if len(description.encode()) > 5000:
        raise YtosError("The description with chapters and hashtags is over YouTube's 5000 bytes")
    status = {"privacyStatus": "private" if publish_at else cfg["privacy"], "selfDeclaredMadeForKids": made_for_kids(cfg, meta),
              "containsSyntheticMedia": True}  # AI voice and images
    if publish_at:
        status["publishAt"] = iso(publish_at)
    return {"snippet": {"title": meta["title_variants"][meta.get("selected_title", 0)], "description": description, "tags": meta["tags"],
                        "categoryId": cfg["category_id"], "defaultLanguage": cfg["language"], "defaultAudioLanguage": cfg["language"]}, "status": status}


def repurpose(state: dict, youtube_id: str, body: dict) -> None:
    folder = folder_of(state)
    meta, shots = read_json(folder / "metadata.json"), read_json(folder / "shots.json")["shots"]
    timeline = {t["id"]: t for t in read_json(folder / "timeline.json")["shots"]}
    kids = body["status"]["selfDeclaredMadeForKids"]
    link = f"https://youtu.be/{youtube_id}"
    title = body["snippet"]["title"]
    others = [t for t in meta["title_variants"] if t != title]
    hook = " ".join(l["text"] for l in shots[0]["lines"])
    out = [f"# Cross-posting package: {title}", "", f"Video: {link}", ""]
    if state["format"] == "long":
        out += ["## Shorts to cut", "", "| Clip | From | To | Opening line |", "| --- | --- | --- | --- |"]
        n = 0
        for i in sorted(range(len(shots)), key=lambda i: (len(shots[i]["on_screen_text"]) == 0, i)):
            start, end, j = timeline[shots[i]["id"]]["start"], timeline[shots[i]["id"]]["end"], i
            while end - start < 15 and j + 1 < len(shots):
                j += 1
                end = timeline[shots[j]["id"]]["end"]
            if end - start >= 15 and n < 3:
                n += 1
                out.append(f"| {n} | {stamp(int(start))} | {stamp(int(min(end, start + 58)))} | {shots[i]['lines'][0]['text'].replace('|', '/')} |")
        out += ["", "Cut them with `/yt-shorts`, then link this video as the related video on each Short.", ""]
    else:
        out += ["## Repost", "", "The file is already vertical: use the same `final.mp4` on Instagram Reels and TikTok.", "",
                f"> {hook}", ">", f"> {' '.join('#' + t.lstrip('#') for t in meta['hashtags'])}", ""]
    out += ["## Community post", ""]
    if kids:
        out += ["Not available: YouTube turns off comments, and with them the pinned comment, on made-for-kids videos, and limits Community posts on made-for-kids channels.", ""]
    else:
        out += [f"> {hook}", ">", f"> {link}", "", f"Poll: which title fits best? {' / '.join(others)}", "",
                "## Pinned comment", "", "The API can't pin. Post this under the video and pin it in Studio:", "", f"> {meta.get('pinned_comment', '')}", ""]
    write_text(folder / "repurpose.md", "\n".join(out))


def finish(state: dict, youtube_id: str, publish_at: str | None, body: dict, warnings: list[str]) -> None:
    state["youtube"] = {"id": youtube_id, "url": f"https://youtu.be/{youtube_id}", "uploaded_at": iso(), "publish_at": publish_at,
                        "published_at": None if publish_at else iso(), "title": body["snippet"]["title"], "warnings": warnings}
    state["upload"] = {"status": "done", "at": iso()}
    save(state)  # the id first: whatever fails next, this video is never uploaded twice
    transition(state, "SCHEDULED", publish_at or "publish now")
    if not publish_at:
        transition(state, "PUBLISHED", "published on upload")
    repurpose(state, youtube_id, body)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("channel")
    parser.add_argument("video_id")
    when = parser.add_mutually_exclusive_group()
    when.add_argument("--publish-at", type=lambda t: t or None)
    when.add_argument("--now", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--reserve", action="store_true")
    mode.add_argument("--recover", metavar="YOUTUBE_ID")
    args = parser.parse_args()
    state = load(args.channel, args.video_id)
    cfg, folder = channel(args.channel), folder_of(state)
    claim = state.get("upload") or {}
    run = os.environ.get("GITHUB_RUN_ID", "local")

    if args.recover:
        if claim.get("status") != "in_progress":
            raise YtosError("There is no unfinished upload to recover")
        if args.recover == "none":  # you checked Studio: nothing arrived
            state["upload"] = None
            save(state)
            print("Cleared. It can be uploaded again.")
            return 0
        if not re.fullmatch(r"[\w-]{11}", args.recover):
            raise YtosError("That is not a YouTube video id")
        publish_at = claim.get("publish_at")
        finish(state, args.recover, publish_at, build_body(state, parse_iso(publish_at) if publish_at else None), [])
        print(f"Recorded https://youtu.be/{args.recover}")
        return 0

    if state.get("youtube"):
        raise YtosError(f"REFUSED: already on YouTube as {state['youtube']['url']}")
    if state["status"] != "APPROVED":
        raise YtosError(f"REFUSED: {args.channel}/{args.video_id} is {state['status']}, not APPROVED")
    require_approved(state)
    failures = [c["message"] for c in preflight_check.run(state) if c["level"] == "FAIL"]
    if failures:
        raise YtosError("REFUSED: " + "; ".join(failures))
    reserved = claim.get("status") == "in_progress"
    if reserved and claim.get("run") != run:
        raise YtosError("REFUSED: an earlier upload of this video never reported back. Look in YouTube Studio, then run "
                        "upload.py with --recover YOUTUBE_ID (it arrived) or --recover none (it didn't).")
    if reserved:
        publish_at = parse_iso(claim["publish_at"]) if claim["publish_at"] else None
    else:
        publish_at = None if args.now else parse_iso(args.publish_at) if args.publish_at else next_slot(cfg)
    if publish_at and publish_at < now() + dt.timedelta(minutes=15):
        raise YtosError("The publish time has to be at least 15 minutes away")
    body = build_body(state, publish_at)
    if args.dry_run:
        print(json.dumps(body, indent=2, ensure_ascii=False))
        print("DRY RUN: every local check passed, nothing was sent")
        return 0

    youtube = YouTube(cfg)
    youtube.require_right_channel()
    if not reserved:
        state["upload"] = {"status": "in_progress", "at": iso(), "run": run, "publish_at": iso(publish_at) if publish_at else None}
        save(state)
    if args.reserve:
        print(f"Reserved for run {run}")
        return 0
    require_approved(state)  # again, right before the bytes leave
    try:
        response = youtube.upload(folder / "final.mp4", body)
    except YtosError:
        state["upload"] = None  # refused: nothing exists on YouTube, so a retry is safe
        save(state)
        raise
    finish(state, response["id"], iso(publish_at) if publish_at else None, body, [])
    thumbs = sorted(p for p in folder.glob("thumbnail_A.*") if p.suffix.lower() in {".jpg", ".png"})
    if thumbs:
        try:
            youtube.set_thumbnail(response["id"], thumbs[0])
        except YtosError as error:  # needs a phone-verified channel; the video itself is fine
            state["youtube"]["warnings"].append(f"thumbnail not set: {error}")
            save(state)
            print(f"::warning::Thumbnail not set: {error}")
    print(f"{state['status']} https://youtu.be/{response['id']}" + (f" for {iso(publish_at)}" if publish_at else ""))
    return 0


if __name__ == "__main__":
    cli(main)
