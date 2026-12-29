"""Real ffmpeg renders, with tones for voices and flat colours for images."""
import json
import re

import pytest

import render
from ytos import media, qa, script
from ytos.core import YtosError, channel, read_json
from ytos.state import approve, folder_of, load


def test_script_mistakes_are_reported(repo):
    cfg = channel("juu-muu")
    base = "## S01 | A\n[VISUAL: x]\n"
    for text, why in [(base + "bob: hi", "Speakers here"), (base + "just words", "Speakers here"), (base + "juu <rate=fast>: hi", "bad voice tag"),
                      ("juu: hi", "shot heading"), (base, "no spoken line"), ("## S01 | A\njuu: hi", "VISUAL"), (base + "juu: a\n" + base, "twice")]:
        with pytest.raises(YtosError, match=why):
            script.parse(text, cfg)


def test_render_then_edit_one_line(scripted):
    render.render(scripted)
    folder = folder_of(scripted)
    final = folder / "final.mp4"
    info = media.probe(final)
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert (video["width"], video["height"]) == (1080, 1920)
    assert abs(float(info["format"]["duration"]) - read_json(folder / "timeline.json")["seconds"]) < 0.1
    assert -16 < float(media.loudness(final)["input_i"]) < -12
    assert scripted["render"]["reused"] == {"stems_new": 4, "stems_cached": 0, "shots_new": 3, "shots_cached": 0}
    codes = {c["code"]: c["level"] for c in qa.load(scripted)}
    assert codes["caption_sync"] == codes["av_length"] == codes["black_frames"] == codes["loudness"] == "PASS"
    assert codes["placeholder_voice"] == codes["placeholder_visual"] == "FAIL"
    with pytest.raises(YtosError, match="test tones"):
        approve(scripted, "me")
    srt = (folder / "captions.srt").read_text()
    assert "Give me the blanket!" in srt and re.match(r"1\n00:00:00,000 --> ", srt)

    # keep the images: only the edited line and its shot may be made again
    for note in (folder / "work/visuals").glob("*.json"):
        note.write_text(json.dumps({"from": "pollinations"}))
    path = folder / "script.md"
    path.write_text(path.read_text().replace("This one, right here.", "The one you are wearing."))
    state = load("juu-muu", scripted["video_id"])
    render.render(state)
    assert state["render"]["reused"] == {"stems_new": 1, "stems_cached": 3, "shots_new": 1, "shots_cached": 2}
    assert state["status"] == "RENDERED"
    assert (folder / "preview_report.md").read_text().count("| S0") == 3


def test_dropped_in_clip_and_defects(scripted):
    folder = folder_of(scripted)
    (folder / "assets").mkdir()
    media.ffmpeg("-f", "lavfi", "-i", "color=black:s=320x240:r=25:d=1", folder / "assets/S02.mp4")
    render.render(scripted)
    levels = {c["code"]: c for c in qa.load(scripted)}
    assert levels["black_frames"]["level"] == "FAIL"
    assert "S02" not in levels["placeholder_visual"]["message"]


def test_sources_are_guarded(scripted):
    r = render.Renderer(scripted)
    shot = read_json(folder_of(scripted) / "shots.json")["shots"][0]
    with pytest.raises(YtosError, match="rights_confirmed"):
        r.visual({**shot, "source": {"type": "pinterest", "query": "x"}})
    with pytest.raises(YtosError, match="inside this repository"):
        r.visual({**shot, "source": {"type": "file", "path": "../../etc/x.mp4"}})


def test_chapters():
    shots = [{"section": s, "start": a, "end": a + 12} for s, a in (("Hook", 0), ("Red", 12), ("Red", 24), ("Blue", 36))]
    assert render.chapters(shots) == [{"start": 0, "title": "Hook"}, {"start": 12, "title": "Red"}, {"start": 36, "title": "Blue"}]
    assert render.chapters(shots[:2]) == []


def test_images_describe_the_hosts_instead_of_naming_them(repo):
    prompt = render.image_prompt("Juu and Muu share a sofa", channel("juu-muu"))
    assert "Juu" not in prompt and "Muu" not in prompt
    assert "panda bear" in prompt and "white rabbit" in prompt and "no people" in prompt
    assert "Shih Tzu" in render.image_prompt("A red ball", channel("kidzulagum"))
