"""Google Flow: the cloud's shot list, and the real PC worker run against a fake Flow and a fake gh."""
import json
import os
import shutil
import stat
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from conftest import META, REPO

import pipeline
import render
import script_gen
from ytos import flow, llm, media, qa
from ytos.core import channel, read_json
from ytos.state import folder_of, load

TAMIL = """# குரங்கு
## S01 | Hook
[VISUAL: Kittu hangs upside down from a mango branch, eyes wide with surprise, slow push in]
narrator: அடடா! கிட்டு மரத்துல தலைகீழா தொங்குறானே!

## S02 | Story
[VISUAL: A small brown monkey in a red scarf laughs on a river bank at sunset, low tracking shot]
kittu: குரங்கு அண்ணா, என்னைக் காப்பாத்துங்க!
"""


@pytest.fixture
def story(repo):
    for name in ("assets/fonts/Coiny-Regular.ttf", "assets/brand/kidzulagum.webp"):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / name, repo / name)
    state = pipeline.new("kidzulagum", "The monkey")
    folder = folder_of(state)
    (folder / "script.md").write_text(TAMIL, encoding="utf-8")
    (folder / "metadata.json").write_text(json.dumps(META))
    pipeline.submit(state)
    return state


def test_waits_for_clips_then_renders(story, repo, monkeypatch):
    monkeypatch.setattr(flow, "fetch", lambda key, path: path.is_file())
    with pytest.raises(flow.WaitingForClips, match="0 of 2"):
        render.render(story)
    state = load("kidzulagum", story["video_id"])
    assert state["status"] == "SCRIPTED" and state["flow"] == {"needed": 2, "ready": 0}
    jobs = read_json(repo / "pipeline/flow_queue.json")["jobs"]
    assert [j["shot"] for j in jobs] == ["S01", "S02"] and all(4 <= j["seconds"] <= 15 and j["aspect"] == "9:16" for j in jobs)
    assert jobs[0]["prompt"].startswith("Kittu hangs") and "turquoise waistcoat" in jobs[0]["prompt"]
    assert [len(j["characters"]) for j in jobs] == [1, 0]

    work = folder_of(state) / "work/visuals"
    for j in jobs:  # one clip a little short, as Flow's can be
        media.ffmpeg("-f", "lavfi", "-i", "testsrc2=s=720x1280:r=24:d=3.2", work / f"flow-{j['key']}.mp4")
    render.render(state)
    levels = {c["code"]: c["level"] for c in qa.load(state)}
    assert state["status"] == "RENDERED" and levels["caption_font"] == levels["size"] == levels["black_frames"] == "PASS"
    assert "placeholder_visual" not in levels
    assert read_json(repo / "pipeline/flow_queue.json")["jobs"] == []


def test_a_clip_is_not_bought_again_for_a_few_frames(story):
    shots = read_json(folder_of(story) / "shots.json")["shots"]
    keys = lambda s1, **more: [j["key"] for j in flow.jobs(story, [{**shots[0], **more}, shots[1]], {"S01": s1, "S02": 5.0})]  # noqa: E731
    first = keys(5.0)
    assert keys(5.9) == first  # still covered by slowing the clip a touch
    assert keys(9.0)[0] != first[0] and keys(9.0)[1] == first[1]
    assert keys(9.0, take=2)[0] != keys(9.0)[0]  # asking for another take is how you buy a new one


def test_missing_letters_are_caught():
    assert media.missing_letters("கிட்டு வந்தான்", "Coiny") == []
    assert media.missing_letters("கிட்டு", "Lilita One")


def test_film_scripts_are_checked(repo, monkeypatch):
    cfg = channel("kidzulagum")
    look = "Kittu waves from a tall mango tree in warm evening light while a slow camera pushes in towards his happy surprised face and leaves drift"
    shot = {"section": "Hook", "visual": look, "say": ["கிட்டு: அடடா இந்த மாம்பழம் எவ்வளவு பெருசு பாருங்க குட்டீஸ்!"]}
    text = script_gen.film_text({"shots": [shot] * 6}, "t", cfg, "short")
    assert "kittu: அடடா" in text and look in text
    for change, why in (({"say": ["narrator: look at this very big mango everyone it is so nice"]}, "Tamil script"), ({"visual": "Kittu waves"}, "too thin"), ({"visual": look.replace("Kittu", "A monkey")}, "must show Kittu")):
        with pytest.raises(ValueError, match=why):
            script_gen.film_text({"shots": [{**shot, **change}] * 6}, "t", cfg, "short")
    with pytest.raises(ValueError, match="too many"):
        script_gen.film_text({"shots": [shot] * 9}, "t", cfg, "short")
    monkeypatch.setattr(llm, "keyless", lambda: True)
    with pytest.raises(Exception, match="GEMINI_API_KEY"):
        script_gen.generate("kidzulagum")


# ── the worker on the PC ──

