import json
import threading
import urllib.error
import urllib.request

import pytest

import review_server
from ytos.state import folder_of, invalidate, load


@pytest.fixture
def base(approved):
    invalidate(approved, "test", "RENDERED")
    server = review_server.ThreadingHTTPServer(("127.0.0.1", 0), review_server.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def call(url, body=None, **headers):
    request = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), headers=headers)
    try:
        with urllib.request.urlopen(request) as res:
            return res.status, res.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def test_review_flow(base, approved):
    name = f"juu-muu/{approved['video_id']}"
    assert call(base)[0] == 200
    assert call(f"{base}/media/{name}/final.mp4", Range="bytes=5-9") == (206, b"video")
    assert call(f"{base}/media/{name}/state.json")[0] == 404
    assert call(f"{base}/media/juu-muu/..%2f..%2fx/final.mp4")[0] == 404
    ok = {"X-YTOS": "1"}
    assert call(f"{base}/api/notes/{name}", {"notes": [{"at": 1.5, "shot": "S01", "text": "tighter"}]}, **ok)[0] == 200
    assert json.loads((folder_of(approved) / "review_notes.json").read_text())["notes"][0]["text"] == "tighter"
    good = {"final_sha256": approved["render"]["final_sha256"]}
    assert call(f"{base}/api/approve/{name}", good)[0] == 403  # another web page
    assert call(f"{base}/api/approve/{name}", good, Host="evil.example", **ok)[0] == 403
    assert call(f"{base}/api/approve/{name}", {"final_sha256": "old"}, **ok)[0] == 400
    assert load("juu-muu", approved["video_id"])["approved"] is False
    assert call(f"{base}/api/approve/{name}", good, **ok)[0] == 200
    assert load("juu-muu", approved["video_id"])["status"] == "APPROVED"
