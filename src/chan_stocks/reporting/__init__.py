"""Reporting layer: charts, Markdown/HTML synthesis, and delivery."""

from chan_stocks.reporting.charts import generate_ticker_chart
from chan_stocks.reporting.delivery import (
    render_html_report,
    save_html_report,
    save_markdown_report,
    send_email_report,
    send_slack_notification,
)
from chan_stocks.reporting.synthesizer import render_template_report, synthesize_morning_report

__all__ = [
    "generate_ticker_chart",
    "render_template_report",
    "synthesize_morning_report",
    "render_html_report",
    "save_html_report",
    "save_markdown_report",
    "send_slack_notification",
    "send_email_report",
]
