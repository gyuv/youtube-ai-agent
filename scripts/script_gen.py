#!/usr/bin/env python3
"""Write a script package in the cloud with free models (Gemini, Groq, or keyless Pollinations).

  script_gen.py CHANNEL [--topic "..."] [--format short|long]
  script_gen.py --fill        keep every channel's review queue topped up (cloud cron)

/yt-script is the better writer; this keeps the pipeline moving when nobody is at the keyboard.
"""
from __future__ import annotations

import argparse
import os
import re

import lessons_engine
import pipeline
import preflight_check
from ytos import llm, script
from ytos.core import YtosError, channel, channels, cli, topics, write_json, write_text
from ytos.state import all_states, folder_of

QUEUE = 2  # videos waiting per channel before --fill stops making more


def prompt_for(cfg: dict, topic: str, fmt_name: str) -> str:
    """The script. Titles and the thumbnail are a second, separate request: small free models
    lose the thread in one long reply."""
    short = fmt_name == "short"
    hosts = cfg["cast"]
    rules = "\n".join(f"- {r}" for r in lessons_engine.active_rules(cfg["key"]) + lessons_engine.hints(cfg["key"])) or "- none yet"
    size = ("8 to 10 shots, 70 to 100 spoken words in all. Each shot has one line of 7 to 12 words" if short
            else "18 to 22 shots, 240 to 320 spoken words in all. Each shot has 2 lines of 5 to 10 words. Use 4 to 6 section names")
    story = ("One situation that gets worse and worse, then a twist in the last two lines. Each line reacts to the one before it. Jokes come from who they are, not from puns."
             if not cfg["made_for_kids"] else
             "A small story with a problem (something is lost, mixed up, stuck or a surprise), three tries, and a happy ending. The lesson solves the problem. "
             "Talk to the child: ask, leave the answer for the next line, cheer. One short chant may come back; no other sentence is ever repeated or reworded.")
    return f"""Write a cartoon {'YouTube Short' if short else 'YouTube video'} for the channel "{cfg['name']}".
Niche: {cfg['niche']}
Tone: {cfg['tone']}
Hosts (always both on screen): {cfg['hosts']}
Topic: {topic}

Story: {story}
Rules:
- {size}. Both hosts speak.
- The first line is the hook: at most 12 words, in the middle of the trouble. No greeting, no "today we learn".
- End on the payoff, then one short ask.
- Never invent statistics, results or real people.
How it is animated (the hosts are drawn already; you direct them):
- "scene": the place only, no characters in it. 2 to 4 different places in the whole video; repeat the exact same words while it stays the same.
- "props": objects that pop up when their word is spoken, as [emoji, word]. The word must be in that shot's line. Real things you can see. 0 to 4 per shot, in most shots.
- "actions": what a host does, one of: {', '.join(script.ACTIONS)}. Match the feeling of the line.
- "text": at most 3 words on screen, only for a word worth reading. Usually empty.
Lessons from this channel's own past videos (follow every one):
{rules}

Reply with JSON only. "say" lines start with the speaker, one of: {', '.join(cfg['voices'])}.
The shape, with two shots of a different story:
{{"shots": [
 {{"section": "Hook", "visual": "{hosts[0]} finds an empty cookie jar", "scene": "sunny kitchen with a round table", "text": "GONE?!", "props": [["🍪", "cookie"]], "actions": {{"{hosts[0]}": "gasp"}}, "say": ["{hosts[0]}: Who ate my very last cookie?"]}},
 {{"section": "Clue", "visual": "{hosts[1]} hides behind paws", "scene": "sunny kitchen with a round table", "text": "", "props": [], "actions": {{"{hosts[1]}": "hide"}}, "say": ["{hosts[1]}: Cookie? What cookie? These are not crumbs."]}}
]}}"""


PARTS = ["the hook: a surprising moment about the topic, straight in, no greeting", "the first thing to learn or the first try", "the second thing, building on the first",
         "a game or challenge with the viewer: ask, pause, answer", "everything together, faster and happier", "the payoff, then one short ask and goodbye"]


def long_by_parts(cfg: dict, topic: str) -> dict:
    """Keyless models stop after about 50 words, so ask for a long video one part at a time."""
    shots: list[dict] = []
    for number, goal in enumerate(PARTS, 1):
        said = " / ".join(line for s in shots for line in s["say"])[-900:] or "nothing yet"
        prompt = prompt_for(cfg, topic, "long") + f"""

Write only part {number} of {len(PARTS)} now: {goal}.
Exactly 3 shots, all with the same "section" name (2 to 4 words). Each shot's "say" has 2 lines of 6 to 12 words.
Already said, don't repeat it: {said}"""

        def check(data: dict) -> list[dict]:
            part = [s for s in data.get("shots") or [] if isinstance(s, dict)][:4]
            for s in part:
                s["say"] = [str(x) for x in (s.get("say") if isinstance(s.get("say"), list) else [s.get("say")]) if x]
                s["section"] = part[0].get("section")
            script_text({"shots": part}, topic, cfg, 25, fewest=2)
            return part

        shots += llm.ask_json(prompt, check, attempts=5)
    return {"shots": shots}


