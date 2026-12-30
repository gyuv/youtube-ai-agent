import json
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

SCRIPT = """# Test
## S01 | Hook
[VISUAL: Juu holds a tiny blanket]
[SCENE: messy bedroom]
[ACTION: muu shake]
[TEXT: 3 AM]
muu: Give me the blanket!
juu <rate=+10% pitch=+5Hz>: What blanket?

## S02 | Fight
[VISUAL: Muu pulls the blanket]
muu: This one, right here.

## S03 | Payoff
[VISUAL: Both share the blanket]
[PAUSE: 0.5]
juu: Fine. We can share it. Tag your blanket thief right now, my dear friends.
"""
META = {"title_variants": ["Blanket war | Juu-Muu", "Who stole it?", "3 AM problems"], "selected_title": 0, "description": "A blanket war.",
        "tags": ["couple comedy", "panda"], "hashtags": ["couple"], "pinned_comment": "Who steals it at home?"}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for name in ("config/channels.json", "scripts/preflight_check.py", "kidzulagum/topics.txt", "review/index.html", "assets/fonts/LilitaOne-Regular.ttf"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / name, tmp_path / name)
    monkeypatch.setenv("YTOS_ROOT", str(tmp_path))
    monkeypatch.setenv("YTOS_TTS", "tone")
    monkeypatch.setenv("YTOS_IMAGES", "placeholder")
    monkeypatch.delenv("GITHUB_RUN_ID", raising=False)
    return tmp_path


@pytest.fixture
def scripted(repo):
    import pipeline
    from ytos.state import folder_of

    state = pipeline.new("juu-muu", "Blanket war")
    folder = folder_of(state)
    (folder / "script.md").write_text(SCRIPT)
    (folder / "metadata.json").write_text(json.dumps(META))
    pipeline.submit(state)
    return state


@pytest.fixture
def approved(scripted):
    """An approved video with a stand-in file, for tests that don't need a real render."""
    from ytos import script
    from ytos.core import sha256
    from ytos.state import approve, folder_of, save, transition

    folder = folder_of(scripted)
    (folder / "final.mp4").write_bytes(b"video" * 100)
    digest = sha256(folder / "final.mp4")
    (folder / "timeline.json").write_text(json.dumps({"seconds": 20, "shots": [
        {"id": "S01", "section": "Hook", "start": 0, "end": 5}, {"id": "S02", "section": "Fight", "start": 5, "end": 8}, {"id": "S03", "section": "Payoff", "start": 8, "end": 20}]}))
    (folder / "qa.json").write_text(json.dumps({"final_sha256": digest, "checks": []}))
    scripted["render"] = {"final_sha256": digest, "script_key": script.content_key(scripted), "run_id": None}
    save(scripted)
    transition(scripted, "RENDERED")
    approve(scripted, "test")
    return scripted
