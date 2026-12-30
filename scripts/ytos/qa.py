"""Checks on the rendered file, written to qa.json and preview_report.md."""
from __future__ import annotations

from .core import channel, iso, read_json, sha256, write_json, write_text
from .media import detect, loudness, missing_letters, probe
from .script import words
from .state import folder_of


def load(state: dict) -> list[dict]:
    report = read_json(folder_of(state) / "qa.json", {})
    if report.get("final_sha256") != (state.get("render") or {}).get("final_sha256"):
        return [{"level": "FAIL", "code": "qa_missing", "message": "there is no QA report for this render"}]
    return report["checks"]


def clock(seconds: float) -> str:
    return f"{int(seconds) // 60}:{seconds % 60:04.1f}"


def run(state: dict, info: dict) -> list[dict]:
    from preflight_check import run as preflight

    folder = folder_of(state)
    final = folder / "final.mp4"
    cfg = channel(state["channel"])
    fmt = cfg["formats"][state["format"]]
    checks: list[dict] = []

    def add(ok: bool, code: str, message: str, level: str = "FAIL") -> None:
        checks.append({"level": "PASS" if ok else level, "code": code, "message": message})

    data = probe(final)
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    seconds = float(data["format"]["duration"])
    add((video["width"], video["height"]) == (fmt["width"], fmt["height"]), "size", f"{video['width']}x{video['height']} at {video['r_frame_rate'].removesuffix('/1')} fps")
    add(fmt["min_seconds"] <= seconds <= fmt["max_seconds"], "duration", f"duration {seconds:.1f}s (target {fmt['min_seconds']}-{fmt['max_seconds']}s)",
        "FAIL" if state["format"] == "short" and seconds > 180 else "WARN")

    level = loudness(final)
    lufs, peak = float(level["input_i"]), float(level["input_tp"])
    add(-16 <= lufs <= -12, "loudness", f"loudness {lufs:.1f} LUFS (target -14)", "WARN" if lufs > -24 else "FAIL")
    add(peak <= -0.5, "true_peak", f"true peak {peak:.1f} dBTP (limit -0.5)", "WARN")

    black, silent = detect(final)
    add(not black, "black_frames", "no black frames" if not black else "black frames at " + ", ".join(f"{clock(a)}-{clock(b)}" for a, b in black[:8]))
    silent = [(max(a, 0), min(b, seconds)) for a, b in silent]
    add(not silent, "silence", "no silence over 1.5s" if not silent else "silence at " + ", ".join(f"{clock(a)}-{clock(b)}" for a, b in silent[:8]), "WARN")

    late = [l["id"] for l in info["lines"] if l["words"] and l["words"][-1]["end"] > l["seconds"] + 0.25]
    unordered = [l["id"] for l in info["lines"] if any(a["start"] > b["start"] for a, b in zip(l["words"], l["words"][1:]))]
    short = [l["id"] for l in info["lines"] if sum(words(w["text"]) for w in l["words"]) < 0.8 * words(l["text"])]
    bad = sorted({*late, *unordered, *short})
    add(not bad, "caption_sync", "captions match the voice timing on every line" if not bad else f"captions out of sync on {', '.join(bad)}")
    guessed = [l["id"] for l in info["lines"] if l["estimated"]]
    if guessed:
        add(False, "caption_timing", f"no word timings from the voice service for {', '.join(guessed)}; captions there are spaced evenly", "WARN")
    drift = abs(seconds - info["seconds"])
    add(drift < 0.2, "av_length", f"video and timeline lengths differ by {drift:.2f}s")

    if any(l["engine"] != "edge" for l in info["lines"]):
        add(False, "placeholder_voice", "test tones are standing in for the voice")
    missing = missing_letters("".join(l["text"] for l in info["lines"]) + "".join(info.get("titles", [])), cfg.get("caption_font", "Lilita One"))
    add(not missing, "caption_font", "the caption font has every letter" if not missing else f"captions would show empty boxes for: {' '.join(missing[:12])}")
    fake = [s["id"] for s in info["shots"] if s["visual"] == "placeholder"]
    if fake:
        add(False, "placeholder_visual", f"no image could be made for {', '.join(fake)}: render again, or add assets/{fake[0]}.jpg")

    plain = [s["id"] for s in info["shots"] if s["visual"] == "cartoon, drawn set"]
    if plain:
        add(False, "drawn_set", f"simple built-in background on {', '.join(plain)}: the picture service gave none", "WARN")

    write_json(folder / "qa.json", {"final_sha256": sha256(final), "checked_at": iso(), "checks": checks})
    shown = checks + preflight(state)
    icon = {"PASS": "✅", "WARN": "⚠️", "FAIL": "❌"}
    verdict = "NOT approvable: fix the ❌ rows" if any(c["level"] == "FAIL" for c in shown) else "Ready for your review"
    reused = info["reused"]
    rows = "\n".join(f"| {icon[c['level']]} | {c['code']} | {c['message'].replace('|', '/')} |" for c in shown)
    shots = "\n".join(f"| {s['id']} | {s['section'].replace('|', '/')} | {clock(s['start'])} | {s['end'] - s['start']:.1f}s | {s['visual']} |" for s in info["shots"])
    write_text(folder / "preview_report.md", f"""# Preview report: {state['channel']}/{state['video_id']}

**{verdict}.** {seconds:.1f}s, {final.stat().st_size / 1e6:.1f} MB, rendered {iso()}.
Voice lines: {reused['stems_new']} new, {reused['stems_cached']} reused. Shots: {reused['shots_new']} new, {reused['shots_cached']} reused.

| | Check | Result |
| --- | --- | --- |
{rows}

| Shot | Section | Start | Length | Visual |
| --- | --- | --- | --- | --- |
{shots}
""")
    return checks
