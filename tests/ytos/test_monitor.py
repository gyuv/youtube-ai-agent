import datetime as dt
import importlib.util
import json

import pytest

import ab_swap
import lessons_engine
import monitor
import retention_audit
import script_gen
from ytos import llm
from ytos.core import YtosError, iso, now
from ytos.state import folder_of, load, transition
from ytos.youtube import parse_reach


class FakeYouTube:
    def __init__(self, views=4000, ctr=2.0, privacy="public"):
        self.views, self.ctr, self.privacy, self.titles, self.published = views, ctr, privacy, [], iso(now() - dt.timedelta(days=6))

    def video(self, vid, days=40):
        return {"id": vid, "snippet": {"title": "A | B", "publishedAt": self.published if vid == "mine0000000" else iso(now() - dt.timedelta(days=days))}, "status": {"privacyStatus": self.privacy},
                "contentDetails": {"duration": "PT30S"}, "statistics": {"viewCount": "5000", "commentCount": "3"}}

    def recent_uploads(self, limit):
        return [self.video(f"old{i}") for i in range(6)] + [self.video("mine0000000")]

    def window(self, vid, start, end):
        return {"views": self.views if vid == "mine0000000" else 1000, "averageViewDuration": 9, "averageViewPercentage": 45, "subscribersGained": 3}

    def retention(self, *a):
        return [[i / 100, 1.0 if i < 30 else 0.5] for i in range(1, 101)]

    def traffic(self, *a):
        return [{"source": "SHORTS", "views": 10}]

    def click_rate(self, *a):
        return {"impressions": 1000, "ctr_pct": self.ctr}

    def comments(self, vid):
        return [{"id": "1", "text": "How old is Muu?", "replied": False}, {"id": "2", "text": "check out my channel http://x.y", "replied": False}, {"id": "3", "text": "love it", "replied": False}]

    def set_title(self, vid, title):
        self.titles.append(title)

    def set_thumbnail(self, *a):
        pass


@pytest.fixture
def live(approved, monkeypatch):
    monkeypatch.setattr(llm, "ask_json", lambda *a, **k: (_ for _ in ()).throw(YtosError("offline")))
    approved["youtube"] = {"id": "mine0000000", "published_at": None, "publish_at": iso(now() - dt.timedelta(days=6)), "title": "Blanket war | Juu-Muu"}
    transition(approved, "SCHEDULED")
    return approved


def check(state, yt):
    from ytos.core import channel

    return monitor.check_video(yt, monitor.Baseline(yt, channel("juu-muu")), state, yt.video("mine0000000"))


def test_full_check(live):
    yt = FakeYouTube()
    news = check(live, yt)
    state = load("juu-muu", live["video_id"])
    assert state["status"] == "PUBLISHED"
    marks = state["monitoring"]["checkpoints"]
    assert set(marks) == {"24h", "72h"}  # 6 days old: 7d and 30d are not due
    assert marks["24h"]["label"] == "OUTLIER" and marks["24h"]["multiple"] == 4
    assert marks["24h"]["drop_first_10s_pct"] == 50 and marks["24h"]["drops"][0]["shot"] == "S02"
    assert any("swap-001 queued" in n for n in news)
    text = (folder_of(state) / "draft_replies.md").read_text()
    assert text.index("## Question") < text.index("## Praise") < text.index("## Spam")
    assert not yt.titles  # queued, not applied

    ab_swap.apply(ab_swap.queue()["items"][0], yt)
    assert yt.titles == ["Who stole it?"]
    assert ab_swap.queue()["items"][0]["status"] == "APPLIED"
    assert "4000" in monitor.write_report({"x": news}, [])
    check(load("juu-muu", live["video_id"]), yt)
    assert len(ab_swap.queue()["items"]) == 1


