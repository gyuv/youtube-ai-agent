#!/usr/bin/env python3
"""Checks a video before it can be approved or uploaded.

  python scripts/preflight_check.py CHANNEL VIDEO_ID

FAIL blocks. WARN is shown to you at review. The generated block below is written by
scripts/lessons_engine.py from memory/lessons.json; it is data only, never code.
"""
from __future__ import annotations

import argparse

from ytos import script
from ytos.core import YtosError, channel, cli, read_json
from ytos.state import folder_of, load

# BEGIN GENERATED CHECKS (scripts/lessons_engine.py)
GENERATED_CHECKS: list[dict] = []
# END GENERATED CHECKS

OPS = {">": lambda a, b: a > b, "<": lambda a, b: a < b}


def tags_length(tags: list[str]) -> int:
    """YouTube counts the commas between tags and quotes around tags with spaces."""
    return sum(len(t) + (2 if " " in t else 0) for t in tags) + max(len(tags) - 1, 0)


def metadata_problems(meta: dict) -> list[str]:
    out = []
    titles = meta.get("title_variants")
    if not isinstance(titles, list) or len(titles) != 3 or not all(isinstance(t, str) and t.strip() for t in titles):
        return ["metadata.json needs exactly 3 title_variants"]
    if len({t.strip().lower() for t in titles}) != 3:
        out.append("title_variants must be different from each other")
    out += [f"title over 100 characters: {t[:40]}..." for t in titles if len(t) > 100]
    if meta.get("selected_title", 0) not in (0, 1, 2):
        out.append("selected_title must be 0, 1 or 2")
    text = meta.get("description")
    if not isinstance(text, str) or not text.strip():
        out.append("description is empty")
    elif len(text.encode()) > 4500:
        out.append("description is over 4500 bytes (chapters and hashtags need the rest of YouTube's 5000)")
    for name in ("tags", "hashtags"):
        if not isinstance(meta.get(name), list) or not all(isinstance(t, str) and t.strip() for t in meta[name]):
            return out + [f"{name} must be a list of words"]
    if tags_length(meta["tags"]) > 500:
        out.append("tags are over 500 characters in all")
    if any(c in s for s in [*titles, str(text), *meta["tags"]] for c in "<>"):
        out.append("YouTube does not allow < or > in titles, descriptions or tags")
    if "made_for_kids" in meta and not isinstance(meta["made_for_kids"], bool):
        out.append("made_for_kids must be true or false")
    if not isinstance(meta.get("pinned_comment", ""), str):
        out.append("pinned_comment must be text")
    return out


def run(state: dict) -> list[dict]:
    folder, cfg = folder_of(state), channel(state["channel"])
    checks = [{"level": "FAIL", "code": "metadata", "message": m} for m in metadata_problems(read_json(folder / "metadata.json"))]
    if checks:
        return checks
    facts = script.features(state)
    fmt = cfg["formats"][state["format"]]

    def warn(code: str, message: str) -> None:
        checks.append({"level": "WARN", "code": code, "message": message})

    if facts["max_shot_seconds"] > fmt["pattern_interrupt_seconds"] * 1.5:
        warn("pattern_interrupt", f"longest shot is {facts['max_shot_seconds']}s; change something on screen every {fmt['pattern_interrupt_seconds']}s")
    if facts["title_length"] > 60:
        warn("title_cut", f"title is {facts['title_length']} characters; phones cut it near 60")
    if not (folder / "thumbnail_brief.md").is_file():
        warn("thumbnail_brief", "thumbnail_brief.md is missing")
    thumbs = sorted(p for p in folder.glob("thumbnail_*") if p.suffix.lower() in {".jpg", ".png"})
    checks += [{"level": "FAIL", "code": "thumbnail_size", "message": f"{p.name} is over YouTube's 2 MB limit"} for p in thumbs if p.stat().st_size > 2_000_000]
    if state["format"] == "long" and not thumbs:
        warn("thumbnail", "no thumbnail_A.jpg: YouTube will pick a frame")
    for rule in GENERATED_CHECKS:
        if rule["channel"] == state["channel"] and OPS[rule["op"]](facts[rule["feature"]], rule["value"]):
            warn(rule["id"], f"lesson: {rule['message']} (here: {facts[rule['feature']]})")
    return checks


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("channel")
    parser.add_argument("video_id")
    args = parser.parse_args()
    state = load(args.channel, args.video_id)
    if not (folder_of(state) / "shots.json").is_file():
        raise YtosError("No shots.json yet. Run: python scripts/pipeline.py submit CHANNEL VIDEO_ID")
    checks = run(state)
    for c in checks:
        print(f"{c['level']}  {c['code']}: {c['message']}")
    if not checks:
        print("Preflight passed")
    return 1 if any(c["level"] == "FAIL" for c in checks) else 0


if __name__ == "__main__":
    cli(main)
