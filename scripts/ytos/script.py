"""script.md is the source of truth for what is said and shown; shots.json is derived from it.

    # Title
    ## S01 | Hook
    [VISUAL: what the viewer sees]
    [TEXT: words on screen]
    [SCENE: sunny kitchen with a big window]
    [PROP: 🍎 apple, 🍌 banana]
    [ACTION: milo jump, coco clap]
    [PAUSE: 0.8]
    milo: Hello friends!
    coco <rate=+10% pitch=+5Hz>: Can you say red?

SCENE is the background and stays until the next SCENE. A PROP pops up when its word is spoken.
One spoken line per line. Speakers are the channel's voices in config/channels.json.
Blank lines, "> notes" and <!-- comments --> are ignored; anything else is an error, so a typo
can never drop a line silently.
"""
from __future__ import annotations

import re

from .core import YtosError, channel, key_of, read_json, sha256, write_json
from .state import folder_of

SHOT = re.compile(r"^##\s+(S\d{2,3})\s*\|\s*(.+?)\s*$")
CUE = re.compile(r"^\[(VISUAL|TEXT|PAUSE|SCENE|PROP|ACTION):\s*(.*?)\s*\]$", re.I)
LINE = re.compile(r"^([A-Za-z][\w-]*)\s*(?:<([^>]*)>)?\s*:\s*(.+)$")
TAG = {"rate": re.compile(r"^[+-]\d{1,3}%$"), "volume": re.compile(r"^[+-]\d{1,3}%$"), "pitch": re.compile(r"^[+-]\d{1,3}Hz$")}
WORDS_PER_MINUTE = 150
ACTIONS = ["wave", "jump", "clap", "dance", "point", "spin", "gasp", "laugh", "sad", "hide", "nod", "shake"]
KEEP = ("source", "seed", "motion", "take")  # shots.json fields script.md doesn't carry


def parse(text: str, cfg: dict) -> list[dict]:
    shots: list[dict] = []
    text = re.sub(r"<!--.*?-->", lambda m: "\n" * m[0].count("\n"), text, flags=re.S)
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith(">") or line.startswith("# "):
            continue
        where = f"script.md line {number}"
        if match := SHOT.match(line):
            if any(s["id"] == match[1] for s in shots):
                raise YtosError(f"{where}: shot {match[1]} appears twice")
            shots.append({"id": match[1], "section": match[2], "visual": "", "on_screen_text": "", "scene": "", "props": [], "actions": {}, "pause": 0.0, "lines": []})
            continue
        if not shots:
            raise YtosError(f"{where}: expected a shot heading such as '## S01 | Hook' first")
        shot = shots[-1]
        if match := CUE.match(line):
            kind = match[1].upper()
            if kind == "PAUSE":
                try:
                    shot["pause"] = min(max(float(match[2].rstrip("s")), 0.0), 10.0)
                except ValueError as error:
                    raise YtosError(f"{where}: PAUSE needs seconds, e.g. [PAUSE: 0.8]") from error
            elif kind == "SCENE":
                shot["scene"] = match[2]
            elif kind == "PROP":
                for part in match[2].split(","):
                    emoji, _, word = part.strip().partition(" ")
                    if not emoji or emoji.isascii():
                        raise YtosError(f"{where}: PROP needs an emoji and its word, e.g. [PROP: 🍎 apple]")
                    shot["props"].append({"emoji": emoji, "word": word.strip()})
                shot["props"] = shot["props"][:5]
            elif kind == "ACTION":
                for part in match[2].lower().split(","):
                    who, _, what = part.strip().partition(" ")
                    if who not in cfg["voices"] or what.strip() not in ACTIONS:
                        raise YtosError(f"{where}: ACTION is a host and one of {', '.join(ACTIONS)}. Got {part.strip()!r}")
                    shot["actions"][who] = what.strip()
            else:
                shot["visual" if kind == "VISUAL" else "on_screen_text"] = match[2]
            continue
        match = LINE.match(line)
        if not match or match[1].lower() not in cfg["voices"]:
            raise YtosError(f"{where}: not a cue or a spoken line. Speakers here: {', '.join(cfg['voices'])}. Got: {line[:60]!r}")
        spoken = {"id": f"{shot['id']}-L{len(shot['lines']) + 1:02d}", "speaker": match[1].lower(), "text": match[3].strip()}
        for part in (match[2] or "").split():
            name, _, value = part.partition("=")
            if name not in TAG or not TAG[name].match(value):
                raise YtosError(f"{where}: bad voice tag {part!r}. Use rate=+10% pitch=+5Hz volume=-10%")
            spoken[name] = value
        shot["lines"].append(spoken)
    if not shots:
        raise YtosError("script.md has no shots")
    for shot in shots:
        if not shot["lines"]:
            raise YtosError(f"Shot {shot['id']} has no spoken line")
        if not shot["visual"]:
            raise YtosError(f"Shot {shot['id']} has no [VISUAL: ...] cue")
    return shots


