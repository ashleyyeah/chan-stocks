"""Offline tests for chan_stocks.reporting: templates, delivery, and charts."""

from __future__ import annotations

import os
from pathlib import Path

from chan_stocks.chan import analyze_chan_structure
from chan_stocks.config import EnvSettings
from chan_stocks.indicators import compute_all_indicators, extract_indicator_snapshot
from chan_stocks.models import (
    ChanSignal,
    ChanTimeframeAnalysis,
    DivergenceSignal,
    IndicatorSnapshot,
    IntervalNestingResult,
    MorningReportPayload,
    PivotLevels,
    PortfolioDirective,
    TickerAnalysis,
    Zhongshu,
)
from chan_stocks.reporting import (
    generate_ticker_chart,
    render_template_report,
    save_html_report,
    save_markdown_report,
    send_email_report,
    send_slack_notification,
    synthesize_morning_report,
)
from tests.conftest import make_ohlcv_from_closes, make_oscillating_series


def _snapshot(close: float = 100.0) -> IndicatorSnapshot:
    return IndicatorSnapshot(timestamp="2024-06-03T00:00:00+00:00", close=close)


def _chan(timeframe: str = "1Day") -> ChanTimeframeAnalysis:
    return ChanTimeframeAnalysis(
        timeframe=timeframe,
        merged_bar_count=500,
        fractal_count=42,
        stroke_count=17,
    )


def _directive() -> PortfolioDirective:
    return PortfolioDirective(
        radar_status="Watchpoint Test",
        macro_regime="weekly_uptrend",
        target_spy_pct="60%",
        target_individual_pct="35%",
        target_sgov_pct="5%",
        account_routing="taxable + IRA split",
        strategy_action="Hold; add on daily buy_2 confirmation.",
    )


def _ticker(symbol: str = "MSFT") -> TickerAnalysis:
    return TickerAnalysis(
        symbol=symbol,
        asset_class="individual_stock",
        as_of="2024-06-03",
        has_live_bar=False,
        weekly_indicators=_snapshot(),
        daily_indicators=_snapshot(),
        weekly_chan=_chan("1Week"),
        daily_chan=_chan("1Day"),
        interval_nesting=IntervalNestingResult(
            aligned=True,
            summary="Nested pullback into daily Zhongshu.",
            weekly_context="Weekly uptrend intact.",
            daily_confirmation="Daily bottom fractal pending.",
        ),
        pivots=PivotLevels(
            invalidation_level=95.0,
            zhongshu_expansion_level=110.0,
            breakdown_level=92.0,
            weekly_zg=108.0,
            weekly_zd=96.0,
            daily_zg=104.0,
            daily_zd=98.0,
            daily_poc=101.0,
        ),
        directive=_directive(),
    )


def _payload(ticker: TickerAnalysis | None = None) -> MorningReportPayload:
    return MorningReportPayload(
        generated_at="2024-06-03T08:00:00",
        strategy_mode="strategy_b",
        tickers=[ticker] if ticker is not None else [],
    )


def test_render_template_report_sections() -> None:
    markdown = render_template_report(_payload(_ticker("MSFT")))

    for expected in (
        "Action Radar",
        "Weekly Structure",
        "Daily Structure",
        "Key Pivot Levels",
        "Strategy Action & Account Routing",
        "MSFT",
    ):
        assert expected in markdown


def test_synthesize_morning_report_template_and_auto_fallback() -> None:
    payload = _payload(_ticker("MSFT"))

    env_template = EnvSettings(llm_provider="template")
    markdown, provider = synthesize_morning_report(payload, env_template)
    assert provider == "template"
    assert "Action Radar" in markdown

    # auto with no API keys must fall back to template, without any network call.
    env_auto = EnvSettings(
        llm_provider="auto",
        openai_api_key="",
        anthropic_api_key="",
        gemini_api_key="",
    )
    markdown, provider = synthesize_morning_report(payload, env_auto)
    assert provider == "template"
    assert "Action Radar" in markdown


def test_save_markdown_report_and_unconfigured_delivery(tmp_path: Path) -> None:
    path = save_markdown_report("# Morning Report\n", tmp_path, report_date="2024-06-03")
    assert path == tmp_path / "2024-06-03_morning_report.md"
    assert path.exists()
    assert "# Morning Report" in path.read_text(encoding="utf-8")

    # Empty webhook / unconfigured SMTP must be no-ops returning False (no network).
    assert send_slack_notification("hi", "") is False
    assert send_email_report("subj", "body", EnvSettings()) is False


