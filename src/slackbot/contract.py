"""The reply shape both versions return, so the comparison script and lesson 7's eval can call either one."""

from typing import Literal, TypedDict

Route = Literal["answer", "ask", "refuse", "error"]


class BotReply(TypedDict):
    """What `slackbot.vN.bot.answer()` returns.

    text: the reply as it would be posted in Slack.
    route: answer (a result), ask (a clarifying question), refuse, or error.
    sql: the SQL that produced the answer, if any.
    chart_path: path to a chart PNG, if the answer is a chart.
    """

    text: str
    route: Route
    sql: str | None
    chart_path: str | None
