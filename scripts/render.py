#!/usr/bin/env python3
"""Render a video: Edge-TTS voice -> visuals -> one segment per shot with captions -> final.mp4 + QA.

  python scripts/render.py kidzulagum 20270101-colors        one video
  python scripts/render.py --pending                         every SCRIPTED video, and any still missing an image

Everything is cached by content, so after editing one line of script.md only that voice line and
that shot are made again. Visual per shot: assets/{shot}.mp4|jpg if you put one there (Google Flow,
OpenShorts, your own), else the shot's "source" in shots.json, else an AI image from the cue.
"""
from __future__ import annotations

import argparse
import os
import random
import re
import shutil
import subprocess
import sys
from pathlib import Path

from ytos import media, qa, script
from ytos.core import YtosError, channel, cli, iso, key_of, read_json, root, sha256, write_json, write_text
from ytos.state import all_states, folder_of, invalidate, is_at_least, load, save, transition

VERSION = 1  # bump to throw away cached segments after changing how they look
FPS = 30
SAMPLES = media.RATE // FPS
LINE_GAP = 0.15
TAIL = {"short": 0.15, "long": 0.5}
MOTIONS = ["in", "out", "left", "right"]


def ass_time(seconds: float) -> str:
    cs = max(0, round(seconds * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def srt_time(seconds: float) -> str:
    ms = max(0, round(seconds * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def ass_text(text: str) -> str:
    return text.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", " ")


def groups(words: list[dict], size: int) -> list[list[dict]]:
    """Caption chunks: at most `size` words, breaking after sentence punctuation."""
    out: list[list[dict]] = [[]]
    for word in words:
        if len(out[-1]) >= size:
            out.append([])
        out[-1].append(word)
        if word["text"][-1:] in ".!?":
            out.append([])
    return [g for g in out if g]


def ass_file(words: list[dict], title: str, seconds: float, fmt: dict, color: str) -> str:
    w, h = fmt["width"], fmt["height"]
    unit = min(w, h)
    bgr = f"&H00{color[5:7]}{color[3:5]}{color[1:3]}"
    font = os.environ.get("YTOS_FONT", "DejaVu Sans")
    margin = int(h * (0.24 if h > w else 0.07))  # Shorts: above the title and buttons
    style = f"{font},{{size}},&H00FFFFFF,&H00FFFFFF,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,{unit // 180},2,{{align}},{unit // 12},{unit // 12},{{margin}},1"
    head = "\n".join([
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {w}", f"PlayResY: {h}", "WrapStyle: 0", "", "[V4+ Styles]",
        "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding",
        "Style: Cap," + style.format(size=unit // 14, align=2, margin=margin),
        "Style: Title," + style.format(size=unit // 12, align=8, margin=int(h * (0.16 if h > w else 0.08))),
        "", "[Events]", "Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text", ""])
    events = []
    if title:
        events.append(f"Dialogue: 1,{ass_time(0)},{ass_time(seconds)},Title,,0,0,0,,{ass_text(title)}")
    chunks = groups(words, fmt["caption_words"])
    for i, chunk in enumerate(chunks):
        limit = chunks[i + 1][0]["start"] if i + 1 < len(chunks) else seconds
        for j, word in enumerate(chunk):  # one event per word: the spoken word is coloured
            end = chunk[j + 1]["start"] if j + 1 < len(chunk) else min(word["end"] + 0.4, limit)
            text = " ".join(f"{{\\c{bgr}&}}{ass_text(x['text'])}{{\\c&HFFFFFF&}}" if k == j else ass_text(x["text"]) for k, x in enumerate(chunk))
            if end > word["start"]:
                events.append(f"Dialogue: 0,{ass_time(word['start'])},{ass_time(end)},Cap,,0,0,0,,{text}")
    return head + "\n".join(events) + "\n"


def punctuated(line: dict, words: list[dict]) -> list[dict]:
    """Voice timings come without punctuation; show the script's own words when they line up."""
    shown = [t for t in line["text"].split() if script.words(t)]
    return [{**w, "text": t} for w, t in zip(words, shown)] if len(shown) == len(words) else words


def image_prompt(visual: str, cfg: dict) -> str:
    """Image models don't know the hosts' names and draw people instead, so say what each one is."""
    named = False
    for name, look in cfg["looks"].items():
        visual, count = re.subn(rf"\b{name}\b", look, visual, flags=re.I)
        named = named or count > 0
    cast = "" if named else f" Characters: {'; '.join(cfg['looks'].values())}."
    return f"{cfg['visual_style']}. {visual}.{cast} No text"


class Renderer:
    def __init__(self, state: dict):
        self.state, self.folder, self.cfg = state, folder_of(state), channel(state["channel"])
        self.fmt = self.cfg["formats"][state["format"]]
        self.work = self.folder / "work"
        self.used: set[Path] = set()
        self.count = {"stems_new": 0, "stems_cached": 0, "shots_new": 0, "shots_cached": 0}
        for name in ("audio", "visuals", "segments"):
            (self.work / name).mkdir(parents=True, exist_ok=True)

    def cached(self, path: Path, *also: Path) -> bool:
        self.used |= {path, *also}
        return all(p.is_file() for p in (path, *also))

    def stem(self, line: dict) -> tuple[Path, dict]:
        voice = self.cfg["voices"][line["speaker"]]
        engine = os.environ.get("YTOS_TTS") or "edge"
        settings = [line.get(k) or voice.get(k) for k in ("rate", "pitch", "volume")]
        path = self.work / "audio" / f"{key_of(engine, voice['voice'], settings, line['text'])}.mp3"
        info = path.with_suffix(".json")
        if self.cached(path, info):
            self.count["stems_cached"] += 1
        else:
            print(f"  voice {line['id']}")
            media.speak(line, voice, path)
            self.count["stems_new"] += 1
        return path, read_json(info)

    def visual(self, shot: dict) -> tuple[Path, str]:
        """(file, where it came from)."""
        for path in sorted((self.folder / "assets").glob(f"{shot['id']}.*")):
            if path.suffix.lower() in media.IMAGES | media.CLIPS:
                return path, "your asset"
        source = shot["source"]
        kind = source.get("type", "auto")
        if kind == "file":  # e.g. an OpenShorts clip in data/openshorts/
            path = (root() / str(source.get("path", ""))).resolve()
            if not path.is_relative_to(root().resolve()) or path.suffix.lower() not in media.IMAGES | media.CLIPS or not path.is_file():
                raise YtosError(f"{shot['id']}: source path must be an image or clip inside this repository: {source.get('path')!r}")
            return path, "file"
        if kind == "pinterest":
            return self.pinterest(shot, source), "pinterest"
        if kind != "auto":
            raise YtosError(f"{shot['id']}: unknown source type {kind!r} (auto, file or pinterest)")
        prompt = image_prompt(shot["visual"], self.cfg)
        seed = int(shot.get("seed") or int(key_of(self.state["channel"], self.state["video_id"]), 16) % 2**31)
        path = self.work / "visuals" / f"{key_of(prompt, seed, self.fmt['width'], self.fmt['height'])}.jpg"
        note = path.with_suffix(".json")
        if self.cached(path, note) and read_json(note)["from"] != "placeholder":
            return path, read_json(note)["from"]
        print(f"  image {shot['id']}")
        origin = media.make_image(prompt, self.fmt["width"], self.fmt["height"], seed, path)
        write_json(note, {"from": origin})
        return path, origin

    def pinterest(self, shot: dict, source: dict) -> Path:
        if source.get("rights_confirmed") is not True:
            raise YtosError(f"{shot['id']}: Pinterest clips belong to whoever made them. Set \"rights_confirmed\": true in shots.json only if you may use it.")
        query = str(source.get("query") or shot["visual"])
        path = self.work / "visuals" / f"{key_of('pinterest', query)}.mp4"
        if not self.cached(path):
            out = self.work / "pinterest"
            shutil.rmtree(out, ignore_errors=True)
            out.mkdir()
            done = subprocess.run([sys.executable, str(root() / "cloud/pinterest/pinterest_source.py"), "--out", str(out), "--", query])
            found = [p for p in out.rglob("*") if p.suffix.lower() in media.CLIPS]
            if done.returncode or not found:
                raise YtosError(f"{shot['id']}: no Pinterest video found for {query!r}")
            media.ffmpeg("-i", found[0], "-an", "-c:v", "libx264", path)
            shutil.rmtree(out)
        return path

    def segment(self, index: int, shot: dict, visual: Path, frames: int, words: list[dict]) -> Path:
        w, h = self.fmt["width"], self.fmt["height"]
        captions = ass_file(words, shot["on_screen_text"], frames / FPS, self.fmt, self.cfg["caption_color"])
        motion = shot.get("motion") or MOTIONS[index % len(MOTIONS)]
        if motion not in MOTIONS:
            raise YtosError(f"{shot['id']}: motion must be one of {', '.join(MOTIONS)}")
        path = self.work / "segments" / f"{key_of(VERSION, sha256(visual), captions, frames, w, h, motion)}.mp4"
        if self.cached(path):
            self.count["shots_cached"] += 1
            return path
        print(f"  shot {shot['id']}: {frames / FPS:.1f}s")
        ass = self.work / "captions.ass"
        write_text(ass, captions)
        if visual.suffix.lower() in media.IMAGES:
            p = f"(on/{frames})"
            zoom, x = {"in": (f"1+0.12*{p}", "(iw-iw/zoom)/2"), "out": (f"1.12-0.12*{p}", "(iw-iw/zoom)/2"),
                       "left": ("1.12", f"(iw-iw/zoom)*(1-{p})"), "right": ("1.12", f"(iw-iw/zoom)*{p}")}[motion]
            source = ["-i", visual.resolve()]
            fit = (f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,crop={w * 2}:{h * 2},"
                   f"zoompan=z='{zoom}':x='{x}':y='(ih-ih/zoom)/2':d={frames}:s={w}x{h}:fps={FPS}")
        else:
            source = ["-stream_loop", "-1", "-i", visual.resolve()]
            fit = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps={FPS}"
        part = path.with_suffix(".part.mp4")
        media.ffmpeg(*source, "-vf", f"{fit},setsar=1,ass=captions.ass", "-frames:v", frames, "-an", "-c:v", "libx264", "-preset", "veryfast",
                     "-crf", "20", "-pix_fmt", "yuv420p", "-video_track_timescale", "15360", part.resolve(), cwd=self.work)
        part.replace(path)
        self.count["shots_new"] += 1
        return path

    def music(self) -> Path | None:
        places = [self.folder / "assets"] + ([root() / self.cfg["music_dir"]] if self.cfg.get("music_dir") else [])
        for i, place in enumerate(places):
            tracks = sorted(p for p in place.glob("music.*" if i == 0 else "*") if p.suffix.lower() in {".mp3", ".wav", ".m4a", ".ogg"})
            if tracks:
                return random.Random(self.state["video_id"]).choice(tracks)
        return None

    def run(self) -> None:
        shots = read_json(self.folder / "shots.json")["shots"]
        voice, segments, timeline, lines, srt = bytearray(), [], [], [], []
        for index, shot in enumerate(shots):
            audio, words = bytearray(), []
            for line in shot["lines"]:
                stem, info = self.stem(line)
                data = media.pcm(stem)
                at, seconds = len(audio) / 2 / media.RATE, len(data) / 2 / media.RATE
                estimated = not info["words"]
                spoken = punctuated(line, info["words"] or media.estimate_words(line["text"], seconds))
                lines.append({"id": line["id"], "text": line["text"], "words": spoken, "seconds": seconds, "engine": info["engine"], "estimated": estimated})
                words += [{**x, "start": x["start"] + at, "end": x["end"] + at} for x in spoken]
                audio += data + b"\0\0" * int(LINE_GAP * media.RATE)
            audio += b"\0\0" * int((shot["pause"] + TAIL[self.state["format"]]) * media.RATE)
            frames = -(-(len(audio) // 2) // SAMPLES)
            audio += b"\0\0" * (frames * SAMPLES - len(audio) // 2)  # whole frames, so sound never drifts
            start = len(voice) / 2 / media.RATE
            visual, origin = self.visual(shot)
            segments.append(self.segment(index, shot, visual, frames, words))
            voice += audio
            timeline.append({"id": shot["id"], "section": shot["section"], "start": round(start, 3), "end": round(start + frames / FPS, 3), "visual": origin})
            srt += [(start + g[0]["start"], start + g[-1]["end"], " ".join(x["text"] for x in g)) for g in groups(words, 8)]
        total = len(voice) / 2 / media.RATE
        self.mux(segments, voice, total)

        write_text(self.folder / "captions.srt", "\n".join(f"{i}\n{srt_time(a)} --> {srt_time(b)}\n{t}\n" for i, (a, b, t) in enumerate(srt, 1)))
        write_json(self.folder / "timeline.json", {"shots": timeline, "seconds": round(total, 3)})
        write_json(self.folder / "chapters.json", chapters(timeline) if self.state["format"] == "long" else [])
        for path in self.work.glob("*/*"):  # drop what no shot uses any more
            if path.is_file() and path not in self.used and path.parent.name in {"audio", "visuals", "segments"}:
                path.unlink()
        self.state["render"] = {
            "at": iso(), "final_sha256": sha256(self.folder / "final.mp4"), "script_key": script.content_key(self.state),
            "seconds": round(total, 1), "run_id": os.environ.get("GITHUB_RUN_ID"), "reused": self.count,
        }
        save(self.state)
        qa.run(self.state, {"seconds": total, "lines": lines, "shots": timeline, "reused": self.count})

    def mux(self, segments: list[Path], voice: bytes, total: float) -> None:
        pcm, listing = self.work / "voice.pcm", self.work / "concat.txt"
        pcm.write_bytes(voice)
        write_text(listing, "".join(f"file 'segments/{p.name}'\n" for p in segments))
        raw = ["-f", "s16le", "-ar", media.RATE, "-ac", 1, "-i", pcm]
        track, mixed = self.music(), self.work / "mix.wav"
        if track:
            media.ffmpeg(*raw, "-stream_loop", "-1", "-i", track, "-filter_complex",
                         f"[1:a]aresample={media.RATE},aformat=channel_layouts=mono,volume=0.10,afade=t=out:st={max(total - 2, 0)}:d=2[m];[0:a][m]amix=inputs=2:duration=first:normalize=0",
                         "-t", total, mixed)
        else:
            media.ffmpeg(*raw, mixed)
        m = media.loudness(mixed)
        if "inf" in m["input_i"]:
            raise YtosError("The voice track is silent")
        norm = (f"loudnorm=I=-14:TP=-1.5:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}"
                f":measured_thresh={m['input_thresh']}:offset={m['target_offset']}")
        part = self.folder / "final.part.mp4"
        media.ffmpeg("-f", "concat", "-safe", "0", "-i", listing, "-i", mixed, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-af", norm,
                     "-ar", media.RATE, "-ac", "2", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", part)
        part.replace(self.folder / "final.mp4")
        pcm.unlink()
        mixed.unlink()


def chapters(timeline: list[dict]) -> list[dict]:
    """YouTube needs the first at 0:00, at least three, each 10 seconds or longer. Else none."""
    marks: list[dict] = []
    for shot in timeline:
        if marks and (marks[-1]["title"] == shot["section"] or shot["start"] - marks[-1]["start"] < 10):
            continue
        marks.append({"start": int(shot["start"]), "title": shot["section"]})
    if marks and timeline[-1]["end"] - marks[-1]["start"] < 10:
        marks.pop()
    return marks if len(marks) >= 3 else []


def render(state: dict) -> None:
    if is_at_least(state, "SCHEDULED") or state.get("upload"):
        raise YtosError(f"{state['channel']}/{state['video_id']} is already uploaded; it can't be rendered again")
    if state["status"] == "IDEATED":
        raise YtosError("No script yet. Write it, then run: python scripts/pipeline.py submit CHANNEL VIDEO_ID")
    script.sync(state)
    invalidate(state, "rendering again")
    print(f"Rendering {state['channel']}/{state['video_id']}")
    Renderer(state).run()
    transition(state, "RENDERED", f"{state['render']['seconds']}s")
    failed = [c for c in qa.load(state) if c["level"] == "FAIL"]
    print(f"RENDERED {state['channel']}/{state['video_id']}: " + ("; ".join(c["message"] for c in failed) if failed else "QA passed") + ". See preview_report.md")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("channel", nargs="?")
    parser.add_argument("video_id", nargs="?")
    parser.add_argument("--pending", action="store_true")
    args = parser.parse_args()
    if not args.pending:
        if not args.video_id:
            parser.error("give CHANNEL VIDEO_ID, or --pending")
        render(load(args.channel, args.video_id))
        return 0
    failed = 0
    waiting = all_states("SCRIPTED")
    waiting += [s for s in all_states("RENDERED") if any(c["code"] == "placeholder_visual" for c in qa.load(s))]  # try the images again
    for state in waiting:
        try:
            render(state)
        except YtosError as error:  # one bad video must not stop the others
            failed += 1
            print(f"::error::{state['channel']}/{state['video_id']}: {error}")
    return 1 if failed else 0


if __name__ == "__main__":
    cli(main)