def test_generate_ticker_chart_without_macd_or_pmo(tmp_path: Path) -> None:
    # Plain OHLCV frame without macd/pmo columns: regression for panel_ratios fix.
    df = make_ohlcv_from_closes([100.0 + i * 0.5 + (i % 7) for i in range(300)])
    assert "macd" not in df.columns and "pmo" not in df.columns

    output_path = tmp_path / "charts" / "MSFT.png"
    result = generate_ticker_chart(
        "MSFT",
        df,
        daily_chan=_chan("1Day"),
        daily_indicators=_snapshot(),
        output_path=output_path,
    )

    assert result == output_path
    assert output_path.exists()
    assert output_path.stat().st_size > 0
    with open(output_path, "rb") as fh:
        assert fh.read(8) == b"\x89PNG\r\n\x1a\n"


def test_generate_stockcharts_full_annotated_chart(tmp_path: Path) -> None:
    raw = make_oscillating_series(n_bars=420, base_price=500.0, drift_per_bar=0.25, amplitude=25.0)
    ind_df = compute_all_indicators(raw)
    snap = extract_indicator_snapshot(ind_df, volume_profile_bins=24, visible_bars=180)
    chan = analyze_chan_structure(ind_df, "1Day")

    # Inject explicit Zhongshu + signals + divergence inside the visible window
    win = ind_df.tail(180)
    zs_start = win.index[65].isoformat()
    zs_end = win.index[120].isoformat()
    zs = Zhongshu(
        index=99,
        start_timestamp=zs_start,
        end_timestamp=zs_end,
        start_stroke_index=1,
        end_stroke_index=4,
        zg=float(win["high"].iloc[65:121].quantile(0.80)),
        zd=float(win["low"].iloc[65:121].quantile(0.25)),
        gg=float(win["high"].iloc[65:121].max()),
        dd=float(win["low"].iloc[65:121].min()),
        stroke_count=4,
    )
    chan.active_zhongshu = zs
    chan.recent_zhongshus = [zs]
    chan.signals = [
        ChanSignal(
            signal_type="sell_1",
            label="Sell 1 (一卖)",
            timestamp=win.index[118].isoformat(),
            price=float(win["high"].iloc[118]),
            stroke_index=4,
            zhongshu_index=99,
            details="Top divergence",
        ),
        ChanSignal(
            signal_type="sell_3",
            label="Sell 3 (三卖)",
            timestamp=win.index[148].isoformat(),
            price=float(win["high"].iloc[148]),
            stroke_index=6,
            zhongshu_index=99,
            details="Rejected below ZD",
        ),
    ]
    if len(chan.strokes) >= 3:
        chan.divergences = [
            DivergenceSignal(
                kind="top_divergence",
                timestamp=chan.strokes[-1].end_timestamp,
                price=chan.strokes[-1].high,
                entering_stroke_index=chan.strokes[-3].index,
                leaving_stroke_index=chan.strokes[-1].index,
                entering_macd_area=10.0,
                leaving_macd_area=5.0,
                entering_macd_peak=2.0,
                leaving_macd_peak=1.0,
                area_ratio=0.5,
                peak_ratio=0.5,
            )
        ]

    pivots = PivotLevels(
        breakdown_level=zs.zd,
        daily_zg=zs.zg,
        daily_zd=zs.zd,
        daily_poc=snap.volume_profile.poc if snap.volume_profile else None,
    )

    output_path = tmp_path / "charts" / "SPY_full.png"
    result = generate_ticker_chart(
        "SPY",
        ind_df,
        daily_chan=chan,
        daily_indicators=snap,
        output_path=output_path,
        visible_bars=180,
        pivots=pivots,
        timeframe_label="Daily",
    )

    assert result == output_path
    assert output_path.exists()
    assert output_path.stat().st_size > 20_000
    with open(output_path, "rb") as fh:
        assert fh.read(8) == b"\x89PNG\r\n\x1a\n"


def test_save_html_report_renders_radar_and_charts(tmp_path: Path) -> None:
    t = _ticker("SPY")
    t.chart_path = str(tmp_path / "charts" / "2024-06-03_SPY.png")
    t.weekly_chart_path = str(tmp_path / "charts" / "2024-06-03_SPY_weekly.png")
    payload = _payload(t)

    html_path = save_html_report(payload, tmp_path, report_date="2024-06-03")
    assert html_path == tmp_path / "2024-06-03_morning_report.html"
    assert html_path.exists()
    content = html_path.read_text(encoding="utf-8")
    assert "Action Radar" in content
    assert "SPY" in content
    assert '<img src="charts/2024-06-03_SPY.png"' in content
    assert '<img src="charts/2024-06-03_SPY_weekly.png"' in content


def test_generate_ticker_chart_rejects_empty_frame(tmp_path: Path) -> None:
    import pandas as pd

    try:
        generate_ticker_chart(
            "MSFT",
            pd.DataFrame(),
            daily_chan=_chan("1Day"),
            daily_indicators=_snapshot(),
            output_path=tmp_path / "x.png",
        )
        raise AssertionError("expected ValueError for empty daily_df")
    except ValueError:
        pass