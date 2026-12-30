# YouTube Automation OS

Script, render, review, post, monitor, learn. It runs on GitHub Actions and free services, and does not
need the Vercel studio.

```
/yt-script ──▶ /yt-run ──▶ you approve ──▶ /yt-post ──▶ /yt-monitor ──▶ memory/lessons.json ──▶ /yt-script
 SCRIPTED      RENDERED      APPROVED      SCHEDULED     PUBLISHED, MONITORED
```

| Workflow | When | Does |
| --- | --- | --- |
| `yt-render.yml` | daily, by hand | Writes one script a day per channel until 2 videos wait for you, renders them, and puts them on the `yt-previews` release to watch |
| `yt-post.yml` | by hand only | Uploads one approved video, or applies title swaps |
| `yt-monitor.yml` | daily, by hand | Stats, where people stop watching (older uploads too), lessons, swap queue, reply drafts, weekly issue, health check |
| `yt-site.yml` | after each of these | Publishes the dashboard website |
| `yt-button.yml` | dashboard buttons | Approves or orders a video, for the repository owner only |

## Dashboard

`https://OWNER.github.io/REPO/`, on any device: watch, approve, see stats, order videos. Switch it on once under
**Settings > Pages > Source: GitHub Actions**. Anyone with the link can look, as with the repository itself. The
buttons open a prefilled GitHub issue, and only issues from the repository owner are acted on.

## Setup

Rendering needs nothing. For posting and stats, add these repository secrets:

| Secret | |
| --- | --- |
| `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET` | An OAuth client of type Desktop app. Enable the YouTube Data, YouTube Analytics and YouTube Reporting APIs |
| `YT_REFRESH_TOKEN_KIDZULAGUM`, `YT_REFRESH_TOKEN_JUU_MUU` | From `python scripts/yt_auth.py CHANNEL` on your computer, signed in as that channel |
| `GEMINI_API_KEY`, `GROQ_API_KEY` | Optional, better cloud scripts |
| `CLOUDFLARE_ACCOUNT_ID` + `CLOUDFLARE_API_TOKEN`, `HF_TOKEN` | Optional, steadier images |

Then put each channel's id in `config/channels.json` as `youtube_channel_id` (`scripts/doctor.py` prints it).
Uploads are refused until the token and the id match, so a video can't land on the wrong channel.

**`YOUTUBE_REFRESH_TOKEN` is a different secret.** It belongs to `generate.yml`, which publishes an episode
publicly every day with no approval. Adding it switches that on.

New Google Cloud projects have their uploads locked private until YouTube audits them:
[youtube-api-audit.md](../cloud/docs/youtube-api-audit.md).

## Google Flow (Kidz Ulagam)

A channel with `"engine": "flow"` gets film-quality clips from Google Flow, made on the owner's PC with their Flow
account. GitHub does everything else.

1. `yt-render` writes a Tamil script, records the voice, works out each clip's exact length and lists the clips in
   `pipeline/flow_queue.json`. The video stays `SCRIPTED`.
2. The PC runs `cloud/flow/start-flow.ps1`. Its worker makes each clip, uploads it to the `flow-clips` release and,
   after the last one, starts `yt-render` again, which adds voice, captions, frame and music.
3. You watch and approve as usual.

On the PC, once and then whenever you want clips made:

```powershell
Invoke-WebRequest https://raw.githubusercontent.com/gyuv/youtube-ai-agent/claude/epic-cannon-4u9o4s/cloud/flow/start-flow.ps1 -OutFile start-flow.ps1
powershell -ExecutionPolicy Bypass -File start-flow.ps1
```

Flow charges about 3 credits a second at 720p and 1 at 360p. The worker never pays over a clip's cap, never makes a
delivered clip again, and stops at your balance or `FLOW_DAILY_CREDITS`. To have one clip made again, set
`"take": 2` on that shot in `shots.json`; that buys a new clip. flow-mcp clicks through Google's own page on your
account: it can break when Google changes the page, and its author notes that automated use may be against Google's terms.

## The cartoon

Channels with `"engine": "cartoon"` (Juu-Muu, paused) use this instead.


`scripts/ytos/cartoon.py` draws Milo, Coco, Juu and Muu frame by frame: they blink, move their mouths to the real
voice, look at each other and act out `[ACTION]` cues, and the camera reframes on every line. Image models only make
empty backgrounds (Cloudflare; without a key, a drawn landscape or room). Objects are Microsoft Fluent 3D emoji
(MIT), the caption font is Lilita One (OFL), and music and sound effects are synthesised in `sound.py`.

## Files

```
config/channels.json                 channels, voices, thresholds, publish times
pipeline/{channel}/{video_id}/
  state.json                         the only record of status; never edit it by hand
  script.md                          what is said and shown (format: scripts/ytos/script.py)
  shots.json                         made from script.md; you may set a shot's "source"
  metadata.json, thumbnail_brief.md, thumbnail_A.jpg, thumbnail_B.jpg, assets/
  preview_report.md, qa.json, timeline.json, chapters.json, captions.srt
  review_notes.json, repurpose.md, draft_replies.md
  final.mp4, work/                   not in git
memory/                              journal.md, lessons.json, ab_queue.json, monitor_report.md, retention.json
review/index.html                    run python scripts/review_server.py
```

## The approval rule

Approving records a SHA-256 of the video, script, shots, metadata, captions, chapters and thumbnails.
`upload.py` checks all of them again and refuses if one changed, vanished or was added, if the approval record
is missing, or if an earlier upload never reported back. It is a guard against accidents, not against someone
with write access to the repository.

## Limits worth knowing

- Click rate is not in YouTube's Analytics API. It comes from the Reporting API's daily reach file, which starts
  when the monitor first runs and lags a day or two, so a "24-hour" swap is queued around day 3. You can type the
  number in from Studio sooner.
- The API can't pin comments, write Community posts or run Test & compare.
- Made-for-kids videos have no comments, so no pinned comment or reply drafts.
- Everything in `pipeline/` and `memory/`, stats included, is as public as the repository.
- GitHub pauses scheduled workflows after 60 days without repository activity.
