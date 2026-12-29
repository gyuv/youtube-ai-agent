#!/usr/bin/env python3
"""Get a channel's YouTube refresh token (run on your own computer; opens the browser).

  python scripts/yt_auth.py CHANNEL

Needs YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET in .env (a "Desktop app" OAuth client). Sign in with
the account that owns the channel. The token is saved to .env, which git ignores, and never printed.
"""
from __future__ import annotations

import argparse

from ytos.core import YtosError, channel, cli, env, root, write_text
from ytos.youtube import SCOPES


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("channel")
    cfg = channel(parser.parse_args().channel)
    client = {"client_id": env("YOUTUBE_CLIENT_ID"), "client_secret": env("YOUTUBE_CLIENT_SECRET"),
              "auth_uri": "https://accounts.google.com/o/oauth2/auth", "token_uri": "https://oauth2.googleapis.com/token"}
    if not client["client_id"] or not client["client_secret"]:
        raise YtosError("Put YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET in .env first")
    from google_auth_oauthlib.flow import InstalledAppFlow

    creds = InstalledAppFlow.from_client_config({"installed": client}, SCOPES).run_local_server(port=0, prompt="consent", access_type="offline")
    if not creds.refresh_token:
        raise YtosError("Google returned no refresh token. Remove the app at myaccount.google.com/permissions and try again.")
    name, path = cfg["refresh_token_env"], root() / ".env"
    lines = [l for l in (path.read_text(encoding="utf-8").splitlines() if path.is_file() else []) if not l.startswith(f"{name}=")]
    write_text(path, "\n".join([*lines, f"{name}={creds.refresh_token}"]) + "\n")
    path.chmod(0o600)
    print(f"Saved {name} to .env. For the cloud, add the same value as a GitHub repository secret named {name}.")
    return 0


if __name__ == "__main__":
    cli(main)
