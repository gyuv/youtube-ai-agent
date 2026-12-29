#!/usr/bin/env python3
"""Self-improving memory: observe -> journal -> (seen on 2 videos) -> lesson -> preflight check.

  lessons_engine.py rules CHANNEL                         active rules and one-off hints, for the next script
  lessons_engine.py observe CHANNEL VIDEO_ID PATTERN "what happened" [--rule "what to do"]
  lessons_engine.py retire LESSON_ID                      stop applying a lesson
  lessons_engine.py sync                                  rewrite the checks in preflight_check.py
"""
from __future__ import annotations

import argparse
import re

from ytos.core import YtosError, channel, cli, iso, read_json, root, write_json, write_text

PROMOTE_AT = 2  # different videos
START = "# BEGIN GENERATED CHECKS (scripts/lessons_engine.py)\n"
END = "# END GENERATED CHECKS"
FEATURES = {"intro_words", "first_shot_seconds", "max_shot_seconds", "duration_seconds", "title_length", "words_per_minute", "shot_count"}


def _path():
    return root() / "memory" / "lessons.json"


def _load() -> dict:
    return read_json(_path(), {"version": 1, "observations": [], "lessons": []})


def active_rules(channel_name: str) -> list[str]:
    return [l["rule"] for l in _load()["lessons"] if l["channel"] == channel_name and l["status"] == "active"]


def hints(channel_name: str, limit: int = 4) -> list[str]:
    """Newest things seen on one video so far: worth avoiding, not yet a rule."""
    data = _load()
    ruled = {l["pattern"] for l in data["lessons"] if l["channel"] == channel_name}  # retired ones stay out too
    seen = [o for o in data["observations"] if o["channel"] == channel_name and o["pattern"] not in ruled and o["rule"]]
    return [f"{o['rule']} (seen once: {o['note'][:200]})" for o in seen[-limit:]]


def detect(cfg: dict, fmt: dict, facts: dict, snapshot: dict) -> list[dict]:
    """Patterns in one video's final numbers. `check` is set when a script can be tested for it."""
    found = []

    def add(pattern: str, note: str, rule: str, feature: str | None = None, op: str = ">", value: float = 0) -> None:
        found.append({"pattern": pattern, "note": note, "rule": rule, "check": {"feature": feature, "op": op, "value": value} if feature else None})

    early = snapshot.get("drop_first_10s_pct")
    if early is not None and early > 40:
        if facts["intro_words"] > 15:
            add("early_drop_long_intro", f"{early:.0f}% left in the first 10s after a {facts['intro_words']}-word intro",
                "Keep the first section to 15 spoken words or fewer: long intros lost over 40% of viewers in 10 seconds.", "intro_words", ">", 15)
        else:
            add("early_drop_short_intro", f"{early:.0f}% left in the first 10s although the intro is only {facts['intro_words']} words",
                "Short intros still lost over 40% in 10 seconds: open on the most surprising moment, not on set-up.")
    limit = fmt["pattern_interrupt_seconds"]
    slow = [d for d in snapshot.get("drops", []) if d["at"] > 10 and d["lost_pct"] >= 8 and d.get("shot_seconds", 0) > limit]
    if slow:
        d = slow[0]
        add("drop_in_long_shot", f"{d['lost_pct']:.0f}% left around {d['at']:.0f}s, inside {d['shot']}, a {d['shot_seconds']:.0f}s shot",
            f"No shot longer than {limit}s: viewers left inside long shots.", "max_shot_seconds", ">", limit)
    ctr = snapshot.get("ctr_pct")
    if ctr is not None and snapshot.get("impressions", 0) >= cfg["min_impressions_for_swap"] and ctr < cfg["ctr_threshold_pct"]:
        if facts["title_length"] > 60:
            add("low_ctr_long_title", f"click rate {ctr}% with a {facts['title_length']}-character title",
                "Keep titles to 60 characters or fewer: longer ones, cut off on phones, got a low click rate.", "title_length", ">", 60)
        else:
            add("low_ctr", f"click rate {ctr}% although the title fits a phone", "Low click rates with short titles: make the thumbnail show one clear face or object and a question.")
    watched = snapshot.get("average_view_pct")
    if watched is not None and watched < 35 and facts["duration_seconds"] > fmt["max_seconds"] * 0.6:
        cap = round(fmt["max_seconds"] * 0.6)
        add("long_video_low_watch", f"only {watched:.0f}% watched of {facts['duration_seconds']:.0f}s", f"Keep videos under {cap}s until more of each one gets watched.", "duration_seconds", ">", cap)
    if snapshot.get("label") == "OUTLIER":
        add("winner", f"{snapshot['multiple']}x the channel median", "Winning videos: reuse their kind of topic and opening (see memory/journal.md).")
    return found


