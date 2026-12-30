"""Paths, channel config, .env loading and small file helpers."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

VIDEO_ID = re.compile(r"^[a-z0-9][a-z0-9-]{2,79}$")


class YtosError(RuntimeError):
    """An expected failure with a message meant for the operator."""


def root() -> Path:
    return Path(os.environ.get("YTOS_ROOT") or Path(__file__).resolve().parents[2])


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso(when: dt.datetime | None = None) -> str:
    return (when or now()).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text: str) -> dt.datetime:
    try:
        when = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        raise YtosError(f"Not an ISO date-time: {text!r}") from error
    if when.tzinfo is None:
        raise YtosError(f"{text!r} has no time zone: add Z or an offset such as +05:30")
    return when.astimezone(dt.timezone.utc)


def read_json(path: Path, default=None):
    if not path.is_file():
        if default is not None:
            return default
        raise YtosError(f"Missing {path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise YtosError(f"{path} is not valid JSON: {error}") from error


def write_text(path: Path, text: str) -> None:
    """Atomic: a crash never leaves a half-written state file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_json(path: Path, data) -> None:
    write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def key_of(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]


def load_env() -> None:
    """Read .env without overriding real environment variables (GitHub Secrets win)."""
    path = root() / ".env"
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", line)
        if match and not os.environ.get(match[1]):
            os.environ[match[1]] = match[2].strip("\"'")


def env(name: str) -> str:
    return os.environ.get(name, "").strip()


def channels() -> dict:
    return read_json(root() / "config" / "channels.json")["channels"]


def channel(name: str) -> dict:
    data = read_json(root() / "config" / "channels.json")
    if name not in data["channels"]:
        raise YtosError(f"Unknown channel {name!r}. Known: {', '.join(data['channels'])}")
    return {**data.get("defaults", {}), **data["channels"][name], "key": name}


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:50].strip("-") or "video"


def video_dir(channel_name: str, video_id: str) -> Path:
    channel(channel_name)  # a known channel key can't be a path trick
    if not VIDEO_ID.match(video_id):
        raise YtosError(f"Bad video id {video_id!r}: use lower-case letters, digits and hyphens")
    return root() / "pipeline" / channel_name / video_id


def release_url(tag: str, name: str) -> str:
    repo = env("GITHUB_REPOSITORY")
    if not repo:
        import subprocess

        remote = subprocess.run(["git", "-C", str(root()), "remote", "get-url", "origin"], capture_output=True, text=True).stdout.strip()
        repo = "/".join(re.sub(r"\.git$", "", remote).replace(":", "/").split("/")[-2:])
    return f"https://github.com/{repo}/releases/download/{tag}/{name}"


def preview_url(state: dict) -> str:
    """Where yt-render puts a finished video (scripts/publish_previews.sh)."""
    return release_url("yt-previews", f"{state['channel']}--{state['video_id']}.mp4")


def topics(cfg: dict) -> list[str]:
    found = list(cfg.get("topics") or [])
    if cfg.get("topics_file"):
        path = root() / cfg["topics_file"]
        if path.is_file():
            found += [t.strip() for t in path.read_text(encoding="utf-8").splitlines() if t.strip() and not t.startswith("#")]
    return found


def cli(main) -> None:
    """Run a script's main(); expected failures print one line, not a traceback."""
    import sys

    load_env()
    try:
        sys.exit(main() or 0)
    except YtosError as error:
        prefix = "::error::" if env("GITHUB_ACTIONS") else "ERROR: "
        print(f"{prefix}{error}", file=sys.stderr)
        sys.exit(1)
