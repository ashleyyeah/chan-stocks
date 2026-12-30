"""Delivery helpers: save Markdown/HTML reports, Slack webhook, and email."""

from __future__ import annotations

import html
import smtplib
from datetime import date
from email.message import EmailMessage
from pathlib import Path

import httpx

from chan_stocks.config import EnvSettings
from chan_stocks.models import MorningReportPayload, TickerAnalysis


def save_markdown_report(markdown: str, output_dir: Path | str, report_date: str | None = None) -> Path:
    """Save the Markdown report as <output_dir>/<YYYY-MM-DD>_morning_report.md."""
    day = report_date or date.today().isoformat()
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{day}_morning_report.md"
    path.write_text(markdown, encoding="utf-8")
    return path


def _fmt(val: float | None, digits: int = 2) -> str:
    if val is None:
        return "n/a"
    return f"{val:,.{digits}f}"


def _rel_chart_src(chart_path: str | None, report_dir: Path) -> str | None:
    if not chart_path:
        return None
    p = Path(chart_path)
    try:
        return p.resolve().relative_to(report_dir.resolve()).as_posix()
    except ValueError:
        return p.as_posix()


def _status_badge_class(status: str) -> str:
    if status == "Actionable Signal":
        return "badge badge-action"
    if status == "Watchpoint Test":
        return "badge badge-watch"
    return "badge badge-idle"


def _render_ticker_html(t: TickerAnalysis, report_dir: Path) -> str:
    esc = html.escape
    daily_src = _rel_chart_src(t.chart_path, report_dir)
    weekly_src = _rel_chart_src(t.weekly_chart_path, report_dir)

    charts_html = ""
    if daily_src or weekly_src:
        imgs: list[str] = []
        if weekly_src:
            imgs.append(
                f'<figure class="chart-frame">'
                f'<figcaption>{esc(t.symbol)} — Weekly Chart</figcaption>'
                f'<img src="{esc(weekly_src)}" alt="{esc(t.symbol)} weekly chart">'
                f"</figure>"
            )
        if daily_src:
            imgs.append(
                f'<figure class="chart-frame">'
                f'<figcaption>{esc(t.symbol)} — Daily Chart</figcaption>'
                f'<img src="{esc(daily_src)}" alt="{esc(t.symbol)} daily chart">'
                f"</figure>"
            )
        charts_html = f'<div class="charts-stack">{"".join(imgs)}</div>'

    w_zs = t.weekly_chan.active_zhongshu
    d_zs = t.daily_chan.active_zhongshu
    w_zs_txt = (
        f"ZD {_fmt(w_zs.zd)} – ZG {_fmt(w_zs.zg)} [L{w_zs.level}, {w_zs.stroke_count} strokes]"
        + (" (upgraded)" if w_zs.upgraded else "")
        if w_zs
        else "None active"
    )
    d_zs_txt = (
        f"ZD {_fmt(d_zs.zd)} – ZG {_fmt(d_zs.zg)} [L{d_zs.level}, {d_zs.stroke_count} strokes]"
        + (" (upgraded)" if d_zs.upgraded else "")
        if d_zs
        else "None active"
    )
    w_sig = t.weekly_chan.latest_signal.label if t.weekly_chan.latest_signal else "None"
    d_sig = t.daily_chan.latest_signal.label if t.daily_chan.latest_signal else "None"
    vp = t.daily_indicators.volume_profile
    vp_txt = f"POC {_fmt(vp.poc)} (VAL {_fmt(vp.val)} / VAH {_fmt(vp.vah)})" if vp else "n/a"

    tax_items = "".join(f"<li>{esc(x)}</li>" for x in t.directive.tax_guidance)
    guard_items = "".join(f"<li>{esc(x)}</li>" for x in t.directive.guardrail_notes)

    return f"""
    <section class="ticker-card">
      <div class="ticker-head">
        <div>
          <h2>{esc(t.symbol)} <span class="asset-tag">{esc(t.asset_class)}</span></h2>
          <div class="meta">As of {esc(t.as_of)} &middot; Close <strong>{_fmt(t.daily_indicators.close)}</strong></div>
        </div>
        <div class="{_status_badge_class(t.directive.radar_status)}">{esc(t.directive.radar_status)}</div>
      </div>
      {charts_html}
      <div class="grid-2">
        <div class="subcard">
          <h3>Weekly Structure</h3>
          <ul>
            <li><strong>Zhongshu:</strong> {esc(w_zs_txt)}</li>
            <li><strong>Trend:</strong> {esc(t.weekly_chan.trend_state)} ({esc(t.weekly_chan.price_vs_zhongshu)})</li>
            <li><strong>Latest Signal:</strong> {esc(w_sig)}</li>
            <li><strong>MACD / PMO:</strong> {_fmt(t.weekly_indicators.macd, 3)} / {_fmt(t.weekly_indicators.pmo, 3)}</li>
          </ul>
        </div>
        <div class="subcard">
          <h3>Daily Structure</h3>
          <ul>
            <li><strong>Zhongshu:</strong> {esc(d_zs_txt)}</li>
            <li><strong>Trend:</strong> {esc(t.daily_chan.trend_state)} ({esc(t.daily_chan.price_vs_zhongshu)})</li>
            <li><strong>Latest Signal:</strong> {esc(d_sig)}</li>
            <li><strong>MAs:</strong> EMA21 {_fmt(t.daily_indicators.ema_21)} &middot; SMA50 {_fmt(t.daily_indicators.sma_50)} &middot; SMA200 {_fmt(t.daily_indicators.sma_200)}</li>
            <li><strong>Volume Profile:</strong> {esc(vp_txt)}</li>
          </ul>
        </div>
        <div class="subcard">
          <h3>Interval Nesting (区间套)</h3>
          <ul>
            <li><strong>Summary:</strong> {esc(t.interval_nesting.summary)}</li>
            <li><strong>Weekly:</strong> {esc(t.interval_nesting.weekly_context)}</li>
            <li><strong>Daily:</strong> {esc(t.interval_nesting.daily_confirmation)}</li>
            {f"<li><strong>Hourly:</strong> {esc(t.interval_nesting.hourly_confirmation)}</li>" if t.interval_nesting.hourly_confirmation else ""}
            <li><strong>Strict Weekly 3rd Sell:</strong> {"Confirmed" if t.interval_nesting.strict_weekly_sell3_confirmed else "Not confirmed"}</li>
          </ul>
        </div>
        <div class="subcard">
          <h3>Key Pivot Levels</h3>
          <ul>
            <li><strong>Invalidation:</strong> {_fmt(t.pivots.invalidation_level)}</li>
            <li><strong>Zhongshu Expansion:</strong> {_fmt(t.pivots.zhongshu_expansion_level)}</li>
            <li><strong>Breakdown:</strong> {_fmt(t.pivots.breakdown_level)}</li>
            <li><strong>Weekly ZG / ZD:</strong> {_fmt(t.pivots.weekly_zg)} / {_fmt(t.pivots.weekly_zd)}</li>
            <li><strong>Daily ZG / ZD:</strong> {_fmt(t.pivots.daily_zg)} / {_fmt(t.pivots.daily_zd)}</li>
          </ul>
        </div>
      </div>
      <div class="subcard action-box">
        <h3>Strategy Action &amp; Account Routing</h3>
        <p><strong>Directive:</strong> {esc(t.directive.strategy_action)}</p>
        <p><strong>Target Allocation:</strong> SPY {esc(t.directive.target_spy_pct)} / Individual {esc(t.directive.target_individual_pct)} / SGOV {esc(t.directive.target_sgov_pct)}</p>
        <p><strong>Account Routing:</strong> {esc(t.directive.account_routing)}</p>
        {f"<ul>{tax_items}</ul>" if tax_items else ""}
        {f"<ul>{guard_items}</ul>" if guard_items else ""}
      </div>
    </section>
    """


