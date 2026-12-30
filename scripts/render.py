#!/usr/bin/env python3
"""Render a video: Edge-TTS voice -> visuals -> one segment per shot with captions -> final.mp4 + QA.

  python scripts/render.py kidzulagum 20270101-colors        one video
  python scripts/render.py --pending                         every SCRIPTED video, and any still missing an image

Everything is cached by content, so after editing one line of script.md only that voice line and
that shot are made again. A shot is a Google Flow clip (ytos/flow.py) or a cartoon of the hosts
(ytos/cartoon.py), by the channel's "engine", unless you put
assets/{shot}.mp4|jpg there (Google Flow, OpenShorts, your own) or set its "source" in shots.json.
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

from ytos import flow, media, qa, script, sound
from ytos.core import YtosError, channel, cli, iso, key_of, read_json, root, sha256, write_json, write_text
from ytos.state import all_states, folder_of, invalidate, is_at_least, load, save, transition

VERSION = 2  # bump to throw away cached segments after changing how they look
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


def ass_file(words: list[dict], title: str, seconds: float, fmt: dict, color: str, font: str = "Lilita One") -> str:
    w, h = fmt["width"], fmt["height"]
    unit = min(w, h)
    bgr = f"&H00{color[5:7]}{color[3:5]}{color[1:3]}"
    margin = int(h * (0.24 if h > w else 0.07))  # Shorts: above the title and buttons
    style = f"{font},{{size}},&H00FFFFFF,&H00FFFFFF,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,{unit // 130},3,{{align}},{unit // 12},{unit // 12},{{margin}},1"
    head = "\n".join([
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {w}", f"PlayResY: {h}", "WrapStyle: 0", "", "[V4+ Styles]",
        "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding",
        "Style: Cap," + style.format(size=unit // 12, align=2, margin=margin),
        "Style: Title," + style.format(size=unit // 9, align=8, margin=int(h * (0.16 if h > w else 0.08))),
        "", "[Events]", "Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text", ""])
    events = []
    if title:
        events.append(f"Dialogue: 1,{ass_time(0)},{ass_time(seconds)},Title,,0,0,0,,{ass_text(title)}")
    chunks = groups(words, fmt["caption_words"])
    for i, chunk in enumerate(chunks):
        limit = chunks[i + 1][0]["start"] if i + 1 < len(chunks) else seconds
        for j, word in enumerate(chunk):  # one event per word: the spoken word is coloured
            end = chunk[j + 1]["start"] if j + 1 < len(chunk) else min(word["end"] + 0.4, limit)
            text = " ".join(f"{{\\c{bgr}&\\fscx112\\fscy112}}{ass_text(x['text'])}{{\\c&HFFFFFF&\\fscx100\\fscy100}}" if k == j else ass_text(x["text"]) for k, x in enumerate(chunk))
            if end > word["start"]:
                events.append(f"Dialogue: 0,{ass_time(word['start'])},{ass_time(end)},Cap,,0,0,0,,{text}")
    return head + "\n".join(events) + "\n"


def punctuated(line: dict, words: list[dict]) -> list[dict]:
    """Voice timings come without punctuation; show the script's own words when they line up."""
    shown = [t for t in line["text"].split() if script.words(t)]
    return [{**w, "text": t} for w, t in zip(words, shown)] if len(shown) == len(words) else words


def set_prompt(scene: str, cfg: dict) -> str:
    """Scenery only: the characters are drawn by us, never by an image model."""
    for name in cfg["voices"]:
        scene = re.sub(rf"\b{name}\b('s)?", "", scene, flags=re.I)
    return f"{cfg['set_style']}. Empty background scenery, wide shot, open floor in front, nobody there, no people, no animals, no characters, no text: {scene.strip()}"


def indoors(scene: str) -> bool:
    return bool(re.search(r"room|kitchen|sofa|couch|\bbed|house|home|indoor|shop|store|mall|class|office|hall", scene, re.I))


def prop_times(props: list[dict], words: list[dict], seconds: float) -> list[float]:
    """When each prop's word is spoken; the rest are spread over the shot."""
    plain = lambda t: re.sub(r"[^\w]", "", t.lower())  # noqa: E731
    out, used = [], set()
    for i, prop in enumerate(props):
        want = [plain(w) for w in prop["word"].split() if plain(w)]
        hit = next((k for k, w in enumerate(words) if want and k not in used and plain(w["text"]).startswith(want[-1][:max(3, len(want[-1]) - 1)])), None)
        if hit is not None:
            used.add(hit)
        out.append(words[hit]["start"] if hit is not None else 0.35 + (seconds * 0.55) * i / max(len(props), 1))
    return out


