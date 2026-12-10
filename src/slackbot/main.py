"""Start one version of the Slackbot: `poetry run slackbot v1` or `poetry run slackbot v2`."""

import argparse
import importlib


def main(argv: list[str] | None = None) -> None:
    """Parse the version and start that version's Slack app in Socket Mode."""
    parser = argparse.ArgumentParser(
        prog="slackbot",
        description="Start one version of the Talk-to-Your-Data Slackbot in Socket Mode.",
    )
    parser.add_argument(
        "version",
        choices=["v1", "v2"],
        help="v1 runs as analyst-agent-arturo (SLACK_* tokens); v2 runs as R2V2 (V2_SLACK_* tokens)",
    )
    args = parser.parse_args(argv)
    slack_app = importlib.import_module(f"slackbot.{args.version}.slack_app")
    slack_app.run()


if __name__ == "__main__":
    main()
