"""FFmpeg, Edge-TTS voices and free image sources."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import shutil
import subprocess
import tarfile
import time
import unicodedata
import urllib.parse
from pathlib import Path

import requests

from .core import YtosError, env, root, write_json

RATE = 48000
IMAGES = {".jpg", ".jpeg", ".png", ".webp"}
CLIPS = {".mp4", ".mov", ".webm", ".mkv", ".m4v"}


def ffmpeg(*args, cwd: Path | None = None) -> str:
    """Run ffmpeg; returns stderr, where the analysis filters write their results."""
    if not shutil.which("ffmpeg"):
        raise YtosError("ffmpeg is not installed (apt install ffmpeg / brew install ffmpeg)")
    done = subprocess.run(["ffmpeg", "-y", "-hide_banner", "-nostdin", *map(str, args)], cwd=cwd, capture_output=True, text=True, errors="replace")
    if done.returncode:
        raise YtosError(f"ffmpeg failed: {done.stderr.strip()[-600:]}")
    return done.stderr


def probe(path: Path) -> dict:
    done = subprocess.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)], capture_output=True, text=True)
    if done.returncode:
        raise YtosError(f"ffprobe can't read {path.name}: {done.stderr.strip()[-200:]}")
    return json.loads(done.stdout)


def pcm(path: Path) -> bytes:
    """Decode to 48 kHz mono s16le with the trailing silence cut, so lines sit close together."""
    trim = "areverse,silenceremove=start_periods=1:start_threshold=-50dB,areverse"
    done = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-i", str(path), "-af", trim, "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"], capture_output=True)
    if done.returncode or not done.stdout:
        raise YtosError(f"Can't decode {path.name}: {done.stderr.decode(errors='replace')[-200:]}")
    return done.stdout


# ── Voices ──


async def _edge(line: dict, voice: dict, path: Path) -> list[dict]:
    import edge_tts

    options = {k: line.get(k) or voice.get(k) for k in ("rate", "volume", "pitch") if line.get(k) or voice.get(k)}
    words, audio = [], bytearray()
    async for chunk in edge_tts.Communicate(line["text"], voice["voice"], boundary="WordBoundary", **options).stream():
        if chunk["type"] == "audio":
            audio += chunk["data"]
        elif chunk["type"] == "WordBoundary":
            start = chunk["offset"] / 1e7
            words.append({"text": chunk["text"], "start": round(start, 3), "end": round(start + chunk["duration"] / 1e7, 3)})
    if len(audio) < 1000:
        raise RuntimeError("no audio returned")
    path.write_bytes(audio)
    return words


def estimate_words(text: str, seconds: float) -> list[dict]:
    parts = text.split()
    total = sum(len(p) + 1 for p in parts)
    out, at = [], 0.0
    for part in parts:
        end = at + seconds * (len(part) + 1) / total
        out.append({"text": part, "start": round(at, 3), "end": round(end, 3)})
        at = end
    return out


def speak(line: dict, voice: dict, path: Path) -> None:
    """Write path (.mp3) and path.json (word timings). YTOS_TTS=tone is an offline test stand-in."""
    engine = env("YTOS_TTS") or "edge"
    part = path.with_suffix(".part.mp3")
    if engine == "tone":
        seconds = max(0.4, len(line["text"].split()) * 0.4)
        ffmpeg("-f", "lavfi", "-i", f"sine=frequency=330:duration={seconds},tremolo=f=5:d=0.9", "-q:a", "5", part)
        words = estimate_words(line["text"], seconds)
    else:
        for attempt in range(4):
            try:
                words = asyncio.run(_edge(line, voice, part))
                break
            except ImportError as error:
                raise YtosError("edge-tts is not installed: pip install -r scripts/requirements-ytos.txt") from error
            except Exception as error:  # noqa: BLE001 - the service fails in many ways; all are worth a retry
                if attempt == 3:
                    raise YtosError(f"Edge-TTS could not voice {line['id']}: {str(error)[:200]}") from error
                time.sleep(4 * (attempt + 1))
    write_json(path.with_suffix(".json"), {"engine": engine, "text": line["text"], "words": words})
    part.replace(path)


# ── Images: Cloudflare and Hugging Face with a free token, Pollinations without one ──


def _cloudflare(prompt: str, w: int, h: int, seed: int) -> bytes:
    res = requests.post(
        f"https://api.cloudflare.com/client/v4/accounts/{env('CLOUDFLARE_ACCOUNT_ID')}/ai/run/@cf/black-forest-labs/flux-1-schnell",
        headers={"Authorization": f"Bearer {env('CLOUDFLARE_API_TOKEN')}"}, json={"prompt": prompt[:2000], "steps": 8, "seed": seed}, timeout=120)
    res.raise_for_status()
    return base64.b64decode(res.json()["result"]["image"])


def _huggingface(prompt: str, w: int, h: int, seed: int) -> bytes:
    res = requests.post(
        "https://router.huggingface.co/hf-inference/models/black-forest-labs/FLUX.1-schnell",
        headers={"Authorization": f"Bearer {env('HF_TOKEN')}"},
        json={"inputs": prompt, "parameters": {"width": w, "height": h, "seed": seed}}, timeout=180)
    res.raise_for_status()
    return res.content


def _pollinations(prompt: str, w: int, h: int, seed: int) -> bytes:
    res = requests.get(
        "https://image.pollinations.ai/prompt/" + urllib.parse.quote(prompt[:900], safe=""),
        params={"width": w, "height": h, "seed": seed, "model": env("POLLINATIONS_MODEL") or "flux", "nologo": "true", "safe": "true"},
        headers={"Authorization": f"Bearer {env('POLLINATIONS_TOKEN')}"} if env("POLLINATIONS_TOKEN") else {}, timeout=180)
    res.raise_for_status()
    return res.content


_failures: dict[str, int] = {}


def make_image(prompt: str, width: int, height: int, seed: int, path: Path, clean: bool = False) -> str:
    """Returns the provider used, or "placeholder" (which QA refuses to pass)."""
    if env("YTOS_IMAGES") != "placeholder":
        scale = 1344 / max(width, height)
        w, h = (int(v * scale) // 8 * 8 for v in (width, height))
        makers = [("cloudflare", _cloudflare)] * bool(env("CLOUDFLARE_ACCOUNT_ID") and env("CLOUDFLARE_API_TOKEN"))
        makers += [("huggingface", _huggingface)] * bool(env("HF_TOKEN")) + [("pollinations", _pollinations)] * (not clean)  # it stamps its logo
        for name, make in makers:
            for attempt in range(4):
                if _failures.get(name, 0) >= 8:  # an outage costs minutes, not hours
                    break
                part = path.with_name(path.stem + ".part")
                try:
                    data = make(prompt, w, h, seed)
                    if len(data) < 5000:
                        raise RuntimeError("reply was not an image")
                    part.write_bytes(data)
                    ffmpeg("-i", part, "-frames:v", "1", "-q:v", "2", path)
                    _failures[name] = 0
                    return name
                except (requests.RequestException, RuntimeError, KeyError, ValueError) as error:
                    _failures[name] = _failures.get(name, 0) + 1
                    status = getattr(getattr(error, "response", None), "status_code", type(error).__name__)
                    said = getattr(getattr(error, "response", None), "text", "") or ""
                    print(f"  image from {name} failed ({status}) {' '.join(said.split())[:200] if status == 400 else ''}")
                    if attempt < 3:  # keyless Pollinations answers 402 until about 45 seconds have passed
                        time.sleep(45 if status in (402, 429) else 6 * (attempt + 1))
                finally:
                    part.unlink(missing_ok=True)
    ffmpeg("-f", "lavfi", "-i", f"color=c=0x{seed % 0x808080 + 0x404040:06x}:s={width}x{height}", "-frames:v", "1", path)
    return "placeholder"


EMOJI = ("https://registry.npmjs.org/@lobehub/fluent-emoji-3d/-/fluent-emoji-3d-1.1.0.tgz",  # Microsoft Fluent 3D emoji, MIT
         "Wlq2lVStTnr8BDpIJ0pEnTKO4LuDxxqTEhTvRtD1DLRF0me7ogeRQjKoehDHXuVJ2Qaecgl5wRBv60lUAG3h7g==")


def emoji_art(emoji: str, folder: Path) -> Path | None:
    """The 3D picture for an emoji, kept in the video's work folder. None if the set has no such one."""
    points = [f"{ord(ch):04x}" for ch in emoji]
    bare = [x for x in points if x != "fe0f"]
    path = folder / f"emoji-{'-'.join(bare)}.webp"
    if path.is_file():
        return path
    archive = root() / ".cache" / "emoji-3d.tgz"
    if not archive.is_file():
        try:
            res = requests.get(EMOJI[0], timeout=180)
            res.raise_for_status()
        except requests.RequestException as error:
            raise YtosError(f"Could not download the emoji pictures: {error}") from error
        if base64.b64encode(hashlib.sha512(res.content).digest()).decode() != EMOJI[1]:
            raise YtosError("The emoji pictures don't match their checksum")
        archive.parent.mkdir(exist_ok=True)
        part = archive.with_suffix(".part")
        part.write_bytes(res.content)
        part.replace(archive)
    with tarfile.open(archive) as tar:
        for name in ("-".join(points), "-".join(bare), "-".join(bare) + "-fe0f"):
            try:
                path.write_bytes(tar.extractfile(f"package/assets/{name}.webp").read())
                return path
            except KeyError:
                continue
    print(f"  no picture for {emoji}")
    return None


