"""Tests for Portfolio Rules Engine (Three-Layer Filter + Strategy A/B)."""

from __future__ import annotations

from chan_stocks.config import PortfolioConfig
from chan_stocks.models import (
    ChanSignal,
    ChanTimeframeAnalysis,
    IndicatorSnapshot,
    IntervalNestingResult,
    PivotLevels,
    Zhongshu,
)
from chan_stocks.portfolio import evaluate_portfolio_rules


def _make_chan(tf: str, trend: str, sig_type: str | None = None, price_vs_zs: str = "inside_zs") -> ChanTimeframeAnalysis:
    sig = (
        ChanSignal(
            signal_type=sig_type,
            label=sig_type,
            timestamp="2024-07-01",
            price=100.0,
            stroke_index=5,
            details="test",
        )
        if sig_type
        else None
    )
    zs = Zhongshu(
        index=0, start_timestamp="2024-01-01", end_timestamp="2024-06-01",
        start_stroke_index=0, end_stroke_index=2, zg=110.0, zd=95.0, gg=112.0, dd=92.0, stroke_count=3,
    )
    return ChanTimeframeAnalysis(
        timeframe=tf,
        merged_bar_count=100,
        fractal_count=20,
        stroke_count=6,
        active_zhongshu=zs,
        recent_zhongshus=[zs],
        latest_signal=sig,
        trend_state=trend,
        price_vs_zhongshu=price_vs_zs,
    )


def test_strict_weekly_sell3_filter_prevents_whipsaw() -> None:
    w_chan = _make_chan("1Week", "downtrend", "sell_3", "below_zd")
    d_chan = _make_chan("1Day", "uptrend", "buy_2", "above_zg")
    w_snap = IndicatorSnapshot(timestamp="2024-07-01", close=92.0)
    d_snap = IndicatorSnapshot(timestamp="2024-07-01", close=92.0)
    pivots = PivotLevels(weekly_zd=95.0, weekly_zg=110.0)
    cfg = PortfolioConfig(strategy_mode="strategy_b", strict_weekly_sell3_filter=True)

    # Unconfirmed -> stays in weekly_zhongshu_chop (avoids V-bottom whipsaw)
    nesting_unconfirmed = IntervalNestingResult(
        aligned=False, summary="unconfirmed", weekly_context="", daily_confirmation="",
        strict_weekly_sell3_confirmed=False,
    )
    d_unconf = evaluate_portfolio_rules("SPY", "core_etf", w_chan, d_chan, w_snap, d_snap, nesting_unconfirmed, pivots, cfg)
    assert d_unconf.macro_regime == "weekly_zhongshu_chop"

    # Confirmed -> enters weekly_downtrend Defensive Mode with tax waterfall
    nesting_confirmed = IntervalNestingResult(
        aligned=True, summary="confirmed", weekly_context="", daily_confirmation="",
        strict_weekly_sell3_confirmed=True,
    )
    d_conf = evaluate_portfolio_rules("SPY", "core_etf", w_chan, d_chan, w_snap, d_snap, nesting_confirmed, pivots, cfg)
    assert d_conf.macro_regime == "weekly_downtrend"
    assert d_conf.radar_status == "Actionable Signal"
    assert d_conf.target_sgov_pct == "80%-100%"
    assert d_conf.target_individual_pct == "0%"
    assert len(d_conf.tax_guidance) == 4


def test_strategy_a_vs_b_and_individual_cap() -> None:
    w_chan = _make_chan("1Week", "downtrend", "sell_3", "below_zd")
    d_chan = _make_chan("1Day", "downtrend", "sell_3", "below_zd")
    w_snap = IndicatorSnapshot(timestamp="2024-07-01", close=90.0)
    d_snap = IndicatorSnapshot(timestamp="2024-07-01", close=90.0)
    pivots = PivotLevels(weekly_zd=95.0, weekly_zg=110.0)
    nesting = IntervalNestingResult(
        aligned=True, summary="confirmed", weekly_context="", daily_confirmation="",
        strict_weekly_sell3_confirmed=True,
    )

    cfg_a = PortfolioConfig(strategy_mode="strategy_a", max_individual_stock_pct=30)
    dir_a = evaluate_portfolio_rules("SPY", "core_etf", w_chan, d_chan, w_snap, d_snap, nesting, pivots, cfg_a)
    assert "70% core SPY untouched" in dir_a.strategy_action
    assert any("<= 30%" in n for n in dir_a.guardrail_notes)

    cfg_b = PortfolioConfig(strategy_mode="strategy_b", max_individual_stock_pct=30)
    dir_b = evaluate_portfolio_rules("MSFT", "individual_stock", w_chan, d_chan, w_snap, d_snap, nesting, pivots, cfg_b)
    assert "exit MSFT to 0%" in dir_b.strategy_action


def test_individual_stock_routes_to_non_taxable_accounts() -> None:
    w_chan = _make_chan("1Week", "uptrend", "buy_3", "above_zg")
    d_chan = _make_chan("1Day", "uptrend", "buy_2", "above_zg")
    w_snap = IndicatorSnapshot(timestamp="2024-07-01", close=115.0)
    d_snap = IndicatorSnapshot(timestamp="2024-07-01", close=115.0)
    pivots = PivotLevels(weekly_zd=95.0, weekly_zg=110.0, daily_zg=112.0)
    nesting = IntervalNestingResult(
        aligned=True, summary="bullish", weekly_context="", daily_confirmation="",
        strict_weekly_sell3_confirmed=False,
    )
    cfg = PortfolioConfig(strategy_mode="strategy_b", max_individual_stock_pct=25)

    directive = evaluate_portfolio_rules("MSFT", "individual_stock", w_chan, d_chan, w_snap, d_snap, nesting, pivots, cfg)
    assert directive.macro_regime == "weekly_uptrend"
    assert directive.target_individual_pct == "0%-25%"
    assert "401(k) / Roth IRA only" in directive.account_routing
