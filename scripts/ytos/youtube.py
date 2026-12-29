"""One channel's YouTube APIs: Data v3, Analytics v2 and Reporting v1 (thumbnail click rate)."""
from __future__ import annotations

import csv
import io
from pathlib import Path

from .core import YtosError, env

SCOPES = [
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.force-ssl",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]
REACH = "channel_reach_basic_a1"


class YouTube:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        names = ["YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", cfg["refresh_token_env"]]
        missing = [n for n in names if not env(n)]
        if missing:
            raise YtosError(f"{cfg['key']}: missing {', '.join(missing)} (GitHub secret or .env). Make the token with scripts/yt_auth.py {cfg['key']}")
        try:
            from google.oauth2.credentials import Credentials
        except ImportError as error:
            raise YtosError("Google libraries are not installed: pip install -r scripts/requirements-ytos.txt") from error
        self.credentials = Credentials(token=None, refresh_token=env(names[2]), client_id=env(names[0]), client_secret=env(names[1]),
                                       token_uri="https://oauth2.googleapis.com/token")
        self._services: dict = {}
        self._reach: list[dict] | None = None

    def _api(self, name: str, version: str):
        if name not in self._services:
            from googleapiclient.discovery import build

            self._services[name] = build(name, version, credentials=self.credentials, cache_discovery=False)
        return self._services[name]

    def call(self, request):
        from google.auth.exceptions import RefreshError
        from googleapiclient.errors import HttpError

        try:
            return request.execute(num_retries=4)
        except RefreshError as error:
            raise YtosError(f"{self.cfg['key']}: Google rejected the refresh token ({str(error)[:120]}). Make a new one with scripts/yt_auth.py. "
                            "Tokens of an OAuth app still in Testing expire after 7 days: publish the app.") from error
        except HttpError as error:
            raise YtosError(f"YouTube API: HTTP {error.resp.status} {error.reason}") from error

    @property
    def data(self):
        return self._api("youtube", "v3")

    def my_channel(self) -> dict:
        items = self.call(self.data.channels().list(part="id,snippet,contentDetails", mine=True)).get("items", [])
        if not items:
            raise YtosError(f"{self.cfg['key']}: this Google account has no YouTube channel")
        return items[0]

    def require_right_channel(self) -> dict:
        mine, want = self.my_channel(), self.cfg.get("youtube_channel_id")
        if mine["id"] != want:
            raise YtosError(f"{self.cfg['key']}: the token belongs to \"{mine['snippet']['title']}\" ({mine['id']}) but config/channels.json says "
                            f"youtube_channel_id is {want}. If that is the right channel, put its id there.")
        return mine

    def videos(self, ids: list[str]) -> dict[str, dict]:
        out = {}
        for i in range(0, len(ids), 50):
            res = self.call(self.data.videos().list(part="snippet,status,statistics,contentDetails", id=",".join(ids[i:i + 50])))
            out.update({v["id"]: v for v in res.get("items", [])})
        return out

    def recent_uploads(self, limit: int) -> list[dict]:
        playlist = self.my_channel()["contentDetails"]["relatedPlaylists"]["uploads"]
        res = self.call(self.data.playlistItems().list(part="contentDetails", playlistId=playlist, maxResults=min(limit, 50)))
        return list(self.videos([i["contentDetails"]["videoId"] for i in res.get("items", [])]).values())

    def upload(self, path: Path, body: dict) -> dict:
        from google.auth.exceptions import RefreshError
        from googleapiclient.errors import HttpError
        from googleapiclient.http import MediaFileUpload

        media = MediaFileUpload(str(path), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
        request = self.data.videos().insert(part="snippet,status", body=body, media_body=media)
        response = None
        try:
            while response is None:
                status, response = request.next_chunk(num_retries=6)
                if status:
                    print(f"  uploaded {int(status.progress() * 100)}%")
        except HttpError as error:
            if error.resp.status < 500:  # refused outright: nothing was created
                raise YtosError(f"Upload refused: HTTP {error.resp.status} {error.reason}") from error
            raise
        except RefreshError as error:
            raise YtosError(f"Google rejected the refresh token: {str(error)[:120]}") from error
        return response

    def set_thumbnail(self, video_id: str, path: Path) -> None:
        from googleapiclient.http import MediaFileUpload

        kind = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
        self.call(self.data.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(str(path), mimetype=kind)))

    def set_title(self, video_id: str, title: str) -> None:
        """videos.update replaces the whole snippet, so send back everything that was there."""
        video = self.videos([video_id]).get(video_id)
        if not video:
            raise YtosError(f"Video {video_id} was not found")
        keep = ("description", "tags", "categoryId", "defaultLanguage", "defaultAudioLanguage")
        snippet = {k: video["snippet"][k] for k in keep if k in video["snippet"]}
        self.call(self.data.videos().update(part="snippet", body={"id": video_id, "snippet": {**snippet, "title": title}}))

    def comments(self, video_id: str) -> list[dict]:
        try:
            res = self.call(self.data.commentThreads().list(part="snippet", videoId=video_id, maxResults=100, order="time", textFormat="plainText"))
        except YtosError as error:
            if "disabled" in str(error).lower():  # always so on made-for-kids videos
                return []
            raise
        return [{"id": t["id"], "text": t["snippet"]["topLevelComment"]["snippet"]["textDisplay"], "replied": t["snippet"]["totalReplyCount"] > 0} for t in res.get("items", [])]

    def transcript(self, video_id: str) -> str:
        """The video's own captions as .srt, or "" when there are none this account may download."""
        try:
            tracks = self.call(self.data.captions().list(part="snippet", videoId=video_id)).get("items", [])
            tracks.sort(key=lambda t: (t["snippet"].get("trackKind", "").lower() == "asr", not t["snippet"].get("language", "").startswith(self.cfg["language"])))
            if not tracks:
                return ""
            body = self.call(self.data.captions().download(id=tracks[0]["id"], tfmt="srt"))
        except YtosError as error:
            if "quota" in str(error).lower():
                raise
            print(f"::warning::No transcript for {video_id}: {error}")
            return ""
        return body.decode("utf-8", "replace") if isinstance(body, bytes) else str(body)

    # ── Analytics ──

    def report(self, video_id: str, start: str, end: str, metrics: str, dimensions: str | None = None, **extra) -> list[dict]:
        options = {"ids": "channel==MINE", "startDate": start, "endDate": end, "metrics": metrics, "filters": f"video=={video_id}", **extra}
        if dimensions:
            options["dimensions"] = dimensions
        res = self.call(self._api("youtubeAnalytics", "v2").reports().query(**options))
        names = [h["name"] for h in res.get("columnHeaders", [])]
        return [dict(zip(names, row)) for row in res.get("rows") or []]

    def window(self, video_id: str, start: str, end: str) -> dict:
        rows = self.report(video_id, start, end, "views,averageViewDuration,averageViewPercentage,subscribersGained")
        return rows[0] if rows else {}

    def retention(self, video_id: str, start: str, end: str) -> list[list[float]]:
        """[[fraction of the video, fraction of viewers still watching], ...]"""
        rows = self.report(video_id, start, end, "audienceWatchRatio", "elapsedVideoTimeRatio")
        return sorted([float(r["elapsedVideoTimeRatio"]), float(r["audienceWatchRatio"])] for r in rows)

    def traffic(self, video_id: str, start: str, end: str) -> list[dict]:
        rows = self.report(video_id, start, end, "views", "insightTrafficSourceType", sort="-views")
        return [{"source": r["insightTrafficSourceType"], "views": int(r["views"])} for r in rows[:5]]

    # ── Thumbnail impressions and click rate: only in the Reporting API's daily reach files ──

    def reach_job(self) -> str:
        """The daily reach report has to be switched on once; YouTube then makes a file a day."""
        api = self._api("youtubereporting", "v1")
        for job in self.call(api.jobs().list()).get("jobs", []):
            if job["reportTypeId"] == REACH:
                return job["id"]
        print("Switching on YouTube's daily reach report (first file in a day or two)")
        return self.call(api.jobs().create(body={"reportTypeId": REACH, "name": "yt-monitor click rate"}))["id"]

    def reach(self) -> list[dict]:
        if self._reach is None:
            from google.auth.transport.requests import AuthorizedSession

            api, job, reports, page = self._api("youtubereporting", "v1"), self.reach_job(), [], None
            while True:
                res = self.call(api.jobs().reports().list(jobId=job, pageToken=page))
                reports += res.get("reports", [])
                page = res.get("nextPageToken")
                if not page:
                    break
            newest: dict[str, dict] = {}  # YouTube re-issues a day's file when numbers change
            for r in sorted(reports, key=lambda r: r["createTime"]):
                newest[r["startTime"]] = r
            session, rows = AuthorizedSession(self.credentials), []
            for r in sorted(newest.values(), key=lambda r: r["startTime"])[-40:]:
                res = session.get(r["downloadUrl"], timeout=120)
                if res.ok:
                    rows += list(csv.DictReader(io.StringIO(res.text)))
            self._reach = parse_reach(rows)
        return self._reach

    def click_rate(self, video_id: str, start: str, end: str) -> dict:
        """{"impressions", "ctr_pct"} for a window, or {} while the files don't cover it."""
        rows = self.reach()
        if not rows or max(r["date"] for r in rows) < end or min(r["date"] for r in rows) > start:
            return {}
        mine = [r for r in rows if r["video_id"] == video_id and start <= r["date"] <= end]
        impressions = sum(r["impressions"] for r in mine)
        return {"impressions": impressions, "ctr_pct": round(sum(r["clicks"] for r in mine) * 100 / impressions, 2) if impressions else None}


def parse_reach(rows: list[dict]) -> list[dict]:
    """Rows with clicks worked out. The rate is a fraction or a percentage depending on the file:
    any value over 1 means percentages."""
    rates = [float(r.get("video_thumbnail_impressions_ctr") or 0) for r in rows]
    scale = 100 if any(v > 1 for v in rates) else 1
    out = []
    for row, rate in zip(rows, rates):
        day, shown = row["date"].replace("-", ""), int(float(row.get("video_thumbnail_impressions") or 0))
        out.append({"date": f"{day[:4]}-{day[4:6]}-{day[6:8]}", "video_id": row["video_id"], "impressions": shown, "clicks": shown * rate / scale})
    return out