def sync(state: dict) -> dict:
    """Rebuild shots.json from script.md, keeping per-shot sources chosen in shots.json."""
    folder = folder_of(state)
    cfg = channel(state["channel"])
    shots = parse((folder / "script.md").read_text(encoding="utf-8"), cfg)
    path = folder / "shots.json"
    old = read_json(path, {"shots": []})
    previous = {s.get("id"): s for s in old.get("shots", [])}
    for shot in shots:
        kept = {k: previous[shot["id"]][k] for k in KEEP if shot["id"] in previous and k in previous[shot["id"]]}
        shot.update({"source": {"type": "auto"}, **kept})
        shot["est_seconds"] = round(sum(words(l["text"]) for l in shot["lines"]) * 60 / WORDS_PER_MINUTE + shot["pause"], 1)
    data = {"schema": 1, "channel": state["channel"], "video_id": state["video_id"], "format": state["format"], "shots": shots}
    if data != old:
        write_json(path, data)
    return data


def words(text: str) -> int:
    """By spaces and dashes: splitting on letters breaks Tamil, whose vowel signs aren't letters to Python."""
    return sum(any(c.isalnum() for c in part) for part in re.split(r"[\s—–]+", text))


def content_key(state: dict) -> str:
    """Changes whenever the rendered video would: script, shots or a dropped-in asset."""
    folder = folder_of(state)
    assets = folder / "assets"
    files = sorted(p for p in assets.rglob("*") if p.is_file()) if assets.is_dir() else []
    return key_of(sha256(folder / "script.md"), sha256(folder / "shots.json"), [[p.name, sha256(p)] for p in files])


def features(state: dict) -> dict:
    """Measurable facts about a script. Lessons can only turn into checks on these."""
    folder = folder_of(state)
    shots = read_json(folder / "shots.json")["shots"]
    meta = read_json(folder / "metadata.json", {"title_variants": [""]})
    timeline = {t["id"]: t["end"] - t["start"] for t in read_json(folder / "timeline.json", {"shots": []})["shots"]}
    seconds = [timeline.get(s["id"], s.get("est_seconds", 0)) for s in shots]
    intro = [s for s in shots if s["section"] == shots[0]["section"]]
    titles = meta.get("title_variants") or [""]
    count = sum(words(l["text"]) for s in shots for l in s["lines"])
    return {
        "intro_words": sum(words(l["text"]) for s in intro for l in s["lines"]),
        "first_shot_seconds": round(seconds[0], 1),
        "max_shot_seconds": round(max(seconds), 1),
        "duration_seconds": round(sum(seconds), 1),
        "title_length": len(titles[min(meta.get("selected_title", 0), len(titles) - 1)]),
        "words_per_minute": round(count * 60 / max(sum(seconds), 1)),
        "shot_count": len(shots),
    }
