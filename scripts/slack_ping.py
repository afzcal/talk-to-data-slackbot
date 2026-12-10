"""Slack smoke test: connect one Slack app in Socket Mode and answer "pong" in the thread.

Usage (from the repo root):
    poetry run python scripts/slack_ping.py v1   # analyst-agent-arturo, SLACK_* tokens
    poetry run python scripts/slack_ping.py v2   # R2V2, V2_SLACK_* tokens
Then DM the bot or @mention it in a channel it's in. Stop with Ctrl+C.

At startup it prints how many connections Slack reports for the app: Slack gives each
message to only one open connection, so anything above 1 means another process is
taking some of the messages.
"""

import os
import sys

from dotenv import load_dotenv
from slack_bolt import App
from slack_bolt.adapter.socket_mode import SocketModeHandler

PREFIXES = {"v1": "", "v2": "V2_"}


def main() -> None:
    version = sys.argv[1] if len(sys.argv) > 1 else ""
    if version not in PREFIXES:
        sys.exit("usage: slack_ping.py v1|v2")
    load_dotenv()
    prefix = PREFIXES[version]
    app = App(
        token=os.environ[f"{prefix}SLACK_BOT_TOKEN"],
        signing_secret=os.environ[f"{prefix}SLACK_SIGNING_SECRET"],
    )
    identity = app.client.auth_test()
    print(f"[{version}] Bot token belongs to {identity['user']} in {identity['team']}.", flush=True)

    def reply(event: dict, say) -> None:
        print(f"[{version}] Got a {event.get('channel_type') or 'channel'} message; replying pong.", flush=True)
        say(text=f"pong from {identity['user']} ({version})", thread_ts=event.get("thread_ts") or event["ts"])

    @app.event("app_mention")
    def on_mention(event, say):
        reply(event, say)

    @app.event("message")
    def on_message(event, say):
        if event.get("bot_id") or event.get("subtype") or event.get("channel_type") != "im":
            return
        reply(event, say)

    handler = SocketModeHandler(app, os.environ[f"{prefix}SLACK_APP_TOKEN"])

    def on_hello(client, message: dict, raw_message: str) -> None:
        if message.get("type") != "hello":
            return
        count = message.get("num_connections")
        print(f"[{version}] Connected. Slack reports {count} open connection(s) for this app.", flush=True)
        if count and count > 1:
            print(f"[{version}] WARNING: another process is connected to this app and will get some messages.", flush=True)

    handler.client.message_listeners.append(on_hello)
    handler.start()


if __name__ == "__main__":
    main()
