#!/usr/bin/env python3
"""Build the public dashboard: site/index.html plus data.json, into OUT (default _site).

Holds only what the public repository already shows. CONNECTED lists the channels whose YouTube
secret exists; the secret itself never gets here.
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import ab_swap
import lessons_engine
import preflight_check
from monitor import recommend
from ytos import qa
from ytos.core import channels, cli, env, iso, preview_url, read_json, root, write_json
from ytos.state import all_states, folder_of


def video(state: dict) -> dict:
    folder = folder_of(state)
    meta = read_json(folder / "metadata.json", {"_": 0})
    checks = []
    if state["status"] == "RENDERED":
        checks = qa.load(state) + preflight_check.run(state)
    out = {k: state[k] for k in ("channel", "video_id", "topic", "format", "status")}
    out.update({
        "title": (state.get("youtube") or {}).get("title") or (meta.get("title_variants") or [state["topic"]])[meta.get("selected_title", 0)],
        "description": meta.get("description", ""), "seconds": (state.get("render") or {}).get("seconds"), "sha": ((state.get("render") or {}).get("final_sha256") or "")[:12],
        "clips": state.get("flow") if state["status"] == "SCRIPTED" else None,
        "preview": preview_url(state) if state["status"] in ("RENDERED", "APPROVED") and (state.get("render") or {}).get("run_id") else None,
        "problems": [{"level": c["level"], "message": c["message"]} for c in checks if c["level"] != "PASS"],
        "lines": [{"shot": s["id"], "section": s["section"], "text": " ".join(l["text"] for l in s["lines"])} for s in read_json(folder / "shots.json", {"shots": []})["shots"]],
        "youtube": {k: (state.get("youtube") or {}).get(k) for k in ("url", "publish_at", "published_at")},
        "views": (state["monitoring"].get("live") or {}).get("viewCount"),
        "checkpoints": {n: {k: c.get(k) for k in ("views", "ctr_pct", "average_view_pct", "label", "final")} for n, c in state["monitoring"]["checkpoints"].items()},
    })
    return out


def build(out: Path) -> dict:
    retention = read_json(root() / "memory" / "retention.json", {"_": 0})
    connected = env("CONNECTED").split()
    data = {
        "updated": iso(), "repo": env("GITHUB_REPOSITORY"),
        "channels": [{"key": k, "name": c["name"], "connected": k in connected, "channel_id_set": bool(c.get("youtube_channel_id")), "next": [t.removesuffix(" (close to a winner)") for t in recommend(k, 4)],
                      "lessons": lessons_engine.active_rules(k),
                      "drops": [{"title": v["title"], "id": vid, **d} for vid, v in retention.get(k, {}).items() for d in v["drops"]][-12:] if k in retention else []}
                     for k, c in channels().items()],
        "videos": [video(s) for s in reversed(all_states())],
        "swaps": [{k: i[k] for k in ("id", "video", "status", "to_title", "ctr_before", "ctr_after")} for i in ab_swap.queue()["items"][-10:]],
    }
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / "data.json", data)
    shutil.copy(root() / "site" / "index.html", out / "index.html")
    return data


def main() -> int:
    data = build(Path(sys.argv[1] if len(sys.argv) > 1 else "_site"))
    print(f"Built the dashboard with {len(data['videos'])} video(s)")
    return 0


if __name__ == "__main__":
    cli(main)
