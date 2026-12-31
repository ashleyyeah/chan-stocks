"""End-to-end analysis pipeline: per-ticker Chan Theory analysis and morning report orchestration."""

from __future__ import annotations

import logging
from datetime import date
from pathlib import Path

from chan_stocks.chan import (
    analyze_chan_structure,
    evaluate_interval_nesting,
)
from chan_stocks.config import AppConfig, EnvSettings
from chan_stocks.data import (
    MarketDataProvider,
    MarketDataStore,
    append_live_bar_in_memory,
    build_data_provider,
    resample_daily_to_monthly,
    resample_daily_to_weekly,
    resample_hourly_to_2hour,
)
from chan_stocks.indicators import compute_all_indicators, extract_indicator_snapshot
from chan_stocks.models import (
    AssetClass,
    MorningReportPayload,
    TickerAnalysis,
)
from chan_stocks.portfolio import compute_pivot_levels, evaluate_portfolio_rules
from chan_stocks.reporting import (
    generate_ticker_chart,
    save_html_report,
    save_markdown_report,
    send_email_report,
    send_slack_notification,
    synthesize_morning_report,
)

logger = logging.getLogger(__name__)


def _has_developing_divergence(*chan_analyses: object | None) -> bool:
    """True when any timeframe has a developing MACD divergence warning."""
    for chan in chan_analyses:
        developing = getattr(chan, "developing_stroke", None)
        if developing is not None and getattr(developing, "developing_divergence", None) is not None:
            return True
    return False


def _should_generate_chart(
    config: AppConfig,
    directive_radar_status: str,
    generate_chart: bool | None,
    has_developing_divergence: bool = False,
) -> bool:
    """Resolve chart generation: explicit flag wins, else config policy."""
    if generate_chart is not None:
        return generate_chart
    policy = config.reporting.generate_charts_for
    if policy == "all":
        return True
    if policy == "none":
        return False
    # alerts_only: Actionable Signal / Watchpoint Test radars get annotated
    # screenshots, and so do developing Weekly/Daily MACD divergence warnings
    # (they are early warning signs even before a radar status flips).
    return directive_radar_status != "No Signal" or has_developing_divergence