def observe(channel_name: str, video_id: str, pattern: str, note: str, rule: str = "", check: dict | None = None) -> str | None:
    """Record once per video and pattern. Returns the lesson id if this one promoted it."""
    channel(channel_name)
    if not re.fullmatch(r"[a-z0-9_]{3,60}", pattern):
        raise YtosError("A pattern name is lower-case letters, digits and underscores")
    if check and (check["feature"] not in FEATURES or check["op"] not in "<>" or not isinstance(check["value"], (int, float))):
        raise YtosError(f"Bad check: {check}")
    data = _load()
    same = [o for o in data["observations"] if (o["channel"], o["pattern"]) == (channel_name, pattern)]
    if any(o["video_id"] == video_id for o in same):
        return None
    note, rule = (re.sub(r"\s+", " ", t).strip() for t in (note, rule))
    entry = {"at": iso(), "channel": channel_name, "video_id": video_id, "pattern": pattern, "note": note, "rule": rule, "check": check}
    data["observations"].append(entry)
    same.append(entry)
    journal = root() / "memory" / "journal.md"
    text = journal.read_text(encoding="utf-8") if journal.is_file() else "# Observation journal\n"
    text = text.rstrip() + f"\n\n- {entry['at'][:10]} `{channel_name}/{video_id}` **{pattern}**: {note}"
    lesson_id, promoted = f"{channel_name}:{pattern}", None
    known = next((l for l in data["lessons"] if l["id"] == lesson_id), None)
    if known:
        known.update(evidence=[o["video_id"] for o in same], updated_at=iso())
    elif len(same) >= PROMOTE_AT:
        promoted = lesson_id
        data["lessons"].append({
            "id": lesson_id, "channel": channel_name, "pattern": pattern, "status": "active", "rule": rule or next((o["rule"] for o in same if o["rule"]), note),
            "check": check, "evidence": [o["video_id"] for o in same], "created_at": iso(), "updated_at": iso()})
        text += f"\n  - Seen on {len(same)} videos: now a lesson" + (" with a preflight check." if check else ".")
    write_text(journal, text + "\n")
    write_json(_path(), data)
    sync()
    return promoted


def sync() -> None:
    """Write active checks into preflight_check.py as literals: data, never generated code."""
    path = root() / "scripts" / "preflight_check.py"
    source = path.read_text(encoding="utf-8")
    if source.count(START) != 1 or source.count("\n" + END) != 1:
        raise YtosError("preflight_check.py has lost its generated-checks markers")
    rules = [{"id": l["id"], "channel": l["channel"], **l["check"], "message": l["rule"]} for l in _load()["lessons"] if l["status"] == "active" and l.get("check")]
    body = "GENERATED_CHECKS: list[dict] = [" + "".join(f"\n    {rule!r}," for rule in rules) + ("\n" if rules else "") + "]\n"
    before, rest = source.split(START)
    updated = before + START + body + END + rest.split("\n" + END, 1)[1]
    if updated != source:
        write_text(path, updated)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("rules").add_argument("channel")
    p = sub.add_parser("observe")
    for name in ("channel", "video_id", "pattern", "note"):
        p.add_argument(name)
    p.add_argument("--rule", default="")
    sub.add_parser("retire").add_argument("lesson_id")
    sub.add_parser("sync")
    args = parser.parse_args()
    if args.command == "rules":
        channel(args.channel)
        print("\n".join(f"- {r}" for r in active_rules(args.channel) + hints(args.channel)) or "No lessons yet")
    elif args.command == "observe":
        promoted = observe(args.channel, args.video_id, args.pattern, args.note, args.rule)
        print(f"Promoted to lesson {promoted}" if promoted else "Recorded")
    elif args.command == "retire":
        data = _load()
        lesson = next((l for l in data["lessons"] if l["id"] == args.lesson_id), None)
        if not lesson:
            raise YtosError(f"No lesson {args.lesson_id}")
        lesson.update(status="retired", updated_at=iso())
        write_json(_path(), data)
        sync()
        print("Retired")
    else:
        sync()
    return 0


if __name__ == "__main__":
    cli(main)