def image_prompt(visual: str, cfg: dict) -> str:
    """Image models don't know the hosts' names and draw people instead, so say what each one is."""
    named = False
    looks = cfg.get("looks") or {c["name"].lower(): c["look"] for c in cfg.get("characters", [])}
    for name, look in looks.items():
        visual, count = re.subn(rf"\b{name}\b", look, visual, flags=re.I)
        named = named or count > 0
    cast = "" if named else f" Characters: {'; '.join(looks.values())}."
    return f"{cfg.get('visual_style') or cfg['film_style']}. {visual}.{cast} No text"


def cartoon_file() -> str:
    return str(Path(script.__file__).with_name("cartoon.py"))


class Renderer:
    def __init__(self, state: dict):
        self.state, self.folder, self.cfg = state, folder_of(state), channel(state["channel"])
        self.fmt = dict(self.cfg["formats"][state["format"]])
        self.fmt["caption_words"] = self.cfg.get("caption_words", self.fmt["caption_words"])
        self.work = self.folder / "work"
        self.used: set[Path] = set()
        self.clips: dict[str, Path] = {}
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
        if kind not in ("auto", "still"):
            raise YtosError(f"{shot['id']}: unknown source type {kind!r} (auto, still, file or pinterest)")
        if kind == "auto" and shot["id"] in self.clips:
            return self.clips[shot["id"]], "flow"
        if kind == "auto" and self.cfg.get("cast"):
            return self.backdrop(shot)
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

    def flow_clips(self, shots: list[dict], seconds: dict[str, float]) -> None:
        """Collect this video's Google Flow clips, or say which ones the PC still has to make."""
        mine = [s for s in shots if s["source"].get("type", "auto") == "auto" and not list((self.folder / "assets").glob(f"{s['id']}.*"))]
        jobs, ready = flow.jobs(self.state, mine, seconds), 0
        for job in jobs:
            path = self.work / "visuals" / f"flow-{job['key']}.mp4"
            if flow.fetch(job["key"], path):
                ready += 1
                self.used.add(path)
                self.clips[job["shot"]] = path
        self.state["flow"] = {"needed": len(jobs), "ready": ready}
        save(self.state)
        if ready < len(jobs):
            raise flow.WaitingForClips(f"{ready} of {len(jobs)} Google Flow clips are ready; the PC worker makes the rest")

    def frame(self) -> Path | None:
        """The channel's border and badge, drawn once."""
        look = self.cfg.get("frame")
        if not look:
            return None
        import skia

        from ytos.cartoon import fill, line

        w, h, logo = self.fmt["width"], self.fmt["height"], root() / look["logo"]
        path = self.work / "visuals" / f"frame-{key_of(look, w, h, sha256(logo))}.png"
        if self.cached(path):
            return path
        surface = skia.Surface(w, h)
        c, edge = surface.getCanvas(), 18 if h > w else 14
        c.clear(0)
        hole = skia.Path()
        hole.addRect(skia.Rect.MakeWH(w, h))
        hole.addRRect(skia.RRect.MakeRectXY(skia.Rect.MakeLTRB(edge, edge, w - edge, h - edge), edge * 2, edge * 2))
        hole.setFillType(skia.PathFillType.kEvenOdd)
        c.drawPath(hole, fill(look["color"]))
        size = 96 if h > w else 72
        font = skia.Font(skia.Typeface.MakeFromFile(str(root() / "assets" / "fonts" / "LilitaOne-Regular.ttf")), size * 0.5)
        x = y = edge * 3
        c.drawRoundRect(skia.Rect.MakeXYWH(x, y, size + 58 + font.measureText(look["label"]), size + 20), size, size, fill("#000000", 0.45))
        disc = skia.Path().addCircle(x + 10 + size / 2, y + 10 + size / 2, size / 2)
        c.save()
        c.clipPath(disc, doAntiAlias=True)
        c.drawImageRect(skia.Image.open(str(logo)), skia.Rect.MakeXYWH(x + 10, y + 10, size, size), skia.SamplingOptions(skia.CubicResampler.Mitchell()))
        c.restore()
        c.drawPath(disc, line("#ffffff", 5))
        c.drawString(look["label"], x + size + 28, y + 10 + size * 0.67, font, fill("#ffffff"))
        surface.makeImageSnapshot().save(str(path), skia.kPNG)
        return path

    def backdrop(self, shot: dict) -> tuple[Path | None, str]:
        """The set for a cartoon shot. None means the built-in drawn landscape."""
        prompt = set_prompt(shot["scene"] or self.cfg["set_default"], self.cfg)
        seed = int(key_of(self.state["channel"], shot["scene"]), 16) % 2**31
        path = self.work / "visuals" / f"{key_of(prompt, seed, self.fmt['width'], self.fmt['height'])}.jpg"
        note = path.with_suffix(".json")
        if not (self.cached(path, note) and read_json(note)["from"] != "placeholder"):
            print(f"  set {shot['id']}: {shot['scene'] or self.cfg['set_default']}")
            write_json(note, {"from": media.make_image(prompt, self.fmt["width"], self.fmt["height"], seed, path, clean=True)})
        origin = read_json(note)["from"]
        return (None, "cartoon, drawn set") if origin == "placeholder" else (path, f"cartoon, {origin} set")

    def cartoon(self, index: int, shot: dict, backdrop: Path | None, frames: int, words: list[dict], lines: list[dict], new_set: bool, last: bool) -> tuple[Path, list[tuple[float, str]]]:
        """Animate the hosts. Returns the segment and when its sound effects play."""
        w, h, seconds = self.fmt["width"], self.fmt["height"], frames / FPS
        captions = ass_file(words, shot["on_screen_text"], seconds, self.fmt, self.cfg["caption_color"], self.cfg.get("caption_font", "Lilita One"))
        art = [(p, media.emoji_art(p["emoji"], self.work / "visuals")) for p in shot["props"]]
        art = [(p, file) for p, file in art if file]
        self.used |= {file for _, file in art}
        times = prop_times([p for p, _ in art], words, seconds)
        engine = [sha256(root_file) for root_file in (Path(cartoon_file()), Path(sound.__file__))]
        path = self.work / "segments" / f"{key_of(VERSION, engine, backdrop and sha256(backdrop), captions, frames, w, h, index, lines, [p['emoji'] for p, _ in art], times, shot['actions'], new_set, last, self.cfg['cast'])}.mp4"
        hits = [(0.0, "whoosh")] * new_set + [(t, "pop") for t in times] + [(0.5, "sparkle")] * last
        hits += [(lines[0]["start"] if lines else 0.3, "boing")] * any(a in ("jump", "gasp", "spin") for a in shot["actions"].values())
        if self.cached(path):
            self.count["shots_cached"] += 1
            return path, hits
        print(f"  shot {shot['id']}: {seconds:.1f}s of animation")
        import numpy as np
        import skia

        from ytos import cartoon

        props = [skia.Image.open(str(file)) for _, file in art]
        scene = cartoon.Scene(w, h, FPS, seconds, self.cfg["cast"], lines, backdrop=skia.Image.open(str(backdrop)) if backdrop else None, props=props,
                              prop_times=times, actions=shot["actions"], index=index, new_set=new_set, party=last, accent=self.cfg["caption_color"], indoors=indoors(shot["scene"] or self.cfg["set_default"]))
        write_text(self.work / f"captions-{index}.ass", captions)
        part = path.with_suffix(".part.mp4")
        fonts = str(root() / "assets" / "fonts").replace("\\", "/").replace(":", "\\:")
        command = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}", "-r", str(FPS), "-i", "-", "-vf", f"ass=captions-{index}.ass:fontsdir='{fonts}',format=yuv420p",
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-video_track_timescale", "15360", str(part.resolve())]
        pixels = np.zeros((h, w, 4), np.uint8)
        canvas = skia.Surface(pixels, colorType=skia.kRGBA_8888_ColorType).getCanvas()
        with (self.work / "ffmpeg.log").open("w+") as log:
            encoder = subprocess.Popen(command, cwd=self.work, stdin=subprocess.PIPE, stderr=log)
            try:
                for frame in range(frames):
                    scene.draw(canvas, frame / FPS)
                    encoder.stdin.write(pixels.data)
                encoder.stdin.close()
            except BrokenPipeError:
                pass
            if encoder.wait():
                log.seek(0)
                raise YtosError(f"ffmpeg failed on {shot['id']}: {log.read()[-400:]}")
        part.replace(path)
        self.count["shots_new"] += 1
        return path, hits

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
        captions = ass_file(words, shot["on_screen_text"], frames / FPS, self.fmt, self.cfg["caption_color"], self.cfg.get("caption_font", "Lilita One"))
        motion = shot.get("motion") or MOTIONS[index % len(MOTIONS)]
        if motion not in MOTIONS:
            raise YtosError(f"{shot['id']}: motion must be one of {', '.join(MOTIONS)}")
        frame = self.frame()
        path = self.work / "segments" / f"{key_of(VERSION, sha256(visual), captions, frames, w, h, motion, frame and frame.name)}.mp4"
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
            have = float(next(s for s in media.probe(visual)["streams"] if s["codec_type"] == "video").get("duration") or 0)
            slower = min(max(frames / FPS / have, 1), 1.3) if have else 1  # a slightly short clip is slowed, not looped
            fit = f"setpts={slower:.4f}*PTS,fps={FPS},scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h}"
        part = path.with_suffix(".part.mp4")
        fonts = str(root() / "assets" / "fonts").replace("\\", "/").replace(":", "\\:")
        look = f"{fit},setsar=1"
        if frame:
            source += ["-i", frame.resolve()]
            look += "[v];[v][1:v]overlay=0:0"
        media.ffmpeg(*source, "-filter_complex", f"[0:v]{look},ass=captions.ass:fontsdir='{fonts}'", "-frames:v", frames, "-an", "-c:v", "libx264", "-preset", "veryfast",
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
        place, spoken_shots = None, []
        for shot in shots:
            audio, words, spoken_lines = bytearray(), [], []
            for line in shot["lines"]:
                stem, info = self.stem(line)
                data = media.pcm(stem)
                at, seconds = len(audio) / 2 / media.RATE, len(data) / 2 / media.RATE
                estimated = not info["words"]
                spoken = punctuated(line, info["words"] or media.estimate_words(line["text"], seconds))
                lines.append({"id": line["id"], "text": line["text"], "words": spoken, "seconds": seconds, "engine": info["engine"], "estimated": estimated})
                words += [{**x, "start": x["start"] + at, "end": x["end"] + at} for x in spoken]
                spoken_lines.append({"speaker": line["speaker"], "start": round(at, 3), "seconds": round(seconds, 3), "mouth": sound.mouth(data, FPS)})
                audio += data + b"\0\0" * int(LINE_GAP * media.RATE)
            audio += b"\0\0" * int((shot["pause"] + TAIL[self.state["format"]]) * media.RATE)
            frames = -(-(len(audio) // 2) // SAMPLES)
            audio += b"\0\0" * (frames * SAMPLES - len(audio) // 2)  # whole frames, so sound never drifts
            spoken_shots.append((shot, audio, frames, words, spoken_lines))
        if self.cfg.get("engine") == "flow":
            self.flow_clips(shots, {shot["id"]: frames / FPS for shot, _, frames, _, _ in spoken_shots})
        for index, (shot, audio, frames, words, spoken_lines) in enumerate(spoken_shots):
            shot["scene"] = shot["scene"] or (place or "")  # a set stays until the next SCENE
            new_set, place = place is None or shot["scene"] != place, shot["scene"]
            start = len(voice) / 2 / media.RATE
            visual, origin = self.visual(shot)
            if origin.startswith("cartoon"):
                clip, hits = self.cartoon(index, shot, visual, frames, words, spoken_lines, new_set, index == len(shots) - 1)
                segments.append(clip)
                audio = sound.mix(bytes(audio), hits)
            else:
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
        self.thumbnails(shots)
        self.state["render"] = {
            "at": iso(), "final_sha256": sha256(self.folder / "final.mp4"), "script_key": script.content_key(self.state),
            "seconds": round(total, 1), "run_id": os.environ.get("GITHUB_RUN_ID"), "reused": self.count,
            "thumbnails": {n: sha256(self.folder / n) for n in self.made},
        }
        save(self.state)
        qa.run(self.state, {"seconds": total, "lines": lines, "shots": timeline, "reused": self.count, "titles": [s["on_screen_text"] for s in shots]})

    def thumbnails(self, shots: list[dict]) -> None:
        """thumbnail_A and _B for long videos, unless you put your own there."""
        made = (self.state.get("render") or {}).get("thumbnails") or {}
        self.made = []
        if self.state["format"] != "long" or not self.cfg.get("cast"):
            return
        import skia

        from ytos import cartoon

        words = read_json(self.folder / "metadata.json").get("thumbnail_text") or []
        props = [p["emoji"] for s in shots for p in s["props"]]
        for i, letter in enumerate("AB"):
            if any(made.get(p.name) != sha256(p) for p in self.folder.glob(f"thumbnail_{letter}.*")):  # yours
                continue
            art = [media.emoji_art(e, self.work / "visuals") for e in list(dict.fromkeys(props))[i:i + 1]]
            backdrop, _ = self.backdrop(shots[min(i * (len(shots) // 2), len(shots) - 1)])
            cast = self.cfg["cast"]
            scene = cartoon.Scene(1280, 720, FPS, 2, cast, [], backdrop=skia.Image.open(str(backdrop)) if backdrop else None, props=[skia.Image.open(str(a)) for a in art if a], prop_times=[0.0] * len(art),
                                  actions={cast[0]: "gasp" if i == 0 else "laugh", cast[1]: "point" if i == 0 else "gasp"}, index=i * 3, accent=self.cfg["caption_color"])
            surface = skia.Surface(1280, 720)
            canvas = surface.getCanvas()
            scene.draw(canvas, 1.45)
            text = str(words[i]).upper()[:28] if i < len(words) else ""
            face = skia.Typeface.MakeFromFile(str(root() / "assets" / "fonts" / "LilitaOne-Regular.ttf"))
            size = 150.0
            while text and skia.Font(face, size).measureText(text) > 1160:
                size -= 6
            font = skia.Font(face, size)
            x = (1280 - font.measureText(text)) / 2
            canvas.drawString(text, x, 150, font, cartoon.line("#1b1220", size * 0.2))
            canvas.drawString(text, x, 150, font, cartoon.fill(self.cfg["caption_color"] if i == 0 else "#ffffff"))
            path = self.folder / f"thumbnail_{letter}.jpg"
            surface.makeImageSnapshot().save(str(path), skia.kJPEG, 90)
            self.made.append(path.name)

    def mux(self, segments: list[Path], voice: bytes, total: float) -> None:
        pcm, listing = self.work / "voice.pcm", self.work / "concat.txt"
        pcm.write_bytes(voice)
        write_text(listing, "".join(f"file 'segments/{p.name}'\n" for p in segments))
        raw = ["-f", "s16le", "-ar", media.RATE, "-ac", 1, "-i", pcm]
        track, mixed = self.music(), self.work / "mix.wav"
        if not track and self.cfg.get("music_mood"):
            tune = self.work / "tune.pcm"
            tune.write_bytes(sound.music(total, self.state["video_id"], self.cfg["music_mood"]))
            media.ffmpeg(*raw, "-f", "s16le", "-ar", media.RATE, "-ac", 1, "-i", tune, "-filter_complex",
                         f"[0:a]asplit[v][key];[1:a]volume=0.30,afade=t=out:st={max(total - 1.5, 0)}:d=1.5[m];[m][key]sidechaincompress=threshold=0.03:ratio=5:attack=20:release=350[low];[v][low]amix=inputs=2:duration=first:normalize=0", mixed)
            tune.unlink()
        elif track:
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
    try:
        Renderer(state).run()
    finally:
        flow.write_queue()
    transition(state, "RENDERED", f"{state['render']['seconds']}s")
    flow.write_queue()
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
        try:
            render(load(args.channel, args.video_id))
        except flow.WaitingForClips as error:
            print(f"WAITING {args.channel}/{args.video_id}: {error}")
        return 0
    failed = 0
    waiting = all_states("SCRIPTED")
    waiting += [s for s in all_states("RENDERED") if any(c["code"] == "placeholder_visual" for c in qa.load(s))]  # try the images again
    for state in waiting:
        try:
            render(state)
        except flow.WaitingForClips as error:
            print(f"WAITING {state['channel']}/{state['video_id']}: {error}")
        except YtosError as error:  # one bad video must not stop the others
            failed += 1
            print(f"::error::{state['channel']}/{state['video_id']}: {error}")
    return 1 if failed else 0


if __name__ == "__main__":
    cli(main)