def test_swap_needs_low_rate_and_enough_impressions(live):
    assert ab_swap.enqueue(live, {"ctr_pct": 5, "impressions": 1000}) is None
    assert ab_swap.enqueue(live, {"ctr_pct": 1, "impressions": 20}) is None
    assert ab_swap.enqueue(live, {"ctr_pct": 1, "impressions": 1000})
    path = folder_of(live) / "metadata.json"
    path.write_text(path.read_text().replace("Who stole it?", "Unapproved"))
    with pytest.raises(YtosError, match="changed after approval"):
        ab_swap.apply(ab_swap.queue()["items"][0], FakeYouTube())


def test_locked_private_is_reported(live):
    assert "locked private" in check(live, FakeYouTube(privacy="private"))[0]
    assert live["status"] == "SCHEDULED"


def test_labels():
    cfg = {"outlier_multiple": 3, "underperformer_multiple": 0.5}
    assert [monitor.label(v, 100, cfg)[0] for v in (300, 299, 50, 49)] == ["OUTLIER", "NORMAL", "NORMAL", "UNDERPERFORMER"]
    assert monitor.label(9, None, cfg)[0] == "NOT_ENOUGH_HISTORY"


def test_lesson_needs_two_videos_then_becomes_a_check(scripted, repo):
    seen = dict(rule="Keep intros short.\"'\n", check={"feature": "intro_words", "op": ">", "value": 3})
    assert lessons_engine.observe("juu-muu", "video-a", "early_drop_long_intro", "50% left", **seen) is None
    assert lessons_engine.observe("juu-muu", "video-a", "early_drop_long_intro", "again at 72h", **seen) is None
    assert lessons_engine.active_rules("juu-muu") == []
    assert lessons_engine.observe("juu-muu", "video-b", "early_drop_long_intro", "45% left", **seen)
    assert (repo / "memory/journal.md").read_text().count("early_drop_long_intro") == 2
    assert "Keep intros short" in script_gen.prompt_for(monitor.channel("juu-muu"), "t", "short")

    spec = importlib.util.spec_from_file_location("generated_preflight", repo / "scripts/preflight_check.py")
    generated = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generated)
    assert any(c["code"] == "juu-muu:early_drop_long_intro" for c in generated.run(scripted))
    with pytest.raises(YtosError, match="Bad check"):
        lessons_engine.observe("juu-muu", "video-c", "evil", "x", check={"feature": "__import__('os')", "op": ">", "value": 1})


def test_detects_the_long_intro_pattern(repo):
    cfg = monitor.channel("juu-muu")
    facts = {"intro_words": 20, "title_length": 30, "duration_seconds": 30}
    found = lessons_engine.detect(cfg, cfg["formats"]["short"], facts, {"drop_first_10s_pct": 45})
    assert found[0]["check"] == {"feature": "intro_words", "op": ">", "value": 15}
    assert not lessons_engine.detect(cfg, cfg["formats"]["short"], facts, {"drop_first_10s_pct": 39})


def test_reach_rates_as_fraction_or_percent():
    row = lambda rate: {"date": "20270101", "video_id": "v", "video_thumbnail_impressions": "200", "video_thumbnail_impressions_ctr": rate}  # noqa: E731
    assert parse_reach([row("0.05")])[0]["clicks"] == pytest.approx(10)
    assert parse_reach([row("5.0"), row("0.5")])[1]["clicks"] == pytest.approx(1)


