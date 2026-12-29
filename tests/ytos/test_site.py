import json
import re

import pytest

import build_site
import pipeline
import site_action
from ytos.core import YtosError
from ytos.state import invalidate, load


@pytest.fixture
def waiting(approved, repo, monkeypatch):
    (repo / "site").mkdir()
    (repo / "site/index.html").write_text("x")
    monkeypatch.setenv("GITHUB_REPOSITORY", "me/repo")
    invalidate(approved, "test", "RENDERED")
    monkeypatch.setattr(pipeline, "fetch", lambda state: None)
    return approved


def title(state, sha=None):
    return f"Approve: juu-muu/{state['video_id']} @ {sha or state['render']['final_sha256'][:12]}"


def test_page_button_and_action_agree(waiting, repo, monkeypatch):
    data = build_site.build(repo / "_site")
    v = data["videos"][0]
    assert json.loads((repo / "_site/data.json").read_text()) == data
    assert f"Approve: {v['channel']}/{v['video_id']} @ {v['sha']}" == title(waiting)
    text, out = site_action.act(title(waiting), "me")
    assert "not connected" in text and out["start"] == ""
    state = load("juu-muu", waiting["video_id"])
    assert state["status"] == "APPROVED" and state["approval"]["by"] == "me"


def test_newer_render_is_not_approved(waiting):
    with pytest.raises(YtosError, match="rendered again"):
        site_action.act(title(waiting, "0" * 12), "me")
    assert load("juu-muu", waiting["video_id"])["approved"] is False


@pytest.mark.parametrize("bad", ["Approve: ../x/y @ 000000000000", "Make: nope | A topic", "Make: juu-muu | a\nstart=post", "Make: juu-muu | " + "x" * 200, "hello"])
def test_other_titles_do_nothing(waiting, bad):
    with pytest.raises(YtosError):
        site_action.act(bad, "me")


def test_make(waiting):
    assert site_action.act("Make: juu-muu | Juu loses his phone", "me")[1] == {"start": "render", "channel": "juu-muu", "topic": "Juu loses his phone"}


def test_buttons_are_owner_only():
    text = (__import__("conftest").REPO / ".github/workflows/yt-button.yml").read_text()
    assert re.search(r"if: >-\s+github\.event\.issue\.user\.login == github\.repository_owner &&", text)
