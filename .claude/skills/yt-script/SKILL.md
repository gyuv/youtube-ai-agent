---
name: yt-script
description: >-
  Writes a whole YouTube video script in the user's own voice: the opening,
  the promise, the sections with timestamps, and the payoff. Reads the
  user's retention notes first, so it never repeats a spot where viewers
  left. Use for "write my next video", "script for a video about...",
  "turn this idea into a video", and for a pipeline script for kidzulagum
  or juu-muu. It never uploads anything.
---

# Write the script

**Which way?** If the video is for a channel in this repository's
`config/channels.json` (`kidzulagum`, `juu-muu`), use **Pipeline script**
below. For any other video, follow the steps right here.

1. **Your setup.** Read `~/.claude/youtube/voice.md` and
   `~/.claude/youtube/channel.md`. If either is missing, make it now:
   - `voice.md`: ask for two or three of the user's own scripts or video
     transcripts, fill in `voice-template.md` (in this folder) from them,
     show it, and save it.
   - `channel.md`: fill in `channel-template.md` with the user (niche, who
     watches, how long the videos run, upload days) and save it.
2. **Retention notes.** Read `~/.claude/youtube/retention-notes.md` if it
   exists (`/yt-retention` writes it). Every note is a place viewers left
   before. Don't repeat any of them in this script, and say which ones you
   avoided.
3. **Opening.** Get three openings from `/yt-hook` and let the user pick.
4. **Script.** The opening, then what the video will give them, then the
   sections in order, each with a timestamp estimate (about 150 spoken
   words a minute), then the payoff, then one ask. Plain spoken words in the
   user's voice. Mark B-roll and on-screen text in [brackets].
5. **Clean it** with `/yt-human`, then save it as `script.md` and offer
   `/yt-title`, `/yt-thumb` and `/yt-seo` for the same video.

Never make up numbers, results or stories. Leave `[your number]` where the
user has to fill something in.

---

# Pipeline script

Run everything from the repository root.

1. **Learn first.** Read the channel in `config/channels.json` (hosts, tone,
   voices, format) and its active lessons, and follow every one:

   ```bash
   python scripts/lessons_engine.py rules CHANNEL
   ```

   Also read `~/.claude/youtube/retention-notes.md` if it exists.
2. **Create the video.** This prints the video id; the folder is
   `pipeline/CHANNEL/VIDEO_ID/`.

   ```bash
   python scripts/pipeline.py new CHANNEL "Topic" --format short
   ```

3. **`script.md`**, in exactly this format (one spoken line per line, the
   speaker a voice from the config; tags are optional):

   ```
   # Working title
   ## S01 | Hook
   [VISUAL: Muu yanks the blanket, Juu rolls off the bed]
   [TEXT: 3 AM]
   muu <rate=+10% pitch=+5Hz>: Give me the blanket!
   juu: What blanket?

   ## S02 | Build
   [VISUAL: ...]
   [PAUSE: 0.5]
   juu: ...
   ```

   - **Hook:** the first section is 15 spoken words at most and starts in the
     moment. No greeting, no "in this video". Write three hooks as in
     `/yt-hook`, use the strongest, and tell the user the other two.
   - **Pattern interrupts:** something new on screen (angle, place, action or
     text) every 3-5 seconds in a Short, every 30-60 seconds in a long video.
     A new shot is the simplest one.
   - **Promise, build, payoff, one ask.** The payoff comes last.
   - Section names become chapters on long videos: name them as a viewer
     would search.
   - `[VISUAL]` describes one concrete frame, with no lettering in it.
   - Shorts: 60-100 spoken words. Long: about 150 words a minute, fewer for
     toddlers.
4. **`metadata.json`:**

   ```json
   {
     "title_variants": ["best", "second", "third"],
     "selected_title": 0,
     "description": "The main search phrase in the first sentence...",
     "tags": ["..."],
     "hashtags": ["one", "two", "three"],
     "pinned_comment": "One question for viewers"
   }
   ```

   Titles come from different formulas in `/yt-title` and are all true to the
   video: the second one goes live if the first gets few clicks. Leave
   chapters out, they are added from the render. Add `"made_for_kids": true`
   or `false` only when this one video differs from its channel.
5. **`thumbnail_brief.md`:** concepts **A** and **B** that differ in idea, not
   only color; a palette of 3-5 hex colors; text-overlay rules (4 words at
   most, never the title's words, readable at 120 px wide, clear of the
   bottom-right corner). Save finished images as `thumbnail_A.jpg` and
   `thumbnail_B.jpg`, 1280x720, under 2 MB (`/yt-thumb` can make them).
6. **Clean** the spoken lines with `/yt-human`, then check it all in:

   ```bash
   python scripts/pipeline.py submit CHANNEL VIDEO_ID
   ```

   Fix whatever it reports. It writes `shots.json` from `script.md` (never
   write `shots.json` by hand, except a shot's `source`, see `/yt-run`) and
   moves the video to `SCRIPTED`. Then offer `/yt-run`.

Never edit `state.json`. Never make up numbers, results or stories.