def analyze_ticker(
    symbol: str,
    asset_class: AssetClass,
    store: MarketDataStore,
    provider: MarketDataProvider | None,
    config: AppConfig,
    generate_chart: bool | None = None,
    report_date: str | None = None,
) -> TickerAnalysis:
    """Run the full deterministic analysis stack for one ticker.

    Loads cached 1Day/1Hour bars from SQLite, optionally overlays a live
    (unfinished) in-memory bar, resamples Weekly, computes indicators, runs
    Chan Theory structure analysis on Weekly/Daily, evaluates interval nesting
    and portfolio rules, and optionally renders a chart PNG. SQLite is never
    mutated by this function.
    """
    symbol = symbol.upper()
    day = report_date or date.today().isoformat()

    daily_df = store.load_bars(symbol, "1Day")
    hourly_df = store.load_bars(symbol, "1Hour")

    # In-memory live bar overlay (never persisted to SQLite).
    has_live_bar = False
    if config.data.include_live_bar and provider is not None:
        try:
            live_bar = provider.fetch_live_bar(symbol)
        except Exception:  # noqa: BLE001 - live quote hiccups must never crash the pipeline
            logger.warning("Live bar fetch failed for %s; using stored bars only", symbol)
            live_bar = None
        daily_df, has_live_bar = append_live_bar_in_memory(daily_df, live_bar)

    # Weekly resample from daily (W-FRI).
    weekly_df = resample_daily_to_weekly(daily_df)

    # Indicator stacks per timeframe (skip empty frames to avoid NaN-only stacks).
    weekly_ind_df = compute_all_indicators(weekly_df) if not weekly_df.empty else weekly_df
    daily_ind_df = compute_all_indicators(daily_df) if not daily_df.empty else daily_df
    hourly_ind_df = compute_all_indicators(hourly_df) if not hourly_df.empty else hourly_df

    # Indicator snapshots (latest bar + visible-range volume profile).
    weekly_snap = extract_indicator_snapshot(
        weekly_ind_df,
        volume_profile_bins=config.indicators.volume_profile_bins,
        visible_bars=config.indicators.weekly_visible_bars,
    )
    daily_snap = extract_indicator_snapshot(
        daily_ind_df,
        volume_profile_bins=config.indicators.volume_profile_bins,
        visible_bars=config.indicators.daily_visible_bars,
    )
    hourly_snap = None
    if not hourly_df.empty:
        hourly_snap = extract_indicator_snapshot(
            hourly_ind_df,
            volume_profile_bins=config.indicators.volume_profile_bins,
            visible_bars=None,
        )

    # Chan Theory structure: Weekly macro context + Daily execution signals.
    monthly_df = resample_daily_to_monthly(daily_df) if not daily_df.empty else daily_df
    monthly_ind_df = compute_all_indicators(monthly_df) if not monthly_df.empty else monthly_df
    monthly_chan = (
        analyze_chan_structure(
            monthly_ind_df,
            "1Month",
            overlap_tolerance_pct=config.chan.overlap_tolerance_pct,
            merge_overlapping_zhongshus=config.chan.merge_overlapping_zhongshus,
            divergence_area_threshold=config.chan.divergence_area_threshold,
            allow_reclaim_buy2=config.chan.allow_reclaim_buy2,
        )
        if not monthly_ind_df.empty
        else None
    )

    weekly_chan = analyze_chan_structure(
        weekly_ind_df,
        "1Week",
        overlap_tolerance_pct=config.chan.overlap_tolerance_pct,
        merge_overlapping_zhongshus=config.chan.merge_overlapping_zhongshus,
        divergence_area_threshold=config.chan.divergence_area_threshold,
        allow_reclaim_buy2=config.chan.allow_reclaim_buy2,
    )
    daily_chan = analyze_chan_structure(
        daily_ind_df,
        "1Day",
        overlap_tolerance_pct=config.chan.overlap_tolerance_pct,
        merge_overlapping_zhongshus=config.chan.merge_overlapping_zhongshus,
        divergence_area_threshold=config.chan.divergence_area_threshold,
        allow_reclaim_buy2=config.chan.allow_reclaim_buy2,
    )

    hourly_chan = (
        analyze_chan_structure(
            hourly_ind_df,
            "1Hour",
            overlap_tolerance_pct=config.chan.overlap_tolerance_pct,
            merge_overlapping_zhongshus=config.chan.merge_overlapping_zhongshus,
            divergence_area_threshold=config.chan.divergence_area_threshold,
            allow_reclaim_buy2=config.chan.allow_reclaim_buy2,
        )
        if not hourly_ind_df.empty
        else None
    )

    two_hour_df = resample_hourly_to_2hour(hourly_df) if not hourly_df.empty else hourly_df
    two_hour_ind_df = compute_all_indicators(two_hour_df) if not two_hour_df.empty else two_hour_df
    two_hour_chan = (
        analyze_chan_structure(
            two_hour_ind_df,
            "2Hour",
            overlap_tolerance_pct=config.chan.overlap_tolerance_pct,
            merge_overlapping_zhongshus=config.chan.merge_overlapping_zhongshus,
            divergence_area_threshold=config.chan.divergence_area_threshold,
            allow_reclaim_buy2=config.chan.allow_reclaim_buy2,
        )
        if not two_hour_ind_df.empty
        else None
    )

    # Interval nesting (区间套) cross-reference.
    nesting = evaluate_interval_nesting(
        weekly_chan, daily_chan, weekly_snap, daily_snap, hourly_chan=hourly_chan
    )

    # Exact pivot levels for entries / invalidation.
    pivots = compute_pivot_levels(weekly_chan, daily_chan, daily_snap)

    # Portfolio rules -> radar status and account routing directive.
    directive = evaluate_portfolio_rules(
        symbol,
        asset_class,
        weekly_chan,
        daily_chan,
        weekly_snap,
        daily_snap,
        nesting,
        pivots,
        config.portfolio,
    )

    # Optional chart rendering (Daily + Weekly StockCharts-style PNGs).
    chart_path: str | None = None
    weekly_chart_path: str | None = None
    if _should_generate_chart(
        config,
        directive.radar_status,
        generate_chart,
        has_developing_divergence=_has_developing_divergence(weekly_chan, daily_chan),
    ):
        if daily_df.empty:
            logger.warning("No daily bars for %s; skipping chart generation", symbol)
        else:
            charts_dir = Path(config.reporting.output_dir) / "charts"
            charts_dir.mkdir(parents=True, exist_ok=True)
            try:
                chart_file = charts_dir / f"{day}_{symbol}.png"
                generate_ticker_chart(
                    symbol,
                    daily_ind_df,
                    daily_chan,
                    daily_snap,
                    chart_file,
                    visible_bars=config.indicators.daily_visible_bars,
                    pivots=pivots,
                    timeframe_label="Daily",
                    show_envelope=config.chan.show_envelope_on_chart,
                )
                chart_path = str(chart_file)
            except Exception:  # noqa: BLE001 - a chart failure must not sink the analysis
                logger.exception("Daily chart generation failed for %s", symbol)

            if not weekly_ind_df.empty:
                try:
                    weekly_chart_file = charts_dir / f"{day}_{symbol}_weekly.png"
                    generate_ticker_chart(
                        symbol,
                        weekly_ind_df,
                        weekly_chan,
                        weekly_snap,
                        weekly_chart_file,
                        visible_bars=config.indicators.weekly_visible_bars,
                        pivots=pivots,
                        timeframe_label="Weekly",
                        show_envelope=config.chan.show_envelope_on_chart,
                    )
                    weekly_chart_path = str(weekly_chart_file)
                except Exception:  # noqa: BLE001 - a chart failure must not sink the analysis
                    logger.exception("Weekly chart generation failed for %s", symbol)

    return TickerAnalysis(
        symbol=symbol,
        asset_class=asset_class,
        as_of=daily_snap.timestamp,
        has_live_bar=has_live_bar,
        weekly_indicators=weekly_snap,
        daily_indicators=daily_snap,
        hourly_indicators=hourly_snap,
        monthly_chan=monthly_chan,
        weekly_chan=weekly_chan,
        daily_chan=daily_chan,
        two_hour_chan=two_hour_chan,
        hourly_chan=hourly_chan,
        interval_nesting=nesting,
        pivots=pivots,
        directive=directive,
        chart_path=chart_path,
        weekly_chart_path=weekly_chart_path,
    )


