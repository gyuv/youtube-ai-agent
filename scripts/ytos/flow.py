"""Google Flow clips: what each shot needs, and what the PC worker has delivered.

The cloud decides (flow.json per video, pipeline/flow_queue.json for all of them). The worker on the
owner's PC (cloud/flow/flow-github.mjs) makes the clips and uploads them to the "flow-clips" release,
named by a key of everything that shapes the clip, so a finished clip is never paid for twice.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import requests

from .core import YtosError, channel, key_of, read_json, release_url, root, write_json
from .state import all_states, folder_of

RELEASE = "flow-clips"
SHORTEST, LONGEST = 4, 15  # seconds Flow can make


class WaitingForClips(YtosError):
    pass


def prompt(shot: dict, cfg: dict) -> tuple[str, list[dict]]:
    """The shot comes first: Flow titles a clip by how its prompt starts, and lost clips are found by title."""
    visual = shot["visual"].rstrip(". ")
    present = [c for c in cfg["characters"] if any(re.search(rf"(?<!\w){re.escape(n)}(?!\w)", visual, re.I) for n in [c["name"], *c.get("also", [])])]
    looks = " ".join(f"{c['name']} is {c['look']}." for c in present)
    return f"{visual}. {looks} {cfg['film_style']}. One continuous shot, no cuts. No text, letters, captions or logos anywhere. No real people.".replace("  ", " "), present


def jobs(state: dict, shots: list[dict], seconds: dict[str, float]) -> list[dict]:
    """One job per shot. A job is kept while its prompt is the same and it is long enough, because
    a voice line can come back a few frames longer and that must not cost another clip."""
    cfg, folder = channel(state["channel"]), folder_of(state)
    before = {j["shot"]: j for j in read_json(folder / "flow.json", {"jobs": []})["jobs"]}
    fmt = cfg["formats"][state["format"]]
    out = []
    for shot in shots:
        text, cast = prompt(shot, cfg)
        base = key_of(text, [c["name"] for c in cast], shot.get("take", 1))
        length = min(max(math.ceil(seconds[shot["id"]] + 0.2), SHORTEST), LONGEST)
        old = before.get(shot["id"])
        if old and old["base"] == base and -1 <= old["seconds"] - length <= 3:
            length = old["seconds"]
        out.append({"shot": shot["id"], "key": key_of(base, length), "base": base, "seconds": length, "aspect": "9:16" if fmt["height"] > fmt["width"] else "16:9",
                    "prompt": text, "characters": [{"name": c["name"], "also": c.get("also", []), "look": c["look"]} for c in cast]})
    write_json(folder / "flow.json", {"jobs": out})
    return out


def fetch(key: str, path: Path) -> bool:
    """Download a finished clip. False while the worker hasn't delivered it."""
    if path.is_file():
        return True
    part = path.with_suffix(".part")
    try:
        with requests.get(release_url(RELEASE, f"{key}.mp4"), stream=True, timeout=120) as res:
            if res.status_code == 404:
                return False
            res.raise_for_status()
            with part.open("wb") as fh:
                for block in res.iter_content(1 << 20):
                    fh.write(block)
        part.replace(path)
        return True
    except requests.RequestException as error:
        raise YtosError(f"Could not download clip {key}: {error}") from error
    finally:
        part.unlink(missing_ok=True)


def write_queue() -> int:
    """Everything the PC worker may still have to make, oldest video first."""
    waiting = []
    for state in all_states("SCRIPTED"):
        path = folder_of(state) / "flow.json"
        if path.is_file():
            waiting += [{"channel": state["channel"], "video_id": state["video_id"], **{k: v for k, v in job.items() if k != "base"}} for job in read_json(path)["jobs"]]
    write_json(root() / "pipeline" / "flow_queue.json", {"release": RELEASE, "jobs": waiting})
    return len(waiting)
