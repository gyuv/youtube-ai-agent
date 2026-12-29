#!/usr/bin/env python3
"""Serve review/index.html on this computer so it can save notes and approvals.

  python scripts/review_server.py [--port 8765]

Only listens on 127.0.0.1. Approving runs the same gate as pipeline.py approve.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import re
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ytos.core import YtosError, cli, iso, read_json, root, write_json
from ytos.state import all_states, approve, folder_of, invalidate, load

FILES = re.compile(r"final\.mp4|thumbnail_[\w-]+\.(jpg|png)")
ID = r"([a-z0-9-]+)/([a-z0-9-]+)"


def details(state: dict) -> dict:
    folder = folder_of(state)
    text = lambda n: (folder / n).read_text(encoding="utf-8") if (folder / n).is_file() else ""  # noqa: E731
    return {
        "state": state, "shots": read_json(folder / "shots.json", {"shots": []})["shots"], "timeline": read_json(folder / "timeline.json", {"shots": []})["shots"],
        "metadata": read_json(folder / "metadata.json", {}), "checks": read_json(folder / "qa.json", {"checks": []})["checks"], "report": text("preview_report.md"),
        "notes": read_json(folder / "review_notes.json", {"notes": []})["notes"],
        "files": sorted(p.name for p in folder.iterdir() if FILES.fullmatch(p.name)),
    }


def clean_notes(raw) -> list[dict]:
    if not isinstance(raw, list) or len(raw) > 500:
        raise YtosError("Bad notes")
    try:
        return [{"at": round(float(n["at"]), 2), "shot": str(n.get("shot") or "")[:8], "text": str(n["text"])[:1000]} for n in raw]
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise YtosError("Bad notes") from error


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def reply(self, code: int, body: bytes, kind: str = "application/json", **headers) -> None:
        self.send_response(code)
        for name, value in {"Content-Type": kind, "Content-Length": len(body), "Cache-Control": "no-store", **headers}.items():
            self.send_header(name.replace("_", "-"), str(value))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json(self, data, code: int = 200) -> None:
        self.reply(code, json.dumps(data, ensure_ascii=False).encode())

    def local(self) -> bool:
        """Other web pages can reach localhost too: accept only our own host name."""
        if (self.headers.get("Host") or "").rsplit(":", 1)[0] in ("127.0.0.1", "localhost"):
            return True
        self.json({"error": "Open this through http://127.0.0.1"}, 403)
        return False

    def media(self, path) -> None:
        size = path.stat().st_size
        start, end, code = 0, size - 1, 200
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        if match and (match[1] or match[2]):
            start = int(match[1]) if match[1] else max(size - int(match[2]), 0)
            end = min(int(match[2]), size - 1) if match[1] and match[2] else size - 1
            if start > end:
                self.reply(416, b"", "text/plain", Content_Range=f"bytes */{size}")
                return
            end, code = min(end, start + 4 * 1024 * 1024 - 1), 206
        with path.open("rb") as fh:
            fh.seek(start)
            body = fh.read(end - start + 1)
        extra = {"Content_Range": f"bytes {start}-{end}/{size}"} if code == 206 else {}
        self.reply(code, body, mimetypes.guess_type(path.name)[0] or "application/octet-stream", Accept_Ranges="bytes", **extra)

    def do_GET(self) -> None:
        if not self.local():
            return
        path = urllib.parse.urlparse(self.path).path
        try:
            if path in ("/", "/review/", "/review/index.html"):
                self.reply(200, (root() / "review" / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif path == "/api/videos":
                self.json([{k: s[k] for k in ("channel", "video_id", "topic", "status")} for s in all_states()])
            elif match := re.fullmatch(f"/api/video/{ID}", path):
                self.json(details(load(match[1], match[2])))
            elif (match := re.fullmatch(f"/media/{ID}/([^/]+)", path)) and FILES.fullmatch(match[3]):
                file = folder_of(load(match[1], match[2])) / match[3]
                self.media(file) if file.is_file() else self.json({"error": "Not here. Run: python scripts/pipeline.py fetch"}, 404)
            else:
                self.json({"error": "Not found"}, 404)
        except YtosError as error:
            self.json({"error": str(error)}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the browser stopped a video request while scrubbing

    def do_POST(self) -> None:
        if not self.local():
            return
        match = re.fullmatch(f"/api/(notes|approve|unapprove)/{ID}", urllib.parse.urlparse(self.path).path)
        if self.headers.get("X-YTOS") != "1":  # a cross-site form or image can't send this header
            self.json({"error": "Refused"}, 403)
            return
        try:
            body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 1_000_000)) or b"{}")
            if not match:
                self.json({"error": "Not found"}, 404)
                return
            state = load(match[2], match[3])
            if match[1] == "notes":
                write_json(folder_of(state) / "review_notes.json", {"updated_at": iso(), "notes": clean_notes(body.get("notes"))})
            elif match[1] == "approve":
                if body.get("final_sha256") != (state.get("render") or {}).get("final_sha256"):
                    raise YtosError("The video was rendered again since you opened this page. Reload and watch it first.")
                approve(state, "review page")
            else:
                invalidate(state, "approval withdrawn", "RENDERED" if state["status"] == "APPROVED" else state["status"])
            self.json(details(state))
        except (YtosError, json.JSONDecodeError, AttributeError) as error:
            self.json({"error": str(error)}, 400)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8765)
    server = ThreadingHTTPServer(("127.0.0.1", parser.parse_args().port), Handler)
    print(f"Review page: http://127.0.0.1:{server.server_address[1]}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    cli(main)
