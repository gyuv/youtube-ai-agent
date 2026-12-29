---
name: yt-post
description: >-
  Uploads an approved pipeline video to YouTube on schedule, with thumbnail,
  chapters and the right made-for-kids setting, writes the cross-posting
  package, and applies queued title or thumbnail swaps. Refuses anything not
  approved or changed since. Use for "post this", "schedule the video",
  "upload it", "apply the title swap".
---

# Upload and schedule

1. `python scripts/pipeline.py status CHANNEL`. The video must be `APPROVED`;
   if not, go to `/yt-run`. Never work around a refusal.
2. Show the user the title, channel, publish time and made-for-kids setting,
   and get a yes:

   ```bash
   python scripts/upload.py CHANNEL VIDEO_ID --dry-run
   ```

3. **Upload in the cloud**, where the tokens are. Push the approved state
   first, then start **YT post**:

   ```bash
   gh api -X POST repos/OWNER/REPO/actions/workflows/yt-post.yml/dispatches -f ref=BRANCH -f 'inputs[action]=upload' -f 'inputs[channel]=CHANNEL' -f 'inputs[video_id]=VIDEO_ID'
   ```

   Without `publish_at` it takes the channel's next free slot. Or here, with
   the tokens in `.env`: `python scripts/upload.py CHANNEL VIDEO_ID`
   (`--publish-at 2027-01-05T18:30:00+05:30`, or `--now`).
4. Read `repurpose.md` to the user: Shorts to cut, Community post, comment to
   pin. The API can't do those three, so they are done in Studio.

**An upload that never reported back** is refused rather than sent twice. Ask
the user to look in YouTube Studio, then run `upload.py` with
`--recover YOUTUBE_ID`, or `--recover none` if it isn't there.

**Swaps:** `python scripts/ab_swap.py list`. After the user's yes, run YT post
with `inputs[action]=apply-swaps`, or `python scripts/ab_swap.py apply ID`.

Never print, commit or ask for a token in chat: they belong in GitHub Secrets
or `.env`.
