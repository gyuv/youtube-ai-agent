#!/usr/bin/env python3
"""Title and thumbnail swap queue. yt-monitor fills it when the 24-hour click rate is low.

  ab_swap.py list
  ab_swap.py apply [ID]      change the title/thumbnail on YouTube (all queued ones, or one)
  ab_swap.py cancel ID

Only titles and thumbnails that were in the approved package are ever used.
"""
from __future__ import annotations

import argparse

from ytos.core import YtosError, channel, cli, iso, read_json, root, write_json
from ytos.state import folder_of, load, require_approved, save


def _path():
    return root() / "memory" / "ab_queue.json"


def queue() -> dict:
    return read_json(_path(), {"version": 1, "items": []})


def enqueue(state: dict, snapshot: dict) -> dict | None:
    """Queue the next unused title (and thumbnail B, once) if the click rate is under the threshold."""
    cfg = channel(state["channel"])
    ctr = snapshot.get("ctr_pct")
    if ctr is None or ctr >= cfg["ctr_threshold_pct"] or snapshot["impressions"] < cfg["min_impressions_for_swap"]:
        return None
    data = queue()
    name = f"{state['channel']}/{state['video_id']}"
    if any(i["video"] == name for i in data["items"]):
        return None  # one swap per video: more would make the numbers unreadable
    folder = folder_of(state)
    titles = read_json(folder / "metadata.json")["title_variants"]
    current = state["youtube"]["title"]
    other = next((t for t in titles if t != current), None)
    thumb = next((p.name for p in sorted(folder.glob("thumbnail_B.*")) if p.suffix.lower() in {".jpg", ".png"}), None)
    if not other:
        return None
    item = {"id": f"swap-{len(data['items']) + 1:03d}", "video": name, "status": "QUEUED", "queued_at": iso(), "reason": f"24h click rate {ctr}% is under {cfg['ctr_threshold_pct']}%",
            "ctr_before": ctr, "ctr_after": None, "from_title": current, "to_title": other, "to_thumbnail": thumb}
    data["items"].append(item)
    write_json(_path(), data)
    return item


def apply(item: dict, youtube=None) -> None:
    from ytos.youtube import YouTube

    state = load(*item["video"].split("/", 1))
    require_approved(state, skip=("final.mp4",))  # the video file isn't needed, everything used here is
    folder = folder_of(state)
    if item["to_title"] not in read_json(folder / "metadata.json")["title_variants"]:
        raise YtosError(f"{item['id']}: that title is not in the approved package")
    if youtube is None:
        youtube = YouTube(channel(state["channel"]))
        youtube.require_right_channel()
    youtube.set_title(state["youtube"]["id"], item["to_title"])
    state["youtube"]["title"] = item["to_title"]
    save(state)
    if item["to_thumbnail"]:
        youtube.set_thumbnail(state["youtube"]["id"], folder / item["to_thumbnail"])
    data = queue()
    next(i for i in data["items"] if i["id"] == item["id"]).update(status="APPLIED", applied_at=iso())
    write_json(_path(), data)
    print(f"{item['id']}: {item['video']} is now \"{item['to_title']}\"")


def record_after(item_id: str, ctr: float) -> None:
    data = queue()
    next(i for i in data["items"] if i["id"] == item_id)["ctr_after"] = ctr
    write_json(_path(), data)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["list", "apply", "cancel"])
    parser.add_argument("id", nargs="?")
    args = parser.parse_args()
    data = queue()
    if args.command == "list":
        for i in data["items"]:
            print(f"{i['id']} {i['status']:<9} {i['video']}: \"{i['from_title']}\" -> \"{i['to_title']}\"" + (f" + {i['to_thumbnail']}" if i["to_thumbnail"] else ""))
        print(f"{len(data['items'])} swap(s)")
        return 0
    chosen = [i for i in data["items"] if i["status"] == "QUEUED" and args.id in (None, i["id"])]
    if args.id and not chosen:
        raise YtosError(f"No queued swap {args.id}")
    if args.command == "cancel":
        if not args.id:
            parser.error("cancel needs an ID")
        chosen[0]["status"] = "CANCELLED"
        write_json(_path(), data)
        print("Cancelled")
        return 0
    for item in chosen:
        apply(item)
    print(f"{len(chosen)} applied")
    return 0


if __name__ == "__main__":
    cli(main)