def missing_letters(text: str, family: str) -> list[str]:
    """Letters the bundled caption font can't draw. Emoji are left to the system font."""
    import skia

    file = {"Lilita One": "LilitaOne-Regular.ttf", "Coiny": "Coiny-Regular.ttf"}.get(family)
    if not file:
        return []
    face = skia.Typeface.MakeFromFile(str(root() / "assets" / "fonts" / file))
    letters = sorted({c for c in text if c.isalpha() or unicodedata.category(c).startswith("M") and c != "\ufe0f"})
    return [c for c, glyph in zip(letters, face.unicharsToGlyphs([ord(c) for c in letters])) if not glyph]


# ── Analysis ──


def loudness(path: Path) -> dict:
    report = ffmpeg("-i", path, "-af", "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json", "-vn", "-f", "null", "-")
    return json.loads(report[report.rindex("{"): report.rindex("}") + 1])


def detect(path: Path) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """(black spans, silent spans) in seconds."""
    report = ffmpeg("-i", path, "-vf", "blackdetect=d=0.2:pix_th=0.10", "-af", "silencedetect=noise=-45dB:d=1.5", "-f", "null", "-")
    black = [(float(a), float(b)) for a, b in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", report)]
    starts = [float(v) for v in re.findall(r"silence_start: (-?[\d.]+)", report)]
    ends = [float(v) for v in re.findall(r"silence_end: ([\d.]+)", report)]
    return black, list(zip(starts, ends + [float("inf")] * (len(starts) - len(ends))))
