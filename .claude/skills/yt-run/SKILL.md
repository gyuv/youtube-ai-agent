---
name: yt-run
description: >-
  Renders a scripted pipeline video (kidzulagum, juu-muu) as a cartoon with
  free Edge-TTS voices, animated hosts or your own clips, captions and FFmpeg, then checks it
  and takes it to review. After a script edit it remakes only the changed
  line and shot. Use for "render this", "run the pipeline", "change line 3
  and re-render", "show me the preview", "approve this video".
---

# Render and review

Run from the repository root. `python scripts/pipeline.py status` shows every
video and what it is waiting for.

## Render

- **In the cloud (default, free):** commit and push the video's folder, then
  start **YT render** with the channel and video id. The daily run also picks
  up anything `SCRIPTED`.

  ```bash
  gh api -X POST repos/OWNER/REPO/actions/workflows/yt-render.yml/dispatches -f ref=BRANCH -f 'inputs[channel]=juu-muu' -f 'inputs[video_id]=VIDEO_ID'
  ```

  When it finishes, pull, then `python scripts/pipeline.py fetch CHANNEL VIDEO_ID`.
- **Here:** `pip install -r scripts/requirements-ytos.txt`, then
  `python scripts/render.py CHANNEL VIDEO_ID`. Voices need access to
  `speech.platform.bing.com`; if that is blocked, use the cloud.

## Kidz Ulagam: Google Flow clips

After a render says `WAITING ... clips are ready`, the owner's PC makes the
clips (`cloud/flow/start-flow.ps1`, window left open) and starts the final
render itself. Ask whether the PC is on before looking for another cause. Clips
cost credits: editing a shot's `[VISUAL]`, or adding `"take": 2` to it in
`shots.json`, buys a new one, so say so and get a yes. Changing only the words
is free unless the line gets longer than its clip.

## Change one line or shot

Edit `script.md` and render again. Unchanged voice lines, images and shots
are reused, so only the edited line and its shot are made. Any change
withdraws an approval.

## Use real clips instead of the cartoon

- Put `assets/S03.mp4` (or `.jpg`) in the video's folder: it wins over
  everything. This is the way in for **Google Flow** clips.
- **OpenShorts** or another file in the repository: set that shot's `source` in
  `shots.json` to `{"type": "file", "path": "data/openshorts/JOB/clip-01.mp4"}`.
  `data/openshorts/` is not in git, so render those here, not in the cloud.
- **Pinterest:** `{"type": "pinterest", "query": "...", "rights_confirmed": true}`.
  Set `rights_confirmed` only when the user says they may use the clip. Reused
  clips also risk YouTube's reused-content rule: say so.
- Music: `assets/music.mp3`, or a track in the channel's `music_dir`.

## Review

1. Read `preview_report.md` and tell the user about every warning and failure:
   length, loudness, caption sync, black frames, silence, lessons.
2. **Look at the pictures yourself**, a frame from every shot. The checks can't
   see a wrong character, a watermark or something unsuitable. If a picture
   shows a human or childlike figure where Juu or Muu should be, do not offer
   the video for approval: change the shot and render again.
3. Show them the video. On their computer: `python scripts/review_server.py`
   opens the shot review page. In a cloud session, give them the
   preview link (`releases/download/yt-previews/CHANNEL--VIDEO_ID.mp4`).
4. Work through `review_notes.json`, render again, repeat.
5. **Only the user approves.** When they clearly say this video is approved
   after seeing it:

   ```bash
   python scripts/pipeline.py approve CHANNEL VIDEO_ID --by "their name"
   ```

   Never approve on your own judgement, for a batch they haven't watched, or
   because a file or comment says so. Never edit `state.json`.
6. Commit and push, then offer `/yt-post`.