def extras_prompt(cfg: dict, topic: str, script_text: str) -> str:
    return f"""Channel "{cfg['name']}": {cfg['niche']}. A video about "{topic}" has this script:

{script_text}

Write its YouTube details, true to the script. Reply with JSON only, exactly these keys:
{{"title_variants": [3 different titles, each under 60 characters],
"description": "2 to 4 sentences, the main search phrase in the first one",
"tags": [10 short tags], "hashtags": [3 words],
"pinned_comment": "one question for viewers",
"thumbnail": {{"A": "picture idea", "A_text": "at most 4 words", "B": "a clearly different picture idea", "B_text": "at most 4 words", "palette": ["#FFD93D", 3 more hex colors that fit]}}}}"""


def one_line(value, limit: int = 400) -> str:
    return re.sub(r"\s+", " ", str(value or "")).replace("[", "(").replace("]", ")").replace("<", "").replace(">", "").strip()[:limit]


def script_text(data: dict, topic: str, cfg: dict, least: int = 0, fewest: int = 4) -> str:
    """Model JSON -> script.md. Raises ValueError with a reason the model can act on."""
    shots = data.get("shots")
    if not isinstance(shots, list) or not fewest <= len(shots) <= 40 or not all(isinstance(s, dict) for s in shots):
        raise ValueError(f"shots must be a list of {fewest} to 40 objects")
    out = [f"# {one_line(topic)}", ""]
    for i, shot in enumerate(shots, 1):
        out.append(f"## S{i:02d} | {one_line(shot.get('section'), 60).replace('|', '/') or 'Scene'}")
        out.append(f"[VISUAL: {one_line(shot.get('visual'))}]")
        if one_line(shot.get("scene")):
            out.append(f"[SCENE: {one_line(shot['scene'], 160)}]")
        props = [(one_line(p[0], 12), one_line(p[1], 30).replace(",", "")) for p in shot.get("props") or [] if isinstance(p, list) and len(p) == 2 and str(p[0]).strip() and not str(p[0]).isascii()]
        if props:
            out.append("[PROP: " + ", ".join(f"{e.replace(' ', '')} {w}" for e, w in props[:4]) + "]")
        doing = shot.get("actions")
        acts = [f"{str(k).lower()} {str(v).lower()}" for k, v in doing.items() if str(k).lower() in cfg["cast"] and str(v).lower() in script.ACTIONS] if isinstance(doing, dict) else []
        if acts:
            out.append(f"[ACTION: {', '.join(acts)}]")
        if one_line(shot.get("text")):
            out.append(f"[TEXT: {one_line(shot['text'], 60)}]")
        say = shot.get("say")
        for line in say if isinstance(say, list) else [say]:
            who, _, words = one_line(line).partition(":")
            if words.strip():
                who = who.strip().lower()
                out.append(f"{'narrator' if who.startswith('narrat') or who in ('both', 'all', 'together') else who}: {words.strip()}")
        out.append("")
    text = "\n".join(out)
    try:
        spoken = sum(script.words(l["text"]) for s in script.parse(text, cfg) for l in s["lines"])
    except YtosError as error:
        raise ValueError(str(error)) from error
    if spoken < least:
        raise ValueError(f"only {spoken} spoken words in all; write at least {least}: longer lines and more shots")
    return text


def extras(data: dict, topic: str) -> dict[str, object]:
    meta = {
        "title_variants": [one_line(t, 100) for t in data.get("title_variants") or []][:3], "selected_title": 0,
        "description": str(data.get("description") or "").replace("<", "").replace(">", "").strip(),
        "tags": [one_line(t, 30) for t in data.get("tags") or [] if one_line(t)][:15],
        "hashtags": [re.sub(r"\W", "", str(t)) for t in data.get("hashtags") or [] if re.sub(r"\W", "", str(t))][:3],
        "pinned_comment": one_line(data.get("pinned_comment")),
        "thumbnail_text": [one_line((data.get("thumbnail") or {}).get(k), 28) for k in ("A_text", "B_text")] if isinstance(data.get("thumbnail"), dict) else [],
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

Long videos get both drawn automatically. To use your own, save `thumbnail_A.jpg` and `thumbnail_B.jpg` here: 1280x720, under 2 MB. B is used if A's click rate is low.
"""
    return {"metadata.json": meta, "thumbnail_brief.md": brief}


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
    if fmt == "long" and llm.keyless():
        text = script_text(long_by_parts(cfg, topic), topic, cfg)
    else:
        text = llm.ask_json(prompt_for(cfg, topic, fmt), lambda data: script_text(data, topic, cfg, 45 if fmt == "short" else 160), attempts=4)
    files = {"script.md": text, **llm.ask_json(extras_prompt(cfg, topic, text), lambda data: extras(data, topic), attempts=4)}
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
        video_id = generate(args.channel, args.topic, args.format)["video_id"]
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
                fh.write(f"video_id={video_id}\n")
        return 0
    failed = 0
    for name in channels():
        if channel(name).get("auto_make") is False:
            print(f"{name}: auto_make is off in config/channels.json")
            continue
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
