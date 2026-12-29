"""The state machine. pipeline/{channel}/{video_id}/state.json is the only record of a video's status.

IDEATED -> SCRIPTED -> RENDERED -> APPROVED -> SCHEDULED -> PUBLISHED -> MONITORED

Forward moves go one step at a time and each has a guard. The only move back is `invalidate`
(something changed before upload), which also withdraws the approval.
"""
from __future__ import annotations

from pathlib import Path

from .core import YtosError, channel, iso, read_json, root, sha256, video_dir, write_json

ORDER = ["IDEATED", "SCRIPTED", "RENDERED", "APPROVED", "SCHEDULED", "PUBLISHED", "MONITORED"]
REQUIRED = ["final.mp4", "metadata.json", "script.md", "shots.json"]
OPTIONAL = ["captions.srt", "chapters.json"]


def create(channel_name: str, video_id: str, topic: str, fmt: str | None = None) -> dict:
    cfg = channel(channel_name)
    fmt = fmt or cfg["default_format"]
    if fmt not in cfg["formats"]:
        raise YtosError(f"Unknown format {fmt!r}: use {' or '.join(cfg['formats'])}")
    folder = video_dir(channel_name, video_id)
    if (folder / "state.json").exists():
        raise YtosError(f"{channel_name}/{video_id} already exists")
    state = {
        "schema": 1, "channel": channel_name, "video_id": video_id, "topic": topic, "format": fmt,
        "status": "IDEATED", "approved": False, "approval": None, "render": None, "upload": None,
        "youtube": None, "monitoring": {"checkpoints": {}},
        "history": [{"at": iso(), "from": None, "to": "IDEATED", "note": "created"}],
    }
    save(state)
    return state


def load(channel_name: str, video_id: str) -> dict:
    state = read_json(video_dir(channel_name, video_id) / "state.json")
    if state.get("status") not in ORDER:
        raise YtosError(f"{channel_name}/{video_id}: unknown status {state.get('status')!r}")
    if (state.get("channel"), state.get("video_id")) != (channel_name, video_id):
        raise YtosError(f"{channel_name}/{video_id}: state.json belongs to {state.get('channel')}/{state.get('video_id')}")
    return state


def folder_of(state: dict) -> Path:
    return video_dir(state["channel"], state["video_id"])


def save(state: dict) -> None:
    write_json(folder_of(state) / "state.json", state)


def all_states(*statuses: str) -> list[dict]:
    found = [load(p.parent.parent.name, p.parent.name) for p in sorted((root() / "pipeline").glob("*/*/state.json"))]
    return [s for s in found if not statuses or s["status"] in statuses]


def is_at_least(state: dict, status: str) -> bool:
    return ORDER.index(state["status"]) >= ORDER.index(status)


def approvable_files(folder: Path) -> list[Path]:
    files = [folder / n for n in REQUIRED] + [folder / n for n in OPTIONAL if (folder / n).is_file()]
    return files + sorted(p for p in folder.glob("thumbnail_*") if p.suffix.lower() in {".jpg", ".png"})


def hashes(folder: Path) -> dict[str, str]:
    missing = [n for n in REQUIRED if not (folder / n).is_file()]
    if missing:
        hint = " (run: python scripts/pipeline.py fetch CHANNEL VIDEO_ID)" if "final.mp4" in missing else ""
        raise YtosError(f"Missing {', '.join(missing)}{hint}")
    return {p.name: sha256(p) for p in approvable_files(folder)}


def approval_problems(state: dict, skip: tuple[str, ...] = ()) -> list[str]:
    """Why this video may not go to YouTube. Empty means approved and byte-for-byte unchanged."""
    if state.get("approved") is not True:
        return ["approved is not true"]
    approved = (state.get("approval") or {}).get("assets") or {}
    if not all(name in approved for name in REQUIRED):
        return ["there is no approval record with file hashes (was state.json edited by hand?)"]
    folder = folder_of(state)
    current = {p.name: sha256(p) for p in approvable_files(folder) if p.is_file() and p.name not in skip}
    problems = [f"{n} is missing" for n in approved if n not in current and n not in skip]
    problems += [f"{n} changed after approval" for n, h in current.items() if n in approved and approved[n] != h]
    problems += [f"{n} was added after approval" for n in current if n not in approved]
    return problems