def test_cloud_script(repo, monkeypatch):
    details = {"title_variants": ["A", "B", "C"], "description": "Blankets.", "tags": ["x"], "hashtags": ["#couple"], "pinned_comment": "?",
               "thumbnail": {"A": "a", "A_text": "MINE", "B": "b", "B_text": "NO", "palette": ["#FFFFFF", "#000000", "#FF0000"]}}
    shots = {"shots": [{"section": "Hook", "visual": "Juu [sleeps]", "text": "", "scene": "bedroom", "props": [["\U0001F355", "pizza"], ["x", "bad"]], "actions": {"Juu": "laugh", "bob": "fly"}, "say": ["Juu: Mine\nnow." + " no" * 12, "Narration: The end."]}] * 4}
    monkeypatch.setattr(llm, "ask_json", lambda prompt, check, attempts: check(json.loads(json.dumps(details if "title_variants" in prompt else shots))))
    state = script_gen.generate("juu-muu")
    assert state["status"] == "SCRIPTED" and state["topic"].startswith("Juu and Muu fight")
    text = (folder_of(state) / "script.md").read_text()
    assert "[SCENE: bedroom]" in text and "[PROP: \U0001F355 pizza]" in text and "[ACTION: juu laugh]" in text
    assert "## S04 | Hook" in text and "narrator: The end." in text
    cfg = monitor.channel("juu-muu")
    assert script_gen.next_topic(cfg) != state["topic"]
    with pytest.raises(ValueError, match="only 64 spoken words"):
        script_gen.script_text(shots, "t", cfg, 70)
    with pytest.raises(ValueError, match="Speakers here"):
        script_gen.script_text({"shots": [{"visual": "x", "say": "bob: hi"}] * 4}, "t", cfg)


def test_long_keyless_script_is_written_in_parts(repo, monkeypatch):
    shot = {"section": "Colors", "visual": "Milo waves", "text": "", "say": ["milo: one two three four five six seven", "both: one two three four five six seven"]}
    prompts = []

    def ask(prompt, check, attempts):
        prompts.append(prompt)
        return check({"shots": [json.loads(json.dumps(shot)) for _ in range(3)]})

    monkeypatch.setattr(llm, "ask_json", ask)
    cfg = monitor.channel("kidzulagum")
    text = script_gen.script_text(script_gen.long_by_parts(cfg, "Colors"), "Colors", cfg, 160)
    assert text.count("## S") == 18 and "narrator: one" in text
    assert len(prompts) == 6 and "nothing yet" in prompts[0] and "milo: one" in prompts[1]


SRT = "1\n00:00:00,000 --> 00:00:04,000\nHello friends, welcome\n\n2\n00:00:04,000 --> 00:00:09,000\nbefore we start, a long story\n\n3\n00:00:20,000 --> 00:00:24,000\nthe end\n"


def test_retention_of_older_uploads_reaches_the_next_script(repo, monkeypatch):
    yt = FakeYouTube()
    yt.transcript = lambda vid: SRT
    monkeypatch.setattr(llm, "ask_json", lambda prompt, check: check({"reasons": {"1": "long_intro"}}))
    cfg, done = monitor.channel("juu-muu"), {}
    assert retention_audit.audit(yt, cfg, done, 1) == 1
    drop = done["old0"]["drops"][0]
    assert drop == {"at": drop["at"], "lost_pct": 50.0, "said": "Hello friends, welcome before we start, a long story", "reason": "long_intro"}
    rule = retention_audit.REASONS["long_intro"]
    assert "seen once" in script_gen.prompt_for(cfg, "t", "short") and not lessons_engine.active_rules("juu-muu")
    assert retention_audit.audit(yt, cfg, done, 1) == 1 and set(done) == {"old0", "old1"}
    assert lessons_engine.active_rules("juu-muu") == [rule] and not lessons_engine.hints("juu-muu")
    assert "?t=9) | 0:09 | 50% |" in retention_audit.report({"juu-muu": done})


def test_no_reason_is_invented(repo, monkeypatch):
    yt, done = FakeYouTube(), {}
    yt.transcript = lambda vid: ""
    monkeypatch.setattr(llm, "ask_json", lambda *a: pytest.fail("nothing to ask about"))
    retention_audit.audit(yt, monitor.channel("juu-muu"), done, 1)
    assert "reason" not in done["old0"]["drops"][0]
    assert "no transcript | unclear" in retention_audit.report({"juu-muu": done})
    assert not lessons_engine.hints("juu-muu")
