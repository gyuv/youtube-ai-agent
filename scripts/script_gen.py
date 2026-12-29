#!/usr/bin/env python3
"""Write a script package in the cloud with free models (Gemini, Groq, or keyless Pollinations).

  script_gen.py CHANNEL [--topic "..."] [--format short|long]
  script_gen.py --fill        keep every channel's review queue topped up (cloud cron)

/yt-script is the better writer; this keeps the pipeline moving when nobody is at the keyboard.
"""
from __future__ import annotations

import argparse
import re

import lessons_engine
import pipeline
import preflight_check
from ytos import llm, script
from ytos.core import YtosError, channel, channels, cli, topics, write_json, write_text
from ytos.state import all_states, folder_of

QUEUE = 2  # videos waiting per channel before --fill stops making more


def prompt_for(cfg: dict, topic: str, fmt_name: str) -> str:
    fmt = cfg["formats"][fmt_name]
    short = fmt_name == "short"
    rules = "\n".join(f"- {r}" for r in lessons_engine.active_rules(cfg["key"])) or "- none yet"
    size = ("6 to 9 shots, 60 to 100 spoken words in all, each shot one line of at most 12 words" if short
            else "14 to 20 shots, 220 to 320 spoken words in all, 1 to 3 short lines per shot, grouped into 4 to 6 named sections")
    return f"""Write a YouTube {'Short (vertical)' if short else 'video (16:9)'} for the channel "{cfg['name']}".
Niche: {cfg['niche']}
Tone: {cfg['tone']}
Characters (never change them): {cfg['hosts']}
Topic: {topic}

Rules:
- {size}.
- The first shot is the hook: at most 15 spoken words, straight into the moment. No greeting, no "in this video".
- Something new on screen every {fmt['pattern_interrupt_seconds']} seconds: new angle, action, place or on-screen text.
- End on the payoff, then one short ask.
- "visual" describes one concrete frame: who, doing what, where. No text or letters in it.
- Never invent statistics, results or real people.
- Speakers, exactly: {', '.join(cfg['voices'])}.
Lessons from this channel's own past videos (follow every one):
{rules}

Reply with one JSON object:
{{"title_variants": [3 different titles, each under 60 characters],
"description": "2-4 sentences, the main search phrase in the first one", "tags": [10-15], "hashtags": [3, without #],
"pinned_comment": "one question for viewers",
"thumbnail": {{"A": "visual concept", "A_text": "at most 4 words", "B": "a clearly different concept", "B_text": "at most 4 words", "palette": [4 hex colors]}},
"shots": [{{"section": "Hook", "visual": "...", "on_screen_text": "at most 5 words, or empty", "lines": [{{"speaker": "...", "text": "..."}}]}}]}}"""


def one_line(value, limit: int = 400) -> str:
    return re.sub(r"\s+", " ", str(value or "")).replace("[", "(").replace("]", ")").replace("<", "").replace(">", "").strip()[:limit]