def require_approved(state: dict, skip: tuple[str, ...] = ()) -> None:
    problems = approval_problems(state, skip)
    if problems:
        raise YtosError(f"REFUSED {state['channel']}/{state['video_id']}: {'; '.join(problems)}. Review and approve it again.")


def _guard(state: dict, to: str) -> str | None:
    folder = folder_of(state)
    youtube = state.get("youtube") or {}
    if to == "SCRIPTED" and not all((folder / n).is_file() for n in ("script.md", "shots.json", "metadata.json")):
        return "script.md, shots.json and metadata.json are required"
    if to == "RENDERED" and not (state.get("render") or {}).get("final_sha256"):
        return "nothing has been rendered"
    if to == "APPROVED":
        return "; ".join(approval_problems(state)) or None
    if to == "SCHEDULED" and not youtube.get("id"):
        return "there is no YouTube video id"
    if to == "PUBLISHED" and not youtube.get("published_at"):
        return "YouTube has not confirmed it is published"
    if to == "MONITORED" and not state["monitoring"]["checkpoints"].get("30d", {}).get("final"):
        return "the 30-day checkpoint is not complete"
    return None


def transition(state: dict, to: str, note: str = "") -> None:
    here = state["status"]
    if to not in ORDER or ORDER.index(to) != ORDER.index(here) + 1:
        raise YtosError(f"Illegal transition {here} -> {to} for {state['channel']}/{state['video_id']}")
    problem = _guard(state, to)
    if problem:
        raise YtosError(f"Cannot move {state['channel']}/{state['video_id']} to {to}: {problem}")
    state["status"] = to
    state["history"].append({"at": iso(), "from": here, "to": to, "note": note})
    save(state)


def invalidate(state: dict, reason: str, to: str = "SCRIPTED") -> None:
    """Go back before upload because an input changed. Always withdraws the approval."""
    here = state["status"]
    if is_at_least(state, "SCHEDULED") or state.get("upload"):
        raise YtosError(f"{state['channel']}/{state['video_id']} is already uploaded or uploading; it can't be changed")
    if ORDER.index(to) > ORDER.index(here):
        raise YtosError(f"invalidate can't move forward ({here} -> {to})")
    state.update(approved=False, approval=None)
    if here != to:
        state["status"] = to
        state["history"].append({"at": iso(), "from": here, "to": to, "note": reason})
    save(state)


def approve(state: dict, by: str) -> None:
    from . import qa, script

    if state["status"] == "APPROVED":
        if not approval_problems(state):
            return
        invalidate(state, "files changed after approval", "RENDERED")
    if state["status"] != "RENDERED":
        raise YtosError(f"Only a RENDERED video can be approved; this one is {state['status']}")
    folder = folder_of(state)
    assets = hashes(folder)
    render = state["render"]
    if assets["final.mp4"] != render["final_sha256"]:
        raise YtosError("final.mp4 is not the file that was rendered. Fetch or render it again.")
    if script.content_key(state) != render["script_key"]:
        raise YtosError("script.md or shots.json changed after the render. Render again first.")
    failures = [c["message"] for c in qa.load(state) if c["level"] == "FAIL"]
    from preflight_check import run as preflight

    failures += [c["message"] for c in preflight(state) if c["level"] == "FAIL"]
    if failures:
        raise YtosError("Not approvable: " + "; ".join(failures))
    state.update(approved=True, approval={"at": iso(), "by": by, "assets": assets})
    transition(state, "APPROVED", f"approved by {by}")
