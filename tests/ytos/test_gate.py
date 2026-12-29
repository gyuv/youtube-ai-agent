"""The safety rule: nothing unapproved, or changed since approval, can reach YouTube."""
import json
import sys

import pytest

import pipeline
import upload
from ytos.core import YtosError, parse_iso, read_json
from ytos.state import approval_problems, approve, folder_of, invalidate, load, save, transition


class FakeYouTube:
    sent = []

    def __init__(self, cfg):
        pass

    def require_right_channel(self):
        return {}

    def upload(self, path, body):
        FakeYouTube.sent.append(body)
        return {"id": "abcdefghijk"}

    def set_thumbnail(self, *args):
        raise YtosError("channel not verified")


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    FakeYouTube.sent = []
    monkeypatch.setattr(upload, "YouTube", FakeYouTube)


def run(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["upload.py", *args])
    return upload.main()


def test_states_cannot_be_skipped(scripted):
    for to in ("APPROVED", "SCHEDULED", "PUBLISHED", "IDEATED"):
        with pytest.raises(YtosError, match="Illegal"):
            transition(scripted, to)
    with pytest.raises(YtosError, match="nothing has been rendered"):
        transition(scripted, "RENDERED")


def test_unapproved_is_refused(scripted, monkeypatch):
    with pytest.raises(YtosError, match="not APPROVED"):
        run(monkeypatch, "juu-muu", scripted["video_id"])


def test_hand_edited_flag_is_refused(scripted, monkeypatch):
    scripted.update(status="APPROVED", approved=True)
    save(scripted)
    with pytest.raises(YtosError, match="edited by hand"):
        run(monkeypatch, "juu-muu", scripted["video_id"])
    assert not FakeYouTube.sent


@pytest.mark.parametrize("name", ["final.mp4", "metadata.json", "script.md", "shots.json"])
def test_any_change_after_approval_is_refused(approved, monkeypatch, name):
    path = folder_of(approved) / name
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(YtosError, match=f"{name} changed after approval"):
        run(monkeypatch, "juu-muu", approved["video_id"])
    assert not FakeYouTube.sent


def test_added_or_missing_file_is_refused(approved):
    thumb = folder_of(approved) / "thumbnail_A.jpg"
    thumb.write_bytes(b"x")
    assert approval_problems(approved) == ["thumbnail_A.jpg was added after approval"]
    thumb.unlink()
    (folder_of(approved) / "final.mp4").unlink()
    assert approval_problems(approved) == ["final.mp4 is missing"]


def test_edited_script_needs_a_new_render(approved):
    invalidate(approved, "test", "RENDERED")
    path = folder_of(approved) / "script.md"
    path.write_text(path.read_text() + "\n> note\n")
    with pytest.raises(YtosError, match="Render again"):
        approve(approved, "me")


def test_failed_qa_blocks_approval(approved):
    invalidate(approved, "test", "RENDERED")
    path = folder_of(approved) / "qa.json"
    path.write_text(json.dumps({**read_json(path), "checks": [{"level": "FAIL", "code": "x", "message": "black frames"}]}))
    with pytest.raises(YtosError, match="black frames"):
        approve(approved, "me")


def test_upload_schedules_once(approved, monkeypatch):
    args = ("juu-muu", approved["video_id"])
    assert run(monkeypatch, *args) == 0
    body = FakeYouTube.sent[0]
    assert body["status"]["privacyStatus"] == "private" and body["status"]["publishAt"]
    assert body["status"]["selfDeclaredMadeForKids"] is False
    assert "#Shorts" in body["snippet"]["description"]
    state = load(*args)
    assert (state["status"], state["youtube"]["id"]) == ("SCHEDULED", "abcdefghijk")
    assert (folder_of(state) / "repurpose.md").is_file()
    with pytest.raises(YtosError, match="already on YouTube"):
        run(monkeypatch, *args)
    with pytest.raises(YtosError, match="already uploaded"):
        invalidate(state, "x")
    assert len(FakeYouTube.sent) == 1


def test_crashed_upload_is_never_repeated(approved, monkeypatch):
    args = ("juu-muu", approved["video_id"])
    monkeypatch.setattr(FakeYouTube, "upload", lambda *a: (_ for _ in ()).throw(ConnectionError()))
    with pytest.raises(ConnectionError):
        run(monkeypatch, *args)
    monkeypatch.setenv("GITHUB_RUN_ID", "2")
    with pytest.raises(YtosError, match="never reported back"):
        run(monkeypatch, *args)
    assert run(monkeypatch, *args, "--recover", "abcdefghijk") == 0
    assert load(*args)["status"] == "SCHEDULED"


def test_reserve_then_upload_keeps_the_slot(approved, monkeypatch):
    args = ("juu-muu", approved["video_id"])
    monkeypatch.setenv("GITHUB_RUN_ID", "7")
    run(monkeypatch, *args, "--publish-at", "2099-01-05T18:30:00+05:30", "--reserve")
    assert not FakeYouTube.sent
    run(monkeypatch, *args)
    assert FakeYouTube.sent[0]["status"]["publishAt"] == "2099-01-05T13:00:00Z"


def test_kids_flag_and_slots(repo):
    from ytos.core import channel

    assert upload.made_for_kids(channel("kidzulagum"), {}) is True
    first = upload.next_slot(channel("juu-muu"))
    state = pipeline.new("juu-muu", "Other")
    state["youtube"] = {"id": "x", "publish_at": first.isoformat()}
    save(state)
    assert (upload.next_slot(channel("juu-muu")) - first).days == 1
    with pytest.raises(YtosError):
        parse_iso("2027-01-05T18:30:00")


@pytest.mark.parametrize("bad", ["../x", "a/b", "..", "A b"])
def test_video_ids_cannot_leave_the_pipeline(repo, bad):
    with pytest.raises(YtosError):
        load("juu-muu", bad)