def run_morning_report(
    config: AppConfig,
    env: EnvSettings,
    sync: bool = True,
    provider: MarketDataProvider | None = None,
    store: MarketDataStore | None = None,
    report_date: str | None = None,
) -> dict:
    """Run the full morning report for the configured watchlist.

    Syncs SQLite caches, analyzes every watchlist ticker, synthesizes the
    Markdown report (LLM or deterministic template), persists the report and a
    JSON snapshot, and optionally delivers via Slack / email.
    """
    day = report_date or date.today().isoformat()

    if store is None:
        store = MarketDataStore(config.data.db_path)
    if provider is None and (sync or config.data.include_live_bar):
        provider = build_data_provider(env)

    analyses: list[TickerAnalysis] = []
    for item in config.watchlist:
        if sync and provider is not None:
            counts = store.sync_symbol(
                item.symbol,
                provider,
                daily_history_years=config.data.daily_history_years,
                hourly_history_days=config.data.hourly_history_days,
            )
            logger.info(
                "Synced %s: %d daily / %d hourly bars upserted",
                item.symbol,
                counts.get("1Day", 0),
                counts.get("1Hour", 0),
            )
        analyses.append(
            analyze_ticker(
                item.symbol,
                item.asset_class,
                store,
                provider,
                config,
                report_date=report_date,
            )
        )

    payload = MorningReportPayload(
        as_of=day,
        strategy_mode=config.portfolio.strategy_mode,
        tickers=analyses,
    )

    markdown, provider_used = synthesize_morning_report(payload, env)

    report_path = save_markdown_report(markdown, config.reporting.output_dir, report_date=report_date)
    html_path = save_html_report(payload, config.reporting.output_dir, report_date=report_date)

    # Deterministic JSON snapshot alongside the Markdown report.
    json_path = Path(config.reporting.output_dir) / f"{day}_analysis.json"
    json_path.write_text(payload.model_dump_json(indent=2), encoding="utf-8")

    slack_sent = False
    if config.reporting.send_slack and env.slack_webhook_url:
        slack_sent = send_slack_notification(markdown, env.slack_webhook_url)

    email_sent = False
    if config.reporting.send_email:
        email_sent = send_email_report(
            f"Chan-Stocks Morning Report {day}",
            markdown,
            env,
            html_body=html_path.read_text(encoding="utf-8"),
        )

    return {
        "payload": payload,
        "markdown": markdown,
        "provider_used": provider_used,
        "report_path": report_path,
        "html_path": html_path,
        "json_path": json_path,
        "slack_sent": slack_sent,
        "email_sent": email_sent,
    }