def package(data: dict, topic: str, cfg: dict, least: int = 0) -> dict[str, object]:
    """Model JSON -> file contents. Raises ValueError with a reason the model can act on."""
    shots = data.get("shots")
    if not isinstance(shots, list) or not 4 <= len(shots) <= 40:
        raise ValueError("shots must be a list of 4 to 40")
    out = [f"# {one_line(topic)}", ""]
    for i, shot in enumerate(shots, 1):
        out.append(f"## S{i:02d} | {one_line(shot.get('section'), 60).replace('|', '/') or 'Scene'}")
        out.append(f"[VISUAL: {one_line(shot.get('visual'))}]")
        if one_line(shot.get("on_screen_text")):
            out.append(f"[TEXT: {one_line(shot['on_screen_text'], 60)}]")
        for line in shot.get("lines") or []:
            if one_line(line.get("text")):
                who = one_line(line.get("speaker")).lower()
                out.append(f"{'narrator' if who.startswith('narrat') else who}: {one_line(line['text'])}")
        out.append("")
    text = "\n".join(out)
    try:
        spoken = sum(script.words(l["text"]) for s in script.parse(text, cfg) for l in s["lines"])
    except YtosError as error:
        raise ValueError(str(error)) from error
    if spoken < least:
        raise ValueError(f"only {spoken} spoken words in all; write at least {least}, with longer lines and more shots")
    meta = {
        "title_variants": [one_line(t, 100) for t in data.get("title_variants") or []][:3], "selected_title": 0,
        "description": str(data.get("description") or "").replace("<", "").replace(">", "").strip(),
        "tags": [one_line(t, 30) for t in data.get("tags") or [] if one_line(t)][:15],
        "hashtags": [re.sub(r"\W", "", str(t)) for t in data.get("hashtags") or [] if re.sub(r"\W", "", str(t))][:3],
        "pinned_comment": one_line(data.get("pinned_comment")),
    }
    problems = preflight_check.metadata_problems(meta)
    if problems:
        raise ValueError("; ".join(problems))
    thumb = data.get("thumbnail") or {}
    palette = [c for c in thumb.get("palette") or [] if re.fullmatch(r"#[0-9A-Fa-f]{6}", str(c))]
    if not thumb.get("A") or not thumb.get("B") or len(palette) < 3:
        raise ValueError("thumbnail needs A, B and a palette of hex colors like #FFD93D")
    brief = f"""# Thumbnail brief: {one_line(topic)}

| | A | B |
| --- | --- | --- |
| Concept | {one_line(thumb['A']).replace('|', '/')} | {one_line(thumb['B']).replace('|', '/')} |
| Text | {one_line(thumb.get('A_text'), 40).replace('|', '/')} | {one_line(thumb.get('B_text'), 40).replace('|', '/')} |

**Palette:** {', '.join(palette)}

**Text rules:** 4 words at most, heavy sans-serif with a dark outline, readable at 120 px wide, clear of the
bottom-right corner (YouTube puts the length there), and never the same words as the title.

Save as `thumbnail_A.jpg` and `thumbnail_B.jpg` here: 1280x720, under 2 MB. B is used if A's click rate is low.
"""
    return {"script.md": text, "metadata.json": meta, "thumbnail_brief.md": brief}


def next_topic(cfg: dict) -> str:
    used = {s["topic"].lower() for s in all_states() if s["channel"] == cfg["key"]}
    left = [t for t in topics(cfg) if t.lower() not in used]
    if not left:
        raise YtosError(f"{cfg['key']} has used every topic. Add more to {cfg.get('topics_file') or 'config/channels.json'}")
    return left[0]


def generate(channel_name: str, topic: str | None = None, fmt: str | None = None) -> dict:
    cfg = channel(channel_name)
    topic = one_line(topic) or next_topic(cfg)
    fmt = fmt or cfg["default_format"]
    if fmt not in cfg["formats"]:
        raise YtosError(f"Unknown format {fmt!r}")
    files = llm.ask_json(prompt_for(cfg, topic, fmt), lambda data: package(data, topic, cfg, 45 if fmt == "short" else 160), attempts=3)
    state = pipeline.new(channel_name, topic, fmt)
    for name, content in files.items():
        (write_text if isinstance(content, str) else write_json)(folder_of(state) / name, content)
    pipeline.submit(state)
    print(f"SCRIPTED {channel_name}/{state['video_id']}")
    return state


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("channel", nargs="?")
    parser.add_argument("--topic")
    parser.add_argument("--format")
    parser.add_argument("--fill", action="store_true")
    args = parser.parse_args()
    if not args.fill:
        if not args.channel:
            parser.error("give a CHANNEL, or --fill")
        generate(args.channel, args.topic, args.format)
        return 0
    failed = 0
    for name in channels():
        waiting = [s for s in all_states("SCRIPTED", "RENDERED", "APPROVED") if s["channel"] == name]
        if len(waiting) >= QUEUE:
            print(f"{name}: {len(waiting)} waiting for you, not making more")
            continue
        try:
            generate(name)  # one a day per channel
        except YtosError as error:
            failed += 1
            print(f"::error::{name}: {error}")
    return 1 if failed else 0


if __name__ == "__main__":
    cli(main)
