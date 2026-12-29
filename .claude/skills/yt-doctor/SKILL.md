---
name: yt-doctor
description: >-
  Checks that the YouTube automation is healthy: FFmpeg, Python packages,
  each channel's YouTube token, Gemini and Groq keys, GitHub Actions runs and
  stuck uploads. Use for "is everything working", "why didn't it post",
  "check the setup", "yt doctor".
---

# Health check

```bash
python scripts/doctor.py
```

(`--offline` skips everything that needs the network.) The daily YT monitor
run includes the same check, with the real secrets, in its weekly issue.

Explain each ❌ and ⚠️ in plain words and fix what you can:

- **Token rejected:** Google ends tokens after 7 days while the OAuth app is
  in "Testing". Publish the app in Google Cloud, then on the user's own
  computer run `python scripts/yt_auth.py CHANNEL` and update the GitHub secret.
- **Token belongs to another channel:** if it is the right one, put the id it
  prints in `config/channels.json` as `youtube_channel_id`. Uploads stay off
  until it matches.
- **Workflow failing:** read the run's log before suggesting a cause. A green
  run is not proof of an upload: look for "Uploaded:" in the log.
- **Upload never reported back:** see `/yt-post`.

Never print a key or token, and never ask for one in chat.