def render_html_report(payload: MorningReportPayload, report_dir: Path | str = "reports") -> str:
    """Render a self-contained StockCharts-light HTML Morning Report embedding charts."""
    esc = html.escape
    base_dir = Path(report_dir)

    radar_rows = []
    for t in payload.tickers:
        w_sig = t.weekly_chan.latest_signal.label if t.weekly_chan.latest_signal else "None"
        d_sig = t.daily_chan.latest_signal.label if t.daily_chan.latest_signal else "None"
        radar_rows.append(
            f"<tr>"
            f"<td><strong>{esc(t.symbol)}</strong></td>"
            f'<td><span class="{_status_badge_class(t.directive.radar_status)}">{esc(t.directive.radar_status)}</span></td>'
            f"<td>{esc(t.directive.macro_regime)}</td>"
            f"<td>W: {esc(w_sig)}<br>D: {esc(d_sig)}</td>"
            f"<td>{esc(t.directive.strategy_action)}</td>"
            f"</tr>"
        )

    ticker_cards = "".join(_render_ticker_html(t, base_dir) for t in payload.tickers)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Chan-Stocks Morning Report</title>
<style>
  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    background: #e9eef3;
    color: #0f172a;
    margin: 0;
    padding: 20px;
    line-height: 1.45;
  }}
  .container {{ max-width: 1280px; margin: 0 auto; }}
  header {{
    background: #dbe3ec;
    border: 1px solid #94a3b8;
    border-radius: 6px;
    padding: 16px 20px;
    margin-bottom: 18px;
    display: flex;
    justify-content: space-between;
    align-items: center;
  }}
  header h1 {{ margin: 0; font-size: 22px; }}
  .meta {{ font-size: 13px; color: #475569; }}
  .panel {{
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 16px 20px;
    margin-bottom: 18px;
  }}
  h2 {{ margin: 0 0 10px 0; font-size: 18px; }}
  h3 {{ margin: 0 0 8px 0; font-size: 14px; color: #1e293b; border-bottom: 1px solid #e2e8f0; padding-bottom: 4px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid #e2e8f0; vertical-align: top; }}
  th {{ background: #f1f5f9; font-weight: 600; color: #334155; }}
  .badge {{
    display: inline-block;
    padding: 3px 8px;
    border-radius: 4px;
    font-size: 12px;
    font-weight: 600;
    white-space: nowrap;
  }}
  .badge-action {{ background: #fee2e2; color: #991b1b; border: 1px solid #fca5a5; }}
  .badge-watch {{ background: #ffedd5; color: #9a3412; border: 1px solid #fdba74; }}
  .badge-idle {{ background: #e2e8f0; color: #334155; border: 1px solid #cbd5e1; }}
  .ticker-card {{
    background: #ffffff;
    border: 1px solid #94a3b8;
    border-radius: 6px;
    padding: 18px 20px;
    margin-bottom: 20px;
  }}
  .ticker-head {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 12px;
  }}
  .asset-tag {{ font-size: 12px; font-weight: 500; color: #475569; background: #f1f5f9; padding: 2px 6px; border-radius: 4px; }}
  .charts-stack {{ display: flex; flex-direction: column; gap: 14px; margin-bottom: 14px; }}
  .chart-frame {{ margin: 0; border: 1px solid #cbd5e1; border-radius: 4px; background: #f8fafc; overflow: hidden; }}
  .chart-frame figcaption {{ padding: 6px 10px; font-size: 12px; font-weight: 600; color: #334155; background: #f1f5f9; border-bottom: 1px solid #cbd5e1; }}
  .chart-frame img {{ display: block; width: 100%; height: auto; }}
  .grid-2 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 12px; margin-bottom: 12px; }}
  .subcard {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 4px; padding: 12px 14px; font-size: 13px; }}
  .subcard ul {{ margin: 0; padding-left: 18px; }}
  .subcard li {{ margin-bottom: 4px; }}
  .action-box {{ background: #eff6ff; border-color: #bfdbfe; }}
  .action-box p {{ margin: 4px 0; }}
</style>
</head>
<body>
<div class="container">
  <header>
    <div>
      <h1>Chan-Stocks Morning Report</h1>
      <div class="meta">Generated at {esc(payload.generated_at)} &middot; Strategy: <strong>{esc(payload.strategy_mode)}</strong></div>
    </div>
    <div class="meta">{len(payload.tickers)} Watchlist Tickers</div>
  </header>

  <section class="panel">
    <h2>Action Radar</h2>
    <table>
      <thead>
        <tr>
          <th>Symbol</th>
          <th>Radar Status</th>
          <th>Macro Regime</th>
          <th>Latest W / D Signal</th>
          <th>Action Summary</th>
        </tr>
      </thead>
      <tbody>
        {"".join(radar_rows)}
      </tbody>
    </table>
  </section>

  {ticker_cards}
</div>
</body>
</html>
"""


def save_html_report(
    payload: MorningReportPayload,
    output_dir: Path | str,
    report_date: str | None = None,
) -> Path:
    """Save the self-contained HTML report as <output_dir>/<YYYY-MM-DD>_morning_report.html."""
    day = report_date or date.today().isoformat()
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    html_text = render_html_report(payload, report_dir=directory)
    path = directory / f"{day}_morning_report.html"
    path.write_text(html_text, encoding="utf-8")
    return path


def send_slack_notification(markdown: str, webhook_url: str) -> bool:
    """Post a concise Slack message via incoming webhook; True on 2xx."""
    if not webhook_url:
        return False
    try:
        resp = httpx.post(webhook_url, json={"text": markdown[:3500]}, timeout=30.0)
        return 200 <= resp.status_code < 300
    except Exception:
        return False


def send_email_report(
    subject: str,
    markdown: str,
    env: EnvSettings,
    html_body: str | None = None,
) -> bool:
    """Send the report over SMTP when host/from/to are configured."""
    if not (env.smtp_host and env.smtp_from and env.smtp_to):
        return False
    try:
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = env.smtp_from
        message["To"] = env.smtp_to
        message.set_content(markdown)
        if html_body and html_body.strip():
            message.add_alternative(html_body, subtype="html")

        with smtplib.SMTP(env.smtp_host, env.smtp_port, timeout=30) as smtp:
            smtp.ehlo()
            if smtp.has_extn("starttls"):
                smtp.starttls()
                smtp.ehlo()
            if env.smtp_user and env.smtp_password:
                smtp.login(env.smtp_user, env.smtp_password)
            smtp.send_message(message)
        return True
    except Exception:
        return False