GH = """#!/usr/bin/env python3
import json, os, sys
d = os.environ["FAKE"]; a = sys.argv[1:]
open(d + "/gh.log", "a").write(json.dumps(a) + "\\n")
have = json.load(open(d + "/assets.json"))
if a[0] == "api": print(open(d + "/queue.json").read())
elif a[:2] == ["release", "view"]: print(json.dumps({"assets": [{"name": n} for n in have]}))
elif a[:2] == ["release", "upload"]:
    have.append(os.path.basename(a[3])); json.dump(have, open(d + "/assets.json", "w"))
"""


class Pc:
    """One round of the worker per call to `round`."""

    def __init__(self, tmp, jobs, credits="500"):
        self.dir, self.calls, self.credits = tmp, [], credits
        self.result = {"status": "done", "credits": 15}
        self.recoverable = False
        self.clip = tmp / "made.mp4"
        self.clip.write_bytes(b"clip")
        (tmp / "queue.json").write_text(json.dumps({"release": "flow-clips", "jobs": jobs}))
        (tmp / "assets.json").write_text("[]")
        (tmp / "bin").mkdir()
        gh = tmp / "bin/gh"
        gh.write_text(GH)
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)
        pc = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                method = self.path.rsplit("/", 1)[-1]
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or "{}")
                pc.calls.append((method, body))
                out = {"status": {"flow": {"signedIn": True, "inProject": True, "credits_remaining": pc.credits}}, "characters": [{"name": "கிட்டு"}], "generate": {"jobs": [{"id": "j1"}]},
                       "wait": {"finished": True, "jobs": [{**pc.result, "files": [str(pc.clip)] if pc.result["status"] == "done" else []}]}, "download": {"files": [str(pc.clip)] if pc.recoverable else []}}[method]
                data = json.dumps(out).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def round(self, **env):
        done = subprocess.run(["node", str(REPO / "cloud/flow/flow-github.mjs"), "--once"], capture_output=True, text=True, timeout=30,
                              env={**os.environ, "PATH": f"{self.dir}/bin:{os.environ['PATH']}", "FAKE": str(self.dir), "FLOW_MCP_PORT": str(self.server.server_port), "FLOW_MCP_HOME": str(self.dir / "home"),
                                   "FLOW_RETRY_SECONDS": "0", "NO_PROXY": "127.0.0.1", **env})
        assert done.returncode == 0, done.stderr
        return done.stdout

    def made(self):
        return [b["scenes"][0] for m, b in self.calls if m == "generate"]

    def gh(self, *start):
        return [c for c in map(json.loads, (self.dir / "gh.log").read_text().splitlines()) if c[:len(start)] == list(start)]


def job(n, seconds=5, characters=()):
    return {"channel": "kidzulagum", "video_id": "v1", "shot": f"S0{n}", "key": f"key{n}", "seconds": seconds, "aspect": "9:16", "prompt": f"Shot {n} of the story", "characters": list(characters)}


@pytest.fixture
def pc(tmp_path):
    if not shutil.which("node"):
        pytest.skip("node is not installed")
    made = []

    def start(*args, **kw):
        made.append(Pc(tmp_path, *args, **kw))
        return made[-1]

    yield start
    for p in made:
        p.server.shutdown()


def test_worker_delivers_every_clip_once_and_starts_the_render(pc):
    p = pc([job(1, 5, [{"name": "Kittu", "also": ["கிட்டு"], "look": "a squirrel"}]), job(2, 7)])
    p.round()
    assert not p.gh("workflow")
    p.round()
    assert [(s["duration"], s["resolution"], s["max_credits"], s["retries"]) for s in p.made()] == [(5, "720p", 20, 0), (7, "720p", 26, 0)]
    assert p.made()[0]["reference_images"] == ["asset:கிட்டு"]  # the character already in the account
    assert json.loads((p.dir / "assets.json").read_text()) == ["key1.mp4", "key2.mp4"]
    p.round()
    p.round()
    assert len(p.made()) == 2 and len(p.gh("workflow", "run", "yt-render.yml")) == 1


def test_lost_clip_is_recovered_not_bought_again(pc):
    p = pc([job(1)])
    p.result, p.recoverable = {"status": "failed", "credits": 15, "error": "locator.waitFor: Timeout 60000ms exceeded"}, True
    p.round()
    assert len(p.made()) == 1 and "key1.mp4" in (p.dir / "assets.json").read_text()


def test_clip_paid_for_before_a_crash_is_found_first(pc):
    p = pc([job(1)])
    p.result = {"status": "failed", "credits": 15, "error": "Timeout 60000ms exceeded"}
    p.round()
    p.recoverable = True
    p.round()
    assert len(p.made()) == 1 and "key1.mp4" in (p.dir / "assets.json").read_text()


def test_worker_stops_at_the_balance_and_after_two_failures(pc):
    p = pc([job(1)], credits="14")
    assert "only 14 credits left" in p.round() and not p.made()
    p.credits = "500"
    assert "only 10 credits left" in p.round(FLOW_DAILY_CREDITS="10") and not p.made()
    p.result = {"status": "failed", "error": "Nothing was generated: over the cap"}
    for _ in range(4):
        p.round()
    assert len(p.made()) == 2
