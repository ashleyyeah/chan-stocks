"""Tests for the deterministic Chan Theory structure engine."""

from __future__ import annotations

import pandas as pd

from chan_stocks.chan import (
    analyze_chan_structure,
    build_strokes,
    classify_chan_signals,
    compute_developing_stroke,
    detect_divergences,
    detect_fractals,
    detect_zhongshus,
    evaluate_interval_nesting,
    merge_klines,
)
from chan_stocks.models import (
    ChanSignal,
    ChanTimeframeAnalysis,
    Fractal,
    IndicatorSnapshot,
    Stroke,
    Zhongshu,
)


def _df_from_hl(highs: list[float], lows: list[float]) -> pd.DataFrame:
    idx = pd.date_range("2024-01-02", periods=len(highs), freq="B", tz="UTC")
    closes = [(h + l) / 2.0 for h, l in zip(highs, lows)]
    return pd.DataFrame(
        {"open": closes, "high": highs, "low": lows, "close": closes, "volume": [1000.0] * len(highs)},
        index=idx,
    )


def test_merge_klines_up_and_down_inclusion() -> None:
    # Up trend: bar 0 (10, 8), bar 1 (12, 9) -> up; bar 2 (11.5, 9.5) inside bar 1 -> max high=12, max low=9.5
    df_up = _df_from_hl([10.0, 12.0, 11.5], [8.0, 9.0, 9.5])
    merged_up = merge_klines(df_up)
    assert len(merged_up) == 2
    assert merged_up[1].high == 12.0
    assert merged_up[1].low == 9.5

    # Down trend: bar 0 (12, 10), bar 1 (10, 8) -> down; bar 2 (9.5, 8.5) inside bar 1 -> min high=9.5, min low=8
    df_down = _df_from_hl([12.0, 10.0, 9.5], [10.0, 8.0, 8.5])
    merged_down = merge_klines(df_down)
    assert len(merged_down) == 2
    assert merged_down[1].high == 9.5
    assert merged_down[1].low == 8.0


def test_detect_fractals_top_and_bottom() -> None:
    # Clear top at idx 1, clear bottom at idx 3
    df = _df_from_hl([10, 12, 11, 9, 11], [8, 10, 9, 7, 9])
    merged = merge_klines(df)
    fractals = detect_fractals(merged)
    kinds = [f.kind for f in fractals]
    assert "top" in kinds
    assert "bottom" in kinds


def test_zhongshu_divergence_and_signals_on_crafted_strokes() -> None:
    # Downward entering stroke -> 3-stroke Zhongshu [ZD=100, ZG=110] -> leaving down stroke below ZD with weaker MACD -> Buy 1,
    # then bounce up, then pullback holding higher low -> Buy 2.
    strokes = [
        Stroke(index=0, direction="down", start_timestamp="2024-01-01", end_timestamp="2024-01-10",
               start_raw_index=0, end_raw_index=10, start_price=130, end_price=100, high=130, low=100, macd_area=20.0, macd_peak=3.0),
        Stroke(index=1, direction="up", start_timestamp="2024-01-10", end_timestamp="2024-01-20",
               start_raw_index=10, end_raw_index=20, start_price=100, end_price=112, high=112, low=100, macd_area=8.0, macd_peak=1.2),
        Stroke(index=2, direction="down", start_timestamp="2024-01-20", end_timestamp="2024-01-30",
               start_raw_index=20, end_raw_index=30, start_price=112, end_price=101, high=112, low=101, macd_area=7.0, macd_peak=1.0),
        Stroke(index=3, direction="up", start_timestamp="2024-01-30", end_timestamp="2024-02-10",
               start_raw_index=30, end_raw_index=40, start_price=101, end_price=110, high=110, low=101, macd_area=6.0, macd_peak=0.9),
        Stroke(index=4, direction="down", start_timestamp="2024-02-10", end_timestamp="2024-02-20",
               start_raw_index=40, end_raw_index=50, start_price=110, end_price=92, high=110, low=92, macd_area=10.0, macd_peak=1.5),
        Stroke(index=5, direction="up", start_timestamp="2024-02-20", end_timestamp="2024-03-01",
               start_raw_index=50, end_raw_index=60, start_price=92, end_price=99, high=99, low=92, macd_area=5.0, macd_peak=0.8),
        Stroke(index=6, direction="down", start_timestamp="2024-03-01", end_timestamp="2024-03-10",
               start_raw_index=60, end_raw_index=70, start_price=99, end_price=95, high=99, low=95, macd_area=3.0, macd_peak=0.5),
        Stroke(index=7, direction="up", start_timestamp="2024-03-10", end_timestamp="2024-03-20",
               start_raw_index=70, end_raw_index=80, start_price=95, end_price=103, high=103, low=95, macd_area=9.0, macd_peak=1.3),
    ]

    zss = detect_zhongshus(strokes)
    # Strokes 5..7 (up 92->99, down 99->95, up 95->103) are a pure Lesson 17
    # Up -> Dip -> Higher Up continuation (dip low 95 > stroke-1 low 92, higher
    # high 103 > stroke-1 high 99), not a Zhongshu: only the box on 1..3 remains.
    assert len(zss) == 1
    assert zss[0].zg == 110.0
    assert zss[0].zd == 101.0

    divs = detect_divergences(strokes, zss)
    assert any(d.kind == "bottom_divergence" for d in divs)

    signals = classify_chan_signals(strokes, zss, divs)
    sig_types = {s.signal_type for s in signals}
    assert "buy_1" in sig_types
    assert "buy_2" in sig_types
    assert "sell_3" in sig_types
    assert "zhongshu_expansion" in sig_types


def test_full_chan_analysis_on_oscillating_series(oscillating_daily_df: pd.DataFrame) -> None:
    chan = analyze_chan_structure(oscillating_daily_df, "1Day")
    assert chan.merged_bar_count > 0
    assert chan.fractal_count > 10
    assert chan.stroke_count >= 5
    assert chan.active_zhongshu is not None
    assert chan.active_zhongshu.zg > chan.active_zhongshu.zd


def test_interval_nesting_strict_weekly_sell3_vs_v_bottom() -> None:
    weekly_zs = Zhongshu(
        index=0, start_timestamp="2024-01-01", end_timestamp="2024-06-01",
        start_stroke_index=0, end_stroke_index=2, zg=520.0, zd=480.0, gg=530.0, dd=475.0, stroke_count=3,
    )
    weekly_chan = ChanTimeframeAnalysis(
        timeframe="1Week", merged_bar_count=100, fractal_count=20, stroke_count=6,
        active_zhongshu=weekly_zs, recent_zhongshus=[weekly_zs],
        latest_signal=ChanSignal(
            signal_type="sell_3", label="Sell 3 (三卖)", timestamp="2024-07-01",
            price=470.0, stroke_index=5, zhongshu_index=0, details="Below ZD",
        ),
        trend_state="downtrend", price_vs_zhongshu="below_zd",
    )
    w_snap = IndicatorSnapshot(timestamp="2024-07-05", close=465.0, sma_50=490.0, sma_120=460.0, sma_200=420.0)
    d_snap = IndicatorSnapshot(timestamp="2024-07-05", close=465.0)

    # Case 1: Daily retest failed (sell_3) -> strict Weekly 3rd Sell CONFIRMED
    daily_failed = ChanTimeframeAnalysis(
        timeframe="1Day", merged_bar_count=200, fractal_count=40, stroke_count=10,
        latest_signal=ChanSignal(
            signal_type="sell_3", label="Sell 3 (三卖)", timestamp="2024-07-04",
            price=472.0, stroke_index=9, details="Daily retest failed",
        ),
        trend_state="downtrend", price_vs_zhongshu="below_zd",
    )
    res_confirmed = evaluate_interval_nesting(weekly_chan, daily_failed, w_snap, d_snap)
    assert res_confirmed.strict_weekly_sell3_confirmed is True
    assert any("120W SMA" in s for s in res_confirmed.near_weekly_key_smas)

    # Case 2: V-bottom recovery (Daily uptrend / buy_2) -> strict Weekly 3rd Sell NOT confirmed
    daily_vbottom = ChanTimeframeAnalysis(
        timeframe="1Day", merged_bar_count=200, fractal_count=40, stroke_count=10,
        latest_signal=ChanSignal(
            signal_type="buy_2", label="Buy 2 (二买)", timestamp="2024-07-04",
            price=462.0, stroke_index=9, details="V-bottom higher low",
        ),
        trend_state="uptrend", price_vs_zhongshu="above_zg",
    )
    res_vbottom = evaluate_interval_nesting(weekly_chan, daily_vbottom, w_snap, d_snap)
    assert res_vbottom.strict_weekly_sell3_confirmed is False


def _weekly_zd_break_setup() -> tuple[ChanTimeframeAnalysis, IndicatorSnapshot, IndicatorSnapshot]:
    """Weekly Sell 3 pressure: close below Weekly ZD (480) with sell_3 signal."""
    weekly_zs = Zhongshu(
        index=0, start_timestamp="2024-01-01", end_timestamp="2024-06-01",
        start_stroke_index=0, end_stroke_index=2, zg=520.0, zd=480.0, gg=530.0, dd=475.0, stroke_count=3,
    )
    weekly_chan = ChanTimeframeAnalysis(
        timeframe="1Week", merged_bar_count=100, fractal_count=20, stroke_count=6,
        active_zhongshu=weekly_zs, recent_zhongshus=[weekly_zs],
        latest_signal=ChanSignal(
            signal_type="sell_3", label="Sell 3 (\u4e09\u5356)", timestamp="2024-07-01",
            price=470.0, stroke_index=5, zhongshu_index=0, details="Below ZD",
        ),
        trend_state="downtrend", price_vs_zhongshu="below_zd",
    )
    w_snap = IndicatorSnapshot(timestamp="2024-07-05", close=465.0, sma_50=490.0, sma_120=460.0, sma_200=420.0)
    d_snap = IndicatorSnapshot(timestamp="2024-07-05", close=465.0)
    return weekly_chan, w_snap, d_snap


def test_interval_nesting_strict_weekly_sell3_needs_failed_daily_retest_not_straight_break() -> None:
    # Regression: a straight-down break below Weekly ZD with a fresh Daily Buy signal
    # (e.g. buy_1 bottom divergence) must NOT confirm the Weekly Sell 3.
    weekly_chan, w_snap, d_snap = _weekly_zd_break_setup()
    down_stroke = Stroke(
        index=9, direction="down", start_timestamp="2024-06-20", end_timestamp="2024-07-04",
        start_raw_index=120, end_raw_index=135, start_price=478.0, end_price=465.0, high=478.0, low=465.0,
    )

    # Case 1: straight-down break, Daily latest_signal is buy_1 bottom divergence -> NOT confirmed.
    daily_buy1 = ChanTimeframeAnalysis(
        timeframe="1Day", merged_bar_count=200, fractal_count=40, stroke_count=10,
        latest_stroke=down_stroke,
        latest_signal=ChanSignal(
            signal_type="buy_1", label="Buy 1 (\u4e00\u4e70)", timestamp="2024-07-04",
            price=465.0, stroke_index=9, details="Bottom divergence vs prior leg",
        ),
        trend_state="downtrend", price_vs_zhongshu="below_zd", strokes=[down_stroke],
    )
    res_buy1 = evaluate_interval_nesting(weekly_chan, daily_buy1, w_snap, d_snap)
    assert res_buy1.strict_weekly_sell3_confirmed is False

    # Case 1b: straight-down break with NO Daily signal and a single down stroke
    # (old catch-all branch used to confirm here) -> NOT confirmed.
    daily_plain = ChanTimeframeAnalysis(
        timeframe="1Day", merged_bar_count=200, fractal_count=40, stroke_count=10,
        latest_stroke=down_stroke,
        latest_signal=None,
        trend_state="downtrend", price_vs_zhongshu="below_zd", strokes=[down_stroke],
    )
    res_plain = evaluate_interval_nesting(weekly_chan, daily_plain, w_snap, d_snap)
    assert res_plain.strict_weekly_sell3_confirmed is False


def test_interval_nesting_strict_weekly_sell3_confirmed_by_rebound_lower_low_rollover() -> None:
    # Regression: Daily rebound peaking BELOW Weekly ZD (480) that rolls over to a lower low
    # is a genuine failed retest -> CONFIRMED, even with no explicit Daily Sell 2/3.
    weekly_chan, w_snap, d_snap = _weekly_zd_break_setup()
    retest_up = Stroke(
        index=8, direction="up", start_timestamp="2024-06-10", end_timestamp="2024-06-25",
        start_raw_index=110, end_raw_index=125, start_price=455.0, end_price=472.0, high=472.0, low=455.0,
    )
    roll_down = Stroke(
        index=9, direction="down", start_timestamp="2024-06-25", end_timestamp="2024-07-04",
        start_raw_index=125, end_raw_index=135, start_price=472.0, end_price=460.0, high=472.0, low=452.0,
    )

    # Case 2: no Daily signal at all (d_sig=None) -> CONFIRMED via failed-retest rollover.
    daily_failed_none = ChanTimeframeAnalysis(
        timeframe="1Day", merged_bar_count=200, fractal_count=40, stroke_count=10,
        latest_stroke=roll_down,
        latest_signal=None,
        trend_state="downtrend", price_vs_zhongshu="below_zd",
        strokes=[retest_up, roll_down],
    )
    res_none = evaluate_interval_nesting(weekly_chan, daily_failed_none, w_snap, d_snap)
    assert res_none.strict_weekly_sell3_confirmed is True

    # Case 2b: latest Daily signal is zhongshu_expansion (not a Buy) -> still CONFIRMED.
    daily_failed_expansion = daily_failed_none.model_copy(
        update={
            "latest_signal": ChanSignal(
                signal_type="zhongshu_expansion", label="\u4e2d\u67a2\u6269\u5c55",
                timestamp="2024-07-04", price=460.0, stroke_index=9,
                details="Leaving stroke extended below box",
            )
        }
    )
    res_expansion = evaluate_interval_nesting(weekly_chan, daily_failed_expansion, w_snap, d_snap)
    assert res_expansion.strict_weekly_sell3_confirmed is True


def test_inward_fuzzy_boundary_allows_small_spike_into_zg_and_zd() -> None:
    # Core Zhongshu formed by strokes 1..3: ZD=700, ZG=750 (height=50).
    # Stroke 4 breaks up to 780, stroke 5 pulls back with a tiny -0.5% spike into ZG (746.25 vs 750),
    # showing support right at ZG.
    strokes = [
        Stroke(index=0, direction="up", start_timestamp="2026-03-30", end_timestamp="2026-06-02",
               start_raw_index=0, end_raw_index=20, start_price=620, end_price=754, high=754, low=620),
        Stroke(index=1, direction="down", start_timestamp="2026-06-02", end_timestamp="2026-06-26",
               start_raw_index=20, end_raw_index=35, start_price=754, end_price=695, high=754, low=695),
        Stroke(index=2, direction="up", start_timestamp="2026-06-26", end_timestamp="2026-07-15",
               start_raw_index=35, end_raw_index=48, start_price=695, end_price=750, high=750, low=695),
        Stroke(index=3, direction="down", start_timestamp="2026-07-15", end_timestamp="2026-07-29",
               start_raw_index=48, end_raw_index=58, start_price=750, end_price=700, high=750, low=700),
        Stroke(index=4, direction="up", start_timestamp="2026-07-29", end_timestamp="2026-08-05",
               start_raw_index=58, end_raw_index=63, start_price=700, end_price=780, high=780, low=700),
        Stroke(index=5, direction="down", start_timestamp="2026-08-05", end_timestamp="2026-08-20",
               start_raw_index=63, end_raw_index=74, start_price=780, end_price=746.25, high=780, low=746.25),
        Stroke(index=6, direction="up", start_timestamp="2026-08-20", end_timestamp="2026-08-28",
               start_raw_index=74, end_raw_index=80, start_price=746.25, end_price=790, high=790, low=746.25),
    ]

    # Strict 0% tolerance treats the -0.5% spike (746.25 <= 750) as re-entering and extending the box (no Buy 3).
    strict_zss = detect_zhongshus(strokes, overlap_tolerance_pct=0.0, merge_overlapping=False)
    assert len(strict_zss) == 1
    assert strict_zss[0].end_stroke_index == 5
    strict_sigs = classify_chan_signals(strokes, strict_zss, [], overlap_tolerance_pct=0.0)
    assert not any(s.signal_type == "buy_3" for s in strict_sigs)

    # 1.0% inward fuzzy boundary allows the tiny -0.5% spike into ZG (746.25 >= 750 - 7.5 = 742.5)
    # to confirm support at ZG -> closes box at stroke 3 and fires Buy 3 on stroke 5!
    fuzzy_zss = detect_zhongshus(strokes, overlap_tolerance_pct=0.01, merge_overlapping=False)
    assert len(fuzzy_zss) == 1
    assert fuzzy_zss[0].end_stroke_index == 3
    fuzzy_sigs = classify_chan_signals(strokes, fuzzy_zss, [], overlap_tolerance_pct=0.01)
    assert any(s.signal_type == "buy_3" and s.stroke_index == 5 for s in fuzzy_sigs)


def test_inward_fuzzy_buy2_allows_small_stop_hunt_spike() -> None:
    from chan_stocks.models import DivergenceSignal

    strokes = [
        Stroke(index=0, direction="down", start_timestamp="2026-01-01", end_timestamp="2026-01-10",
               start_raw_index=0, end_raw_index=10, start_price=120, end_price=100.0, high=120, low=100.0, macd_area=10.0, macd_peak=2.0),
        Stroke(index=1, direction="up", start_timestamp="2026-01-10", end_timestamp="2026-01-20",
               start_raw_index=10, end_raw_index=20, start_price=100.0, end_price=110.0, high=110.0, low=100.0),
        Stroke(index=2, direction="down", start_timestamp="2026-01-20", end_timestamp="2026-01-30",
               start_raw_index=20, end_raw_index=30, start_price=110.0, end_price=99.5, high=110.0, low=99.5),
    ]
    div = DivergenceSignal(
        kind="bottom_divergence", timestamp="2026-01-10", price=100.0,
        entering_stroke_index=0, leaving_stroke_index=0,
        entering_macd_area=20.0, leaving_macd_area=10.0,
        entering_macd_peak=4.0, leaving_macd_peak=2.0, area_ratio=0.5, peak_ratio=0.5,
    )

    # Strict 0% rejects Buy 2 on a -0.5% spike to 99.5 below Buy 1 (100.0).
    strict_sigs = classify_chan_signals(strokes, [], [div], overlap_tolerance_pct=0.0)
    assert not any(s.signal_type == "buy_2" for s in strict_sigs)

    # 1.0% threshold accepts the -0.5% spike (99.5 >= 99.0) as holding Buy 1 support -> Buy 2!
    fuzzy_sigs = classify_chan_signals(strokes, [], [div], overlap_tolerance_pct=0.01)
    assert any(s.signal_type == "buy_2" and s.stroke_index == 2 for s in fuzzy_sigs)


def test_merge_overlapping_zhongshus_merges_near_cores_only() -> None:
    from chan_stocks.chan.engine import _merge_overlapping_zhongshus

    # Two Zhongshus whose cores sit 0.85% apart -> should merge into one box.
    zs_a = Zhongshu(
        index=0, start_timestamp="2026-06-02", end_timestamp="2026-07-29",
        start_stroke_index=10, end_stroke_index=12, zg=751.26, zd=724.93, gg=754.11, dd=712.48, stroke_count=3,
    )
    zs_b = Zhongshu(
        index=1, start_timestamp="2026-08-05", end_timestamp="2026-10-06",
        start_stroke_index=14, end_stroke_index=17, zg=770.87, zd=757.68, gg=779.08, dd=745.31, stroke_count=4,
    )
    merged = _merge_overlapping_zhongshus([zs_a, zs_b], overlap_tolerance_pct=0.015)
    assert len(merged) == 1
    assert merged[0].index == 0
    assert merged[0].zd == 724.93
    assert merged[0].zg == 770.87
    assert merged[0].dd == 712.48
    assert merged[0].gg == 779.08
    assert merged[0].stroke_count == 8

    # Two distinct multi-year tiers (cores > 18% apart) must NOT merge even if DD/GG overlap.
    tier_low = Zhongshu(
        index=0, start_timestamp="2023-09-29", end_timestamp="2025-04-11",
        start_stroke_index=1, end_stroke_index=5, zg=421.78, zd=379.89, gg=459.35, dd=301.79, stroke_count=5,
    )
    tier_high = Zhongshu(
        index=1, start_timestamp="2025-08-01", end_timestamp="2026-04-03",
        start_stroke_index=7, end_stroke_index=10, zg=548.14, zd=499.95, gg=548.95, dd=354.16, stroke_count=4,
    )
    distinct = _merge_overlapping_zhongshus([tier_low, tier_high], overlap_tolerance_pct=0.015)
    assert len(distinct) == 2
    assert distinct[0].index == 0
    assert distinct[1].index == 1


def test_consolidation_divergence_preserved_with_tolerance() -> None:
    # Core Zhongshu strokes 1..3: ZD=725, ZG=751. Stroke 4 breaks up to 775 (MACD weaker),
    # stroke 5 drops DEEPLY back inside box (735 < zg_support=744.5) so it genuinely extends the box
    # through stroke 7 -> stroke_count >= 5, preserving internal Consolidation Divergence on stroke 4.
    strokes = [
        Stroke(index=0, direction="up", start_timestamp="2026-03-30", end_timestamp="2026-06-02",
               start_raw_index=0, end_raw_index=20, start_price=624, end_price=754, high=754, low=624, macd_area=20.0, macd_peak=3.0),
        Stroke(index=1, direction="down", start_timestamp="2026-06-02", end_timestamp="2026-06-26",
               start_raw_index=20, end_raw_index=35, start_price=754, end_price=712, high=754, low=712, macd_area=6.0, macd_peak=1.0),
        Stroke(index=2, direction="up", start_timestamp="2026-06-26", end_timestamp="2026-07-15",
               start_raw_index=35, end_raw_index=48, start_price=712, end_price=751, high=751, low=712, macd_area=10.0, macd_peak=1.5),
        Stroke(index=3, direction="down", start_timestamp="2026-07-15", end_timestamp="2026-07-29",
               start_raw_index=48, end_raw_index=58, start_price=751, end_price=725, high=751, low=725, macd_area=5.0, macd_peak=0.9),
        Stroke(index=4, direction="up", start_timestamp="2026-07-29", end_timestamp="2026-08-05",
               start_raw_index=58, end_raw_index=63, start_price=725, end_price=775, high=775, low=725, macd_area=8.0, macd_peak=1.2),
        Stroke(index=5, direction="down", start_timestamp="2026-08-05", end_timestamp="2026-08-20",
               start_raw_index=63, end_raw_index=74, start_price=775, end_price=735, high=775, low=735, macd_area=4.0, macd_peak=0.7),
        Stroke(index=6, direction="up", start_timestamp="2026-08-20", end_timestamp="2026-08-28",
               start_raw_index=74, end_raw_index=80, start_price=735, end_price=770, high=770, low=735, macd_area=5.0, macd_peak=0.8),
        Stroke(index=7, direction="down", start_timestamp="2026-08-28", end_timestamp="2026-10-01",
               start_raw_index=80, end_raw_index=95, start_price=770, end_price=732, high=770, low=732, macd_area=7.0, macd_peak=1.1),
    ]

    zss = detect_zhongshus(strokes, overlap_tolerance_pct=0.01, merge_overlapping=False)
    assert len(zss) == 1
    assert zss[0].stroke_count >= 5

    divs = detect_divergences(strokes, zss)
    assert any(d.kind == "top_divergence" and d.leaving_stroke_index == 4 for d in divs)

    sigs = classify_chan_signals(strokes, zss, divs, overlap_tolerance_pct=0.015)
    assert any(s.signal_type == "sell_1" and s.stroke_index == 4 for s in sigs)


def test_textbook_stroke_requires_peak_above_bottom_high() -> None:
    import numpy as np

    # Bottom fractal has high=108, low=100; top fractal has high=107 (<= 108) -> invalid up-stroke.
    bottom = Fractal(kind="bottom", merged_index=0, raw_index=0, timestamp="2026-01-01", price=100.0, high=108.0, low=100.0)
    weak_top = Fractal(kind="top", merged_index=5, raw_index=5, timestamp="2026-01-08", price=107.0, high=107.0, low=102.0)
    valid_top = Fractal(kind="top", merged_index=10, raw_index=10, timestamp="2026-01-15", price=112.0, high=112.0, low=105.0)
    macd = np.zeros(15)

    assert build_strokes([bottom, weak_top], macd) == []
    strokes = build_strokes([bottom, weak_top, valid_top], macd)
    assert len(strokes) == 1
    assert strokes[0].direction == "up"
    assert strokes[0].end_price == 112.0


def test_lesson_77_stroke_end_must_be_span_extreme() -> None:
    """Lesson 77: a down-stroke cannot end at a bottom fractal if an earlier
    merged bar inside the span already printed a strictly lower low (and
    symmetrically for an up-stroke and a strictly higher intermediate high)."""
    import numpy as np
    from chan_stocks.chan.engine import MergedBar

    # Top at m=0 (high=680, low=670), sharp dip at m=2 (low=641, gap<4),
    # then shallow higher-low bottom fractal at m=6 (low=661, gap>=4).
    # Without Lesson 77, m=6 would wrongly close a down-stroke at 661.
    # Later m=9 prints a true new low (624) -> valid down-stroke 0 -> 9.
    bars = [
        MergedBar(merged_index=0, raw_index=0, timestamp="2025-10-31", high=680.0, low=670.0),
        MergedBar(merged_index=1, raw_index=1, timestamp="2025-11-07", high=675.0, low=660.0),
        MergedBar(merged_index=2, raw_index=2, timestamp="2025-11-21", high=666.0, low=641.0),
        MergedBar(merged_index=3, raw_index=3, timestamp="2025-11-28", high=672.0, low=655.0),
        MergedBar(merged_index=4, raw_index=4, timestamp="2025-12-05", high=678.0, low=668.0),
        MergedBar(merged_index=5, raw_index=5, timestamp="2025-12-12", high=679.0, low=669.0),
        MergedBar(merged_index=6, raw_index=6, timestamp="2025-12-19", high=676.0, low=661.0),
        MergedBar(merged_index=7, raw_index=7, timestamp="2025-12-26", high=678.0, low=665.0),
        MergedBar(merged_index=8, raw_index=8, timestamp="2026-01-02", high=660.0, low=640.0),
        MergedBar(merged_index=9, raw_index=9, timestamp="2026-01-09", high=653.0, low=624.0),
    ]
    top = Fractal(kind="top", merged_index=0, raw_index=0, timestamp="2025-10-31", price=680.0, high=680.0, low=670.0)
    short_dip = Fractal(kind="bottom", merged_index=2, raw_index=2, timestamp="2025-11-21", price=641.0, high=666.0, low=641.0)
    shallow_bot = Fractal(kind="bottom", merged_index=6, raw_index=6, timestamp="2025-12-19", price=661.0, high=676.0, low=661.0)
    true_bot = Fractal(kind="bottom", merged_index=9, raw_index=9, timestamp="2026-01-09", price=624.0, high=653.0, low=624.0)
    macd = np.zeros(12)

    # Shallow bottom (661) rejected because intermediate m=2 hit 641.
    assert build_strokes([top, short_dip, shallow_bot], macd, merged_bars=bars) == []

    # True extreme bottom (624) accepted as the down-stroke end.
    strokes = build_strokes([top, short_dip, shallow_bot, true_bot], macd, merged_bars=bars)
    assert len(strokes) == 1
    assert strokes[0].direction == "down"
    assert strokes[0].end_timestamp == "2026-01-09"
    assert strokes[0].end_price == 624.0

    # Symmetric up-stroke check: bottom at m=0 (low=100), intermediate spike at m=2 (high=130, gap<4),
    # lower top at m=5 (high=120) must be rejected; new high at m=7 (high=135) accepted.
    up_bars = [
        MergedBar(merged_index=0, raw_index=0, timestamp="2026-01-01", high=105.0, low=100.0),
        MergedBar(merged_index=1, raw_index=1, timestamp="2026-01-02", high=118.0, low=106.0),
        MergedBar(merged_index=2, raw_index=2, timestamp="2026-01-03", high=130.0, low=115.0),
        MergedBar(merged_index=3, raw_index=3, timestamp="2026-01-04", high=115.0, low=108.0),
        MergedBar(merged_index=4, raw_index=4, timestamp="2026-01-05", high=117.0, low=109.0),
        MergedBar(merged_index=5, raw_index=5, timestamp="2026-01-06", high=120.0, low=110.0),
        MergedBar(merged_index=6, raw_index=6, timestamp="2026-01-07", high=125.0, low=114.0),
        MergedBar(merged_index=7, raw_index=7, timestamp="2026-01-08", high=135.0, low=122.0),
    ]
    bot = Fractal(kind="bottom", merged_index=0, raw_index=0, timestamp="2026-01-01", price=100.0, high=105.0, low=100.0)
    short_peak = Fractal(kind="top", merged_index=2, raw_index=2, timestamp="2026-01-03", price=130.0, high=130.0, low=115.0)
    lower_top = Fractal(kind="top", merged_index=5, raw_index=5, timestamp="2026-01-06", price=120.0, high=120.0, low=110.0)
    true_top = Fractal(kind="top", merged_index=7, raw_index=7, timestamp="2026-01-08", price=135.0, high=135.0, low=122.0)

    assert build_strokes([bot, short_peak, lower_top], macd, merged_bars=up_bars) == []
    up_strokes = build_strokes([bot, short_peak, lower_top, true_top], macd, merged_bars=up_bars)
    assert len(up_strokes) == 1
    assert up_strokes[0].direction == "up"
    assert up_strokes[0].end_price == 135.0


def test_textbook_zhongshu_9_stroke_upgrade_cap() -> None:
    strokes = []
    for idx in range(12):
        if idx % 2 == 0:
            strokes.append(
                Stroke(index=idx, direction="up", start_timestamp=f"2026-01-{idx + 1:02d}",
                       end_timestamp=f"2026-01-{idx + 2:02d}", start_raw_index=idx * 5,
                       end_raw_index=(idx + 1) * 5, start_price=100.0, end_price=110.0, high=110.0, low=100.0)
            )
        else:
            strokes.append(
                Stroke(index=idx, direction="down", start_timestamp=f"2026-01-{idx + 1:02d}",
                       end_timestamp=f"2026-01-{idx + 2:02d}", start_raw_index=idx * 5,
                       end_raw_index=(idx + 1) * 5, start_price=110.0, end_price=100.0, high=110.0, low=100.0)
            )

    zss = detect_zhongshus(strokes, overlap_tolerance_pct=0.0, merge_overlapping=True, max_extension_strokes=9)
    assert len(zss) == 1
    assert zss[0].stroke_count == 9
    assert zss[0].level == 2
    assert zss[0].upgraded is True


def test_textbook_buy3_zhongshu_expansion() -> None:
    strokes = [
        Stroke(index=0, direction="up", start_timestamp="2026-01-01", end_timestamp="2026-01-05",
               start_raw_index=0, end_raw_index=5, start_price=90.0, end_price=110.0, high=110.0, low=90.0),
        Stroke(index=1, direction="down", start_timestamp="2026-01-05", end_timestamp="2026-01-10",
               start_raw_index=5, end_raw_index=10, start_price=110.0, end_price=100.0, high=110.0, low=100.0),
        Stroke(index=2, direction="up", start_timestamp="2026-01-10", end_timestamp="2026-01-15",
               start_raw_index=10, end_raw_index=15, start_price=100.0, end_price=108.0, high=108.0, low=100.0),
        Stroke(index=3, direction="down", start_timestamp="2026-01-15", end_timestamp="2026-01-20",
               start_raw_index=15, end_raw_index=20, start_price=108.0, end_price=102.0, high=108.0, low=102.0),
        Stroke(index=4, direction="up", start_timestamp="2026-01-20", end_timestamp="2026-01-25",
               start_raw_index=20, end_raw_index=25, start_price=102.0, end_price=118.0, high=118.0, low=102.0),
        Stroke(index=5, direction="down", start_timestamp="2026-01-25", end_timestamp="2026-01-30",
               start_raw_index=25, end_raw_index=30, start_price=118.0, end_price=111.0, high=118.0, low=111.0),
        Stroke(index=6, direction="up", start_timestamp="2026-01-30", end_timestamp="2026-02-04",
               start_raw_index=30, end_raw_index=35, start_price=111.0, end_price=115.0, high=115.0, low=111.0),
        Stroke(index=7, direction="down", start_timestamp="2026-02-04", end_timestamp="2026-02-09",
               start_raw_index=35, end_raw_index=40, start_price=115.0, end_price=106.0, high=115.0, low=106.0),
    ]
    # Zhongshu on strokes 1..3 -> ZD=102, ZG=108. Stroke 4 breaks out to 118, stroke 5 holds 111 (>108) = Buy 3,
    # stroke 7 falls back to 106 (<=108) = symmetric Zhongshu Expansion.
    zss = detect_zhongshus(strokes, overlap_tolerance_pct=0.0, merge_overlapping=False)
    # Strokes 5..7 (down 118->111, up 111->115, down 115->106) are a pure Lesson 17
    # Down -> Bounce -> Lower Down continuation (bounce high 115 < 118, lower low
    # 106 < 111), not a Zhongshu: only the breakout box on 1..3 remains. The Buy 3
    # and symmetric Expansion below still fire off that single box.
    assert len(zss) == 1
    assert zss[0].zd == 102.0 and zss[0].zg == 108.0

    sigs = classify_chan_signals(strokes, zss, [], overlap_tolerance_pct=0.0)
    sig_types = {s.signal_type for s in sigs}
    assert "buy_3" in sig_types
    assert "zhongshu_expansion" in sig_types


def test_compute_developing_stroke_none_when_latest_bar_is_pivot() -> None:
    import numpy as np

    df = _df_from_hl([100.0] * 20, [95.0] * 20)
    stroke = Stroke(
        index=0, direction="up", start_timestamp=df.index[0].isoformat(),
        end_timestamp=df.index[-1].isoformat(), start_raw_index=0, end_raw_index=19,
        start_price=97.5, end_price=97.5, high=100.0, low=95.0,
    )
    # Last confirmed pivot IS the latest bar -> nothing developing yet.
    assert compute_developing_stroke(df, [stroke], np.zeros(20)) is None
    # Empty inputs -> None.
    assert compute_developing_stroke(df, [], np.zeros(20)) is None
    assert compute_developing_stroke(df.iloc[:0], [stroke], np.zeros(20)) is None


def test_compute_developing_stroke_top_divergence() -> None:
    import numpy as np

    # 24 bars: confirmed down-stroke ends at raw index 20; trailing bars push
    # above the prior up-stroke's high (105) on a weaker positive MACD area.
    highs = [100.0] * 20 + [104.0, 106.0, 108.0, 107.0]
    lows = [95.0] * 20 + [99.0, 100.0, 101.0, 100.0]
    df = _df_from_hl(highs, lows)
    macd_hist = np.zeros(24)
    macd_hist[20:24] = 0.5  # developing up-leg area = 4 * 0.5 = 2.0

    prev_up = Stroke(
        index=0, direction="up", start_timestamp=df.index[0].isoformat(),
        end_timestamp=df.index[12].isoformat(), start_raw_index=0, end_raw_index=12,
        start_price=97.5, end_price=104.0, high=105.0, low=95.0,
        macd_area=10.0, macd_peak=2.0,
    )
    last_down = Stroke(
        index=1, direction="down", start_timestamp=df.index[12].isoformat(),
        end_timestamp=df.index[20].isoformat(), start_raw_index=12, end_raw_index=20,
        start_price=104.0, end_price=101.0, high=105.0, low=95.0,
        macd_area=8.0, macd_peak=1.6,
    )

    dev = compute_developing_stroke(df, [prev_up, last_down], macd_hist)
    assert dev is not None
    assert dev.direction == "up"  # opposite of the last confirmed down stroke
    assert dev.start_raw_index == 20
    assert dev.end_raw_index == 23
    assert dev.bars_since_pivot == 3
    assert dev.macd_area == 2.0
    assert dev.reference_stroke_index == 0
    assert dev.area_ratio is not None and dev.area_ratio < 0.90
    # Trailing highs (108) exceed prev_up.high (105) on weaker area -> top divergence.
    assert dev.developing_divergence == "top_divergence"


def test_compute_developing_stroke_bottom_divergence() -> None:
    import numpy as np

    # 24 bars: confirmed up-stroke ends at raw index 20; trailing bars push
    # below the prior down-stroke's low (100) on a weaker negative MACD area.
    highs = [106.0] * 20 + [103.0, 102.0, 101.0, 100.0]
    lows = [99.0] * 20 + [98.5, 97.5, 96.5, 97.0]
    df = _df_from_hl(highs, lows)
    macd_hist = np.zeros(24)
    macd_hist[20:24] = -0.5  # developing down-leg area = 4 * 0.5 = 2.0

    prev_down = Stroke(
        index=0, direction="down", start_timestamp=df.index[0].isoformat(),
        end_timestamp=df.index[12].isoformat(), start_raw_index=0, end_raw_index=12,
        start_price=104.0, end_price=101.0, high=106.0, low=100.0,
        macd_area=10.0, macd_peak=2.0,
    )
    last_up = Stroke(
        index=1, direction="up", start_timestamp=df.index[12].isoformat(),
        end_timestamp=df.index[20].isoformat(), start_raw_index=12, end_raw_index=20,
        start_price=101.0, end_price=104.5, high=106.0, low=100.0,
        macd_area=8.0, macd_peak=1.6,
    )

    dev = compute_developing_stroke(df, [prev_down, last_up], macd_hist)
    assert dev is not None
    assert dev.direction == "down"  # opposite of the last confirmed up stroke
    assert dev.start_raw_index == 12 + 8
    assert dev.end_raw_index == 23
    assert dev.bars_since_pivot == 3
    assert dev.macd_area == 2.0
    assert dev.reference_stroke_index == 0
    assert dev.area_ratio is not None and dev.area_ratio < 0.90
    # Trailing lows (96.5) break below prev_down.low (100) on weaker area.
    assert dev.developing_divergence == "bottom_divergence"


def test_compute_developing_stroke_no_divergence_when_area_stronger() -> None:
    import numpy as np

    highs = [100.0] * 20 + [104.0, 106.0, 108.0, 107.0]
    lows = [95.0] * 20 + [99.0, 100.0, 101.0, 100.0]
    df = _df_from_hl(highs, lows)
    macd_hist = np.zeros(24)
    macd_hist[20:24] = 3.0  # developing up-leg area = 12.0 > prev area -> no divergence

    prev_up = Stroke(
        index=0, direction="up", start_timestamp=df.index[0].isoformat(),
        end_timestamp=df.index[12].isoformat(), start_raw_index=0, end_raw_index=12,
        start_price=97.5, end_price=104.0, high=105.0, low=95.0,
        macd_area=10.0, macd_peak=2.0,
    )
    last_down = Stroke(
        index=1, direction="down", start_timestamp=df.index[12].isoformat(),
        end_timestamp=df.index[20].isoformat(), start_raw_index=12, end_raw_index=20,
        start_price=104.0, end_price=101.0, high=105.0, low=95.0,
    )

    dev = compute_developing_stroke(df, [prev_up, last_down], macd_hist)
    assert dev is not None
    assert dev.direction == "up"
    assert dev.developing_divergence is None
    assert dev.area_ratio is not None and dev.area_ratio > 0.90


def test_analyze_chan_structure_populates_developing_stroke(oscillating_daily_df: pd.DataFrame) -> None:
    chan = analyze_chan_structure(oscillating_daily_df, "1Day")
    # The latest confirmed stroke normally ends before the final bar on an
    # oscillating series, so a developing stroke (if any) must be internally
    # consistent; None is also acceptable when the last pivot is the live bar.
    if chan.developing_stroke is not None:
        dev = chan.developing_stroke
        assert dev.end_raw_index < len(oscillating_daily_df)
        assert dev.direction in ("up", "down")
        assert dev.bars_since_pivot >= 0


def _simple_nesting_inputs():
    weekly_zs = Zhongshu(
        index=0, start_timestamp="2024-01-01", end_timestamp="2024-06-01",
        start_stroke_index=0, end_stroke_index=2, zg=520.0, zd=480.0, gg=530.0, dd=475.0, stroke_count=3,
    )
    weekly_chan = ChanTimeframeAnalysis(
        timeframe="1Week", merged_bar_count=100, fractal_count=20, stroke_count=6,
        active_zhongshu=weekly_zs, recent_zhongshus=[weekly_zs],
        trend_state="zhongshu_chop", price_vs_zhongshu="inside_zs",
    )
    daily_zs = Zhongshu(
        index=0, start_timestamp="2024-04-01", end_timestamp="2024-06-30",
        start_stroke_index=0, end_stroke_index=2, zg=505.0, zd=490.0, gg=510.0, dd=488.0, stroke_count=3,
    )
    daily_chan = ChanTimeframeAnalysis(
        timeframe="1Day", merged_bar_count=200, fractal_count=40, stroke_count=10,
        active_zhongshu=daily_zs, recent_zhongshus=[daily_zs],
        trend_state="zhongshu_chop", price_vs_zhongshu="inside_zs",
    )
    w_snap = IndicatorSnapshot(timestamp="2024-07-05", close=497.0)
    d_snap = IndicatorSnapshot(timestamp="2024-07-05", close=497.0)
    return weekly_chan, daily_chan, w_snap, d_snap


def test_interval_nesting_hourly_confirmation_none_without_hourly() -> None:
    weekly_chan, daily_chan, w_snap, d_snap = _simple_nesting_inputs()
    res = evaluate_interval_nesting(weekly_chan, daily_chan, w_snap, d_snap)
    assert res.hourly_confirmation is None


def test_interval_nesting_hourly_buy2_near_key_pivot() -> None:
    weekly_chan, daily_chan, w_snap, d_snap = _simple_nesting_inputs()
    # Daily close 497.0 is within 2.5% of the Daily ZD (490.0).
    hourly_zs = Zhongshu(
        index=0, start_timestamp="2024-06-10", end_timestamp="2024-07-01",
        start_stroke_index=0, end_stroke_index=2, zg=500.0, zd=494.0, gg=502.0, dd=492.0, stroke_count=3,
    )
    hourly_chan = ChanTimeframeAnalysis(
        timeframe="1Hour", merged_bar_count=500, fractal_count=80, stroke_count=20,
        active_zhongshu=hourly_zs, recent_zhongshus=[hourly_zs],
        latest_signal=ChanSignal(
            signal_type="buy_2", label="Buy 2 (二买)", timestamp="2024-07-05",
            price=496.0, stroke_index=19, zhongshu_index=0, details="Hourly higher low near pivot",
        ),
        trend_state="uptrend", price_vs_zhongshu="above_zg",
    )
    res = evaluate_interval_nesting(
        weekly_chan, daily_chan, w_snap, d_snap, hourly_chan=hourly_chan
    )
    assert res.hourly_confirmation is not None
    assert "Hourly trend" in res.hourly_confirmation
    assert "Buy 2 (二买)" in res.hourly_confirmation
    assert "early 1H" in res.hourly_confirmation
    assert "near key pivot" in res.hourly_confirmation
    assert res.summary.startswith("Early 1H timing cue:")
    assert "Buy 2 (二买)" in res.summary


def test_zhongshu_and_sell3_when_final_stroke_already_breaks_zd() -> None:
    """When a Zhongshu's final stroke itself breaks below ZD and the next stroke fails
    to re-enter ZD, that next stroke is BOTH a textbook 3rd Sell (三卖) and the first
    core stroke of a new lower Zhongshu if followed by two overlapping strokes (UBER Weekly).
    """
    strokes = [
        Stroke(index=0, direction="up", start_timestamp="2025-04-11", end_timestamp="2025-05-23",
               start_raw_index=0, end_raw_index=6, start_price=60.63, end_price=93.60, high=93.60, low=60.63),
        Stroke(index=1, direction="down", start_timestamp="2025-05-23", end_timestamp="2025-06-20",
               start_raw_index=6, end_raw_index=10, start_price=93.60, end_price=82.31, high=93.60, low=82.31),
        Stroke(index=2, direction="up", start_timestamp="2025-06-20", end_timestamp="2025-09-26",
               start_raw_index=10, end_raw_index=24, start_price=82.31, end_price=101.99, high=101.99, low=82.31),
        # Stroke 3 completes ZS 0 [82.31, 93.60] AND drops far below ZD=82.31 to 69.02.
        Stroke(index=3, direction="down", start_timestamp="2025-09-26", end_timestamp="2026-02-13",
               start_raw_index=24, end_raw_index=44, start_price=101.99, end_price=69.02, high=101.99, low=69.02),
        # Stroke 4 rebounds to 79.23 (< 82.31 ZD) -> Sell 3 AND first stroke of ZS 1!
        Stroke(index=4, direction="up", start_timestamp="2026-02-13", end_timestamp="2026-03-20",
               start_raw_index=44, end_raw_index=49, start_price=69.02, end_price=79.23, high=79.23, low=69.02),
        Stroke(index=5, direction="down", start_timestamp="2026-03-20", end_timestamp="2026-07-31",
               start_raw_index=49, end_raw_index=68, start_price=79.23, end_price=65.41, high=79.23, low=65.41),
        Stroke(index=6, direction="up", start_timestamp="2026-07-31", end_timestamp="2026-11-06",
               start_raw_index=68, end_raw_index=82, start_price=65.41, end_price=72.50, high=72.50, low=65.41),
    ]

    zss = detect_zhongshus(strokes, overlap_tolerance_pct=0.01)
    assert len(zss) == 2
    assert zss[0].zd == 82.31 and zss[0].zg == 93.60
    assert zss[1].start_stroke_index == 4 and zss[1].end_stroke_index == 6
    assert zss[1].zd == 69.02 and zss[1].zg == 72.50

    sigs = classify_chan_signals(strokes, zss, [], overlap_tolerance_pct=0.01)
    assert any(s.signal_type == "sell_3" and s.stroke_index == 4 for s in sigs)


def test_detect_divergences_area_threshold_filters_borderline_ratio() -> None:
    # Entering down-stroke (MACD area 100) vs leaving down-stroke to a lower low on
    # area 85 -> borderline area_ratio 0.85: passes the default 0.95 threshold but is
    # filtered out by a tightened area_threshold=0.70.
    strokes = [
        Stroke(index=0, direction="up", start_timestamp="2026-01-01", end_timestamp="2026-01-09",
               start_raw_index=0, end_raw_index=8, start_price=100.0, end_price=120.0, high=120.0, low=100.0, macd_area=40.0, macd_peak=2.0),
        Stroke(index=1, direction="down", start_timestamp="2026-01-09", end_timestamp="2026-01-19",
               start_raw_index=8, end_raw_index=18, start_price=120.0, end_price=100.0, high=120.0, low=100.0, macd_area=100.0, macd_peak=5.0),
        Stroke(index=2, direction="up", start_timestamp="2026-01-19", end_timestamp="2026-01-28",
               start_raw_index=18, end_raw_index=27, start_price=100.0, end_price=112.0, high=112.0, low=100.0),
        Stroke(index=3, direction="down", start_timestamp="2026-01-28", end_timestamp="2026-02-05",
               start_raw_index=27, end_raw_index=35, start_price=112.0, end_price=102.0, high=112.0, low=102.0),
        Stroke(index=4, direction="up", start_timestamp="2026-02-05", end_timestamp="2026-02-13",
               start_raw_index=35, end_raw_index=43, start_price=102.0, end_price=111.0, high=111.0, low=102.0),
        Stroke(index=5, direction="down", start_timestamp="2026-02-13", end_timestamp="2026-02-24",
               start_raw_index=43, end_raw_index=54, start_price=111.0, end_price=98.0, high=111.0, low=98.0, macd_area=85.0, macd_peak=4.5),
        Stroke(index=6, direction="up", start_timestamp="2026-02-24", end_timestamp="2026-03-04",
               start_raw_index=54, end_raw_index=63, start_price=98.0, end_price=108.0, high=108.0, low=98.0, macd_area=30.0, macd_peak=1.5),
        Stroke(index=7, direction="down", start_timestamp="2026-03-04", end_timestamp="2026-03-13",
               start_raw_index=63, end_raw_index=72, start_price=108.0, end_price=97.0, high=108.0, low=97.0, macd_area=120.0, macd_peak=6.0),
    ]
    zs = Zhongshu(
        index=0, start_timestamp="2026-01-19", end_timestamp="2026-02-13",
        start_stroke_index=2, end_stroke_index=4, zg=111.0, zd=102.0, gg=112.0, dd=100.0, stroke_count=3,
    )

    # Default threshold 0.95: area_ratio 0.85 < 0.95 -> bottom divergence fires.
    divs_default = detect_divergences(strokes, [zs])
    assert len(divs_default) == 1
    assert divs_default[0].kind == "bottom_divergence"
    assert divs_default[0].leaving_stroke_index == 5
    assert divs_default[0].area_ratio == 0.85

    # Tightened threshold 0.70: 0.85 is no longer divergent -> filtered out.
    divs_tight = detect_divergences(strokes, [zs], area_threshold=0.70)
    assert divs_tight == []


def test_classify_chan_signals_reclaim_buy2_on_v_bottom() -> None:
    from chan_stocks.models import DivergenceSignal

    # Zhongshu [ZD=105, ZG=111] on strokes 1..3; stroke 4 breaks down to 96 (< ZD),
    # stroke 5 reclaims above ZD (107 >= 105), stroke 6 pulls back to a higher low
    # (98 > 96) -> V-bottom reclaim Buy 2.
    strokes = [
        Stroke(index=0, direction="up", start_timestamp="2026-02-01", end_timestamp="2026-02-10",
               start_raw_index=0, end_raw_index=9, start_price=95.0, end_price=112.0, high=112.0, low=95.0),
        Stroke(index=1, direction="down", start_timestamp="2026-02-10", end_timestamp="2026-02-18",
               start_raw_index=9, end_raw_index=17, start_price=112.0, end_price=104.0, high=112.0, low=104.0),
        Stroke(index=2, direction="up", start_timestamp="2026-02-18", end_timestamp="2026-02-26",
               start_raw_index=17, end_raw_index=25, start_price=104.0, end_price=111.0, high=111.0, low=104.0),
        Stroke(index=3, direction="down", start_timestamp="2026-02-26", end_timestamp="2026-03-05",
               start_raw_index=25, end_raw_index=33, start_price=111.0, end_price=105.0, high=111.0, low=105.0),
        Stroke(index=4, direction="down", start_timestamp="2026-03-05", end_timestamp="2026-03-13",
               start_raw_index=33, end_raw_index=41, start_price=105.0, end_price=96.0, high=105.0, low=96.0),
        Stroke(index=5, direction="up", start_timestamp="2026-03-13", end_timestamp="2026-03-23",
               start_raw_index=41, end_raw_index=51, start_price=96.0, end_price=107.0, high=107.0, low=96.0),
        Stroke(index=6, direction="down", start_timestamp="2026-03-23", end_timestamp="2026-04-01",
               start_raw_index=51, end_raw_index=60, start_price=107.0, end_price=98.0, high=107.0, low=98.0),
    ]
    zs = Zhongshu(
        index=0, start_timestamp="2026-02-10", end_timestamp="2026-03-05",
        start_stroke_index=1, end_stroke_index=3, zg=111.0, zd=105.0, gg=112.0, dd=104.0, stroke_count=3,
    )

    # Default allow_reclaim_buy2=False: no reclaim Buy 2.
    sigs_default = classify_chan_signals(strokes, [zs], [], overlap_tolerance_pct=0.0)
    assert not any(s.signal_type == "buy_2" for s in sigs_default)

    # allow_reclaim_buy2=True: breakdown -> reclaim -> higher-low pullback fires Buy 2.
    sigs_reclaim = classify_chan_signals(
        strokes, [zs], [], overlap_tolerance_pct=0.0, allow_reclaim_buy2=True
    )
    buy2 = [s for s in sigs_reclaim if s.signal_type == "buy_2"]
    assert len(buy2) == 1
    assert buy2[0].stroke_index == 6
    assert buy2[0].zhongshu_index == 0
    assert "Reclaim Higher-Low" in buy2[0].label
    assert "Reclaimed ZD 105.00" in buy2[0].details
    assert "breakdown to 96.00" in buy2[0].details
    assert "held 98.00" in buy2[0].details

    # A pullback that fails the higher-low check (95 < 96) must NOT fire.
    strokes_lower = [
        *strokes[:6],
        strokes[6].model_copy(update={"end_price": 95.0, "low": 95.0}),
    ]
    sigs_lower = classify_chan_signals(
        strokes_lower, [zs], [], overlap_tolerance_pct=0.0, allow_reclaim_buy2=True
    )
    assert not any(s.signal_type == "buy_2" for s in sigs_lower)

    # Dedup: a divergence-based Buy 2 already emitted on stroke 6 blocks the
    # reclaim Buy 2 from duplicating it.
    div = DivergenceSignal(
        kind="bottom_divergence", timestamp="2026-03-13", price=97.0,
        entering_stroke_index=1, leaving_stroke_index=4,
        entering_macd_area=100.0, leaving_macd_area=85.0,
        entering_macd_peak=5.0, leaving_macd_peak=4.5, area_ratio=0.85, peak_ratio=0.9,
    )
    sigs_dedup = classify_chan_signals(
        strokes, [zs], [div], overlap_tolerance_pct=0.0, allow_reclaim_buy2=True
    )
    buy2_dedup = [s for s in sigs_dedup if s.signal_type == "buy_2"]
    assert len(buy2_dedup) == 1
    assert buy2_dedup[0].stroke_index == 6
    assert "Higher-Low Pullback" in buy2_dedup[0].label


def test_lesson_77_raw_gap_and_start_pivot_snap() -> None:
    """Lesson 77 New-Stroke: requires non-sharing 4-bar fractals (gap >= 3) AND
    statelessly snaps pivots[-2] when an interior bar broke the start pivot."""
    import numpy as np
    from chan_stocks.chan.engine import MergedBar

    macd = np.zeros(20)

    # 1. Explicit min_raw_gap check: merged_gap == 3 with raw_gap == 3 passes default
    # New-Stroke (4 bars inclusive), while tighter min_raw_gap=4 rejects it.
    tight_bars = [
        MergedBar(merged_index=0, raw_index=0, timestamp="2026-01-01", high=105.0, low=100.0),
        MergedBar(merged_index=1, raw_index=1, timestamp="2026-01-02", high=110.0, low=104.0),
        MergedBar(merged_index=2, raw_index=2, timestamp="2026-01-03", high=115.0, low=108.0),
        MergedBar(merged_index=3, raw_index=3, timestamp="2026-01-04", high=120.0, low=112.0),
    ]
    b0 = Fractal(kind="bottom", merged_index=0, raw_index=0, timestamp="2026-01-01", price=100.0, high=105.0, low=100.0)
    t3 = Fractal(kind="top", merged_index=3, raw_index=3, timestamp="2026-01-04", price=120.0, high=120.0, low=112.0)
    assert len(build_strokes([b0, t3], macd, merged_bars=tight_bars)) == 1
    assert build_strokes([b0, t3], macd, merged_bars=tight_bars, min_raw_gap=4) == []

    # 2. Stateless start-pivot snap on extension:
    # B(0, low=100) -> T1(4, high=120) -> b'(6, low=95, gap=2 too close) -> T2(10, high=130).
    # T2 extends T1, interior b'(6, low=95) broke B(0, low=100) and has gap=4 to T2 ->
    # stroke snaps to b'(6, 95) -> T2(10, 130)!
    snap_bars = [
        MergedBar(merged_index=0, raw_index=0, timestamp="2026-01-01", high=105.0, low=100.0),
        MergedBar(merged_index=1, raw_index=1, timestamp="2026-01-02", high=108.0, low=102.0),
        MergedBar(merged_index=2, raw_index=2, timestamp="2026-01-03", high=112.0, low=106.0),
        MergedBar(merged_index=3, raw_index=3, timestamp="2026-01-04", high=116.0, low=110.0),
        MergedBar(merged_index=4, raw_index=4, timestamp="2026-01-05", high=120.0, low=114.0),
        MergedBar(merged_index=5, raw_index=5, timestamp="2026-01-06", high=110.0, low=101.0),
        MergedBar(merged_index=6, raw_index=6, timestamp="2026-01-07", high=102.0, low=95.0),
        MergedBar(merged_index=7, raw_index=7, timestamp="2026-01-08", high=109.0, low=99.0),
        MergedBar(merged_index=8, raw_index=8, timestamp="2026-01-09", high=118.0, low=108.0),
        MergedBar(merged_index=9, raw_index=9, timestamp="2026-01-10", high=124.0, low=115.0),
        MergedBar(merged_index=10, raw_index=10, timestamp="2026-01-11", high=130.0, low=121.0),
    ]
    fb0 = Fractal(kind="bottom", merged_index=0, raw_index=0, timestamp="2026-01-01", price=100.0, high=105.0, low=100.0)
    ft4 = Fractal(kind="top", merged_index=4, raw_index=4, timestamp="2026-01-05", price=120.0, high=120.0, low=114.0)
    fb6 = Fractal(kind="bottom", merged_index=6, raw_index=6, timestamp="2026-01-07", price=95.0, high=102.0, low=95.0)
    ft10 = Fractal(kind="top", merged_index=10, raw_index=10, timestamp="2026-01-11", price=130.0, high=130.0, low=121.0)
    strokes = build_strokes([fb0, ft4, fb6, ft10], macd, merged_bars=snap_bars)
    assert len(strokes) == 1
    assert strokes[0].start_timestamp == "2026-01-07"
    assert strokes[0].start_price == 95.0
    assert strokes[0].end_timestamp == "2026-01-11"
    assert strokes[0].end_price == 130.0


def test_lesson_20_expand_l2_zhongshus_pairwise_and_strict() -> None:
    """Lesson 20: strictly overlapping consecutive L1 boxes merge pairwise into
    one [L2] box; 1-price touches do not merge, and L2 never chains with L1."""
    from chan_stocks.chan.engine import expand_l2_zhongshus

    zs1 = Zhongshu(
        index=0, start_timestamp="2024-03-29", end_timestamp="2024-08-09",
        start_stroke_index=0, end_stroke_index=2,
        zd=495.62, zg=507.91, dd=478.14, gg=548.93, stroke_count=3, level=1,
    )
    zs2 = Zhongshu(
        index=1, start_timestamp="2024-12-06", end_timestamp="2025-04-11",
        start_stroke_index=4, end_stroke_index=6,
        zd=562.43, zg=593.40, dd=472.40, gg=599.46, stroke_count=3, level=1,
    )
    # Third L1 box overlapping the merged L2's GG (599.46) must NOT chain into L2.
    zs3 = Zhongshu(
        index=2, start_timestamp="2025-07-01", end_timestamp="2025-10-01",
        start_stroke_index=8, end_stroke_index=10,
        zd=600.0, zg=620.0, dd=580.0, gg=640.0, stroke_count=3, level=1,
    )
    merged, idx_map = expand_l2_zhongshus([zs1, zs2, zs3])
    assert len(merged) == 2
    assert merged[0].level == 2 and merged[0].upgraded is True
    assert merged[0].zd == 478.14 and merged[0].zg == 548.93
    assert merged[0].dd == 472.40 and merged[0].gg == 599.46
    assert merged[1].level == 1 and merged[1].index == 1
    assert idx_map == {0: 0, 1: 0, 2: 1}

    # Exact 1-price touch (curr.dd == prev.gg) must NOT merge into zero-height box.
    touch_b = zs2.model_copy(update={"dd": 548.93, "gg": 610.0})
    unmerged, _ = expand_l2_zhongshus([zs1, touch_b])
    assert len(unmerged) == 2


def test_expand_l2_merges_core_overlapping_l1_and_9stroke_l2() -> None:
    """Chunk 23 (^SPX Daily ZS 230 + ZS 231): an unmerged L1 box and a following
    9-stroke-upgraded L2 box whose CORES [ZD, ZG] strictly overlap merge into one
    unified [L2] box. The merged slot (2 sources) never chains a third box, and
    boxes whose cores do NOT overlap never merge on outer [DD, GG] alone."""
    from chan_stocks.chan.engine import expand_l2_zhongshus

    # Real ^SPX Daily boxes: L1 325 (4 strokes) then L1 326 (9-stroke cap upgrade).
    zs_l1 = Zhongshu(
        index=0, start_timestamp="2025-11-07", end_timestamp="2025-12-17",
        start_stroke_index=2223, end_stroke_index=2226,
        zd=6631.4399, zg=6869.9102, dd=6521.9199, gg=6903.46, stroke_count=4, level=1,
    )
    zs_9stroke = Zhongshu(
        index=1, start_timestamp="2025-12-26", end_timestamp="2026-03-30",
        start_stroke_index=2228, end_stroke_index=2236,
        zd=6824.3101, zg=6945.77, dd=6316.9102, gg=7002.2798, stroke_count=9,
        level=2, upgraded=True,
    )
    # Core overlap: 6824.3101 < 6869.9102 (prev ZG) and 6945.77 > 6631.4399 (prev ZD).
    merged, idx_map = expand_l2_zhongshus([zs_l1, zs_9stroke])
    assert len(merged) == 1
    box = merged[0]
    assert box.level == 2 and box.upgraded is True
    assert box.start_timestamp == "2025-11-07" and box.end_timestamp == "2026-03-30"
    # zd = max(DDs) = 6521.9199, zg = min(GGs) = 6903.46, dd/gg = outer extremes.
    assert box.zd == 6521.9199 and box.zg == 6903.46
    assert box.dd == 6316.9102 and box.gg == 7002.2798
    assert box.stroke_count == 2236 - 2223 + 1
    # Merged slot carries BOTH original boxes -> len(slot_sources[-1]) == 2.
    assert idx_map == {0: 0, 1: 0}

    # A third L1 box whose core DOES overlap the merged [L2] must still NOT chain
    # into the already-merged slot (len(slot_sources[-1]) == 2 guard).
    zs_third = Zhongshu(
        index=2, start_timestamp="2026-04-06", end_timestamp="2026-05-15",
        start_stroke_index=2238, end_stroke_index=2241,
        zd=6850.0, zg=7050.0, dd=6700.0, gg=7150.0, stroke_count=4, level=1,
    )
    merged3, idx_map3 = expand_l2_zhongshus([zs_l1, zs_9stroke, zs_third])
    assert len(merged3) == 2
    assert merged3[0].level == 2 and merged3[1].level == 1
    assert idx_map3 == {0: 0, 1: 0, 2: 1}

    # Reverse order: 9-stroke L2 first, then unmerged L1 with overlapping core.
    merged_rev, idx_rev = expand_l2_zhongshus([zs_9stroke, zs_l1])
    assert len(merged_rev) == 1 and merged_rev[0].level == 2
    assert idx_rev == {0: 0, 1: 0}

    # No core overlap -> outer [DD, GG] envelope overlap alone must NOT merge when
    # one box is already a 9-stroke L2 (tested in both orders). Envelopes here DO
    # overlap (6850 < 6903.46 and 7200 > 6521.92) but cores do not (7000 > 6869.91).
    zs_far_l2 = Zhongshu(
        index=0, start_timestamp="2026-06-01", end_timestamp="2026-08-01",
        start_stroke_index=0, end_stroke_index=8,
        zd=7000.0, zg=7100.0, dd=6850.0, gg=7200.0, stroke_count=9,
        level=2, upgraded=True,
    )
    no_core_l2_first, _ = expand_l2_zhongshus([zs_far_l2, zs_l1])
    assert len(no_core_l2_first) == 2
    no_core_l1_first, _ = expand_l2_zhongshus([zs_l1, zs_far_l2])
    assert len(no_core_l1_first) == 2


def test_expand_l2_rejects_shallow_wick_graze_overlap() -> None:
    """Chunk 24: a shallow outer-envelope overlap (< 15% of the thinner
    envelope) is a 1-day wick graze, not a true consolidation unification.
    GOOGL Daily L1 67 (271.56..318.65) and L1 68 (314.46..383.94) only share
    a $4.19 sliver (8.9% < 15%) -> they stay two distinct boxes, and no stray
    zhongshu_expansion pill is emitted. A meaningful overlap (>= 15%) still
    merges into one [L2] box and emits the expansion signal."""
    from chan_stocks.chan.engine import expand_l2_zhongshus

    # GOOGL Daily L1 67: envelope 271.56..318.65 (h=47.09).
    zs_67 = Zhongshu(
        index=0, start_timestamp="2025-01-06", end_timestamp="2025-04-02",
        start_stroke_index=2, end_stroke_index=4,
        zd=290.0, zg=310.0, dd=271.56, gg=318.65, stroke_count=3, level=1,
    )
    # GOOGL Daily L1 68: envelope 314.46..383.94 (h=69.48); disjoint cores.
    zs_68 = Zhongshu(
        index=1, start_timestamp="2025-05-12", end_timestamp="2025-09-15",
        start_stroke_index=6, end_stroke_index=8,
        zd=320.0, zg=370.0, dd=314.46, gg=383.94, stroke_count=3, level=1,
    )

    # Shallow graze: overlap_h = 318.65 - 314.46 = 4.19;
    # 4.19 / 47.09 = 8.9% < 15% -> stays cleanly separated as two distinct boxes.
    merged, idx_map = expand_l2_zhongshus([zs_67, zs_68])
    assert len(merged) == 2
    assert merged[0].level == 1 and merged[0].index == 0
    assert merged[1].level == 1 and merged[1].index == 1
    assert idx_map == {0: 0, 1: 1}

    # No spurious zhongshu_expansion between the unmerged shallow-graze boxes.
    strokes = [
        Stroke(
            index=i, direction="up" if i % 2 == 0 else "down",
            start_timestamp=f"2025-{1 + i // 4:02d}-01", end_timestamp=f"2025-{1 + i // 4:02d}-15",
            start_raw_index=i * 5, end_raw_index=i * 5 + 4,
            start_price=300.0 + i, end_price=305.0 + i,
            high=305.0 + i, low=300.0 + i,
        )
        for i in range(9)
    ]
    sigs = classify_chan_signals(strokes, [zs_67, zs_68], [])
    assert not any(s.signal_type == "zhongshu_expansion" for s in sigs)

    # Meaningful overlap: L1 68 with DD=305.0 -> overlap_h = 318.65 - 305.0 = 13.65;
    # 13.65 / 47.09 = 29% >= 15% -> merges cleanly into 1 [L2] box.
    zs_68_meaningful = zs_68.model_copy(update={"dd": 305.0})
    merged2, idx_map2 = expand_l2_zhongshus([zs_67, zs_68_meaningful])
    assert len(merged2) == 1
    box = merged2[0]
    assert box.level == 2 and box.upgraded is True
    # zd = max(DDs) = 305.0, zg = min(GGs) = 318.65, outer extremes kept.
    assert box.zd == 305.0 and box.zg == 318.65
    assert box.dd == 271.56 and box.gg == 383.94
    assert idx_map2 == {0: 0, 1: 0}

    # Meaningful overlap DOES emit a zhongshu_expansion signal.
    sigs2 = classify_chan_signals(strokes, [zs_67, zs_68_meaningful], [])
    exp_sigs = [s for s in sigs2 if s.signal_type == "zhongshu_expansion"]
    assert len(exp_sigs) == 1
    assert exp_sigs[0].zhongshu_index == 1


def test_lesson_17_29_downside_trend_state_requires_confirmation() -> None:
    """Dipping into [DD, ZD] without sell_3 or descending boxes stays chop;
    breaking below DD or having an active sell_3 flips to downtrend."""
    from chan_stocks.chan.engine import _derive_trend_state

    zs = Zhongshu(
        index=0, start_timestamp="2026-06-05", end_timestamp="2026-10-09",
        start_stroke_index=0, end_stroke_index=3,
        zd=745.31, zg=754.11, dd=712.48, gg=779.08, stroke_count=4,
    )
    # Inside [DD, ZD] with no sell_3 -> consolidation (zhongshu_chop).
    assert _derive_trend_state([], [zs], [], "below_zd", 729.61) == "zhongshu_chop"
    # Below DD -> downtrend.
    assert _derive_trend_state([], [zs], [], "below_zd", 705.00) == "downtrend"
    # Inside [DD, ZD] WITH active sell_3 -> downtrend.
    sell3 = ChanSignal(
        signal_type="sell_3", label="3rd Sell", timestamp="2026-12-01",
        price=740.0, stroke_index=5, zhongshu_index=0, details="test",
    )
    assert _derive_trend_state([], [zs], [sell3], "below_zd", 729.61) == "downtrend"
    # Upside above_zg stays uptrend.
    assert _derive_trend_state([], [zs], [], "above_zg", 760.00) == "uptrend"


def test_compute_developing_stroke_handles_live_extension() -> None:
    """When close breaks past last_stroke.end_price, report same-direction
    extension rather than an inverted opposite-direction stroke."""
    import numpy as np

    dates = pd.date_range("2026-01-01", periods=10, freq="D")
    closes = [110, 108, 106, 104, 102, 100, 99, 98, 97, 95]
    df = pd.DataFrame(
        {"open": closes, "high": [c + 1 for c in closes], "low": [c - 1 for c in closes], "close": closes, "volume": 1000},
        index=dates,
    )
    last_down = Stroke(
        index=0, direction="down", start_timestamp=dates[0].isoformat(), end_timestamp=dates[5].isoformat(),
        start_raw_index=0, end_raw_index=5, start_price=110.0, end_price=100.0, high=110.0, low=100.0,
    )
    dev = compute_developing_stroke(df, [last_down], np.full(10, -1.0))
    assert dev is not None
    assert dev.direction == "down"
    assert dev.start_price == 110.0
    assert dev.end_price == 95.0


def test_filter_invalidated_tail_suppresses_stale_signal_on_extending_stroke() -> None:
    """When developing_stroke is actively extending strokes[-1] past its pivot,
    any B1/S1/divergence pinned to strokes[-1] is invalidated and dropped."""
    from chan_stocks.chan.engine import _filter_invalidated_tail
    from chan_stocks.models import DevelopingStroke, DivergenceSignal

    last_down = Stroke(
        index=31, direction="down", start_timestamp="2026-08-28", end_timestamp="2026-10-30",
        start_raw_index=381, end_raw_index=390, start_price=82.36, end_price=64.04, high=82.36, low=64.04,
    )
    extending_dev = DevelopingStroke(
        direction="down", start_timestamp="2026-08-28", end_timestamp="2027-01-01",
        start_raw_index=381, end_raw_index=399, start_price=82.36, end_price=58.27, bars_since_pivot=9,
    )
    stale_div = DivergenceSignal(
        kind="bottom_divergence", timestamp="2026-10-30", price=64.04,
        entering_stroke_index=29, leaving_stroke_index=31,
        entering_macd_area=3.6, leaving_macd_area=1.4,
        entering_macd_peak=1.0, leaving_macd_peak=0.5, area_ratio=0.4, peak_ratio=0.5,
    )
    stale_b1 = ChanSignal(
        signal_type="buy_1", label="1st Buy", timestamp="2026-10-30",
        price=64.04, stroke_index=31, details="stale",
    )
    earlier_s2 = ChanSignal(
        signal_type="sell_2", label="2nd Sell", timestamp="2026-03-20",
        price=79.23, stroke_index=28, details="valid",
    )
    divs, sigs = _filter_invalidated_tail([last_down], [stale_div], [earlier_s2, stale_b1], extending_dev)
    assert divs == []
    assert [s.signal_type for s in sigs] == ["sell_2"]


def test_l2_mid_range_stays_consolidation_and_exp_anchors_to_candle() -> None:
    """Expanded [L2] boxes stay consolidation while ZG < close <= GG, and
    envelope-overlap Exp anchors to the stroke's actual ending price."""
    from chan_stocks.chan.engine import _derive_trend_state

    l2 = Zhongshu(
        index=3, start_timestamp="2025-10-31", end_timestamp="2026-11-20",
        start_stroke_index=20, end_stroke_index=26,
        zd=605.17, zg=633.33, dd=553.45, gg=761.53, stroke_count=7, level=2, upgraded=True,
    )
    # Mid-range inside [ZG, GG] -> consolidation (not uptrend)
    assert _derive_trend_state([], [l2], [], "above_zg", 669.63) == "zhongshu_chop"
    # Clean breakout above GG -> uptrend
    assert _derive_trend_state([], [l2], [], "above_zg", 770.00) == "uptrend"

    # Envelope-overlap Exp anchors to strokes[curr_zs.end_stroke_index].end_price (not curr_zs.zg)
    strokes = [
        Stroke(index=0, direction="down", start_timestamp="2026-01-01", end_timestamp="2026-01-10",
               start_raw_index=0, end_raw_index=5, start_price=100.0, end_price=80.0, high=100.0, low=80.0),
        Stroke(index=1, direction="up", start_timestamp="2026-01-10", end_timestamp="2026-01-20",
               start_raw_index=5, end_raw_index=10, start_price=80.0, end_price=95.0, high=95.0, low=80.0),
        Stroke(index=2, direction="down", start_timestamp="2026-01-20", end_timestamp="2026-01-30",
               start_raw_index=10, end_raw_index=15, start_price=95.0, end_price=72.0, high=95.0, low=72.0),
    ]
    z0 = Zhongshu(index=0, start_timestamp="2025-10-01", end_timestamp="2025-12-01",
                  start_stroke_index=0, end_stroke_index=0, zd=70.0, zg=75.0, dd=65.0, gg=85.0, stroke_count=3)
    z1 = Zhongshu(index=1, start_timestamp="2026-01-01", end_timestamp="2026-01-30",
                  start_stroke_index=0, end_stroke_index=2, zd=80.0, zg=95.0, dd=72.0, gg=100.0, stroke_count=3)
    sigs = classify_chan_signals(strokes, [z0, z1], [])
    exp_sigs = [s for s in sigs if s.signal_type == "zhongshu_expansion"]
    assert len(exp_sigs) == 1
    assert exp_sigs[0].price == 72.0


def test_lesson_17_staircase_continuation_is_not_a_zhongshu() -> None:
    """Lesson 17 staircase guard: a pure 1-pullback continuation (Up -> Dip ->
    Higher Up or Down -> Bounce -> Lower Down) has only one counter-swing; `s0`
    is an entering trend stroke, never a Zhongshu member — even when the three
    strokes overlap mathematically. A real multi-swing consolidation still forms."""

    def _stroke(idx: int, direction: str, start_price: float, end_price: float) -> Stroke:
        return Stroke(
            index=idx,
            direction=direction,  # type: ignore[arg-type]
            start_timestamp=f"2026-01-{idx * 10 + 1:02d}",
            end_timestamp=f"2026-01-{idx * 10 + 9:02d}",
            start_raw_index=idx * 10,
            end_raw_index=idx * 10 + 8,
            start_price=start_price,
            end_price=end_price,
            high=max(start_price, end_price),
            low=min(start_price, end_price),
        )

    # Up staircase: 100->200, dip 200->180 (holds above 100), higher up 180->400.
    up_staircase = [
        _stroke(0, "up", 100.0, 200.0),
        _stroke(1, "down", 200.0, 180.0),
        _stroke(2, "up", 180.0, 400.0),
    ]
    assert detect_zhongshus(up_staircase) == []

    # Down staircase: 400->200, bounce 200->230 (rejected below 400), lower down 230->100.
    down_staircase = [
        _stroke(0, "down", 400.0, 200.0),
        _stroke(1, "up", 200.0, 230.0),
        _stroke(2, "down", 230.0, 100.0),
    ]
    assert detect_zhongshus(down_staircase) == []

    # Real consolidation after an entering up-stroke still forms a box on 1..3:
    # ZD = max(180, 180, 185) = 185, ZG = min(200, 205, 205) = 200.
    consolidation = [
        _stroke(0, "up", 100.0, 200.0),
        _stroke(1, "down", 200.0, 180.0),
        _stroke(2, "up", 180.0, 205.0),
        _stroke(3, "down", 205.0, 185.0),
    ]
    zss = detect_zhongshus(consolidation)
    assert len(zss) == 1
    assert zss[0].start_stroke_index == 1 and zss[0].end_stroke_index == 3
    assert zss[0].zd == 185.0 and zss[0].zg == 200.0


def test_prune_merged_l2_signals_drops_superseded_subbox_signals() -> None:
    """Merged [L2] boxes (>= 2 L1 sub-boxes in `zs_index_map`) drop internal
    Buy 3 / Sell 3 retests of superseded sub-boxes and superseded Sell 1 / Sell 2
    divergence pairs; the previous unmerged box's signals are untouched."""
    from chan_stocks.chan.engine import _prune_merged_l2_signals

    # Previous box (index 4): single, never merged -> must NOT be pruned.
    prev_box = Zhongshu(
        index=4, start_timestamp="2025-03-03", end_timestamp="2025-05-30",
        start_stroke_index=2, end_stroke_index=8,
        zg=6100.0, zd=5900.0, gg=6150.0, dd=5850.0, stroke_count=7, level=1,
    )
    # Merged [L2] box (index 5): old sub-boxes 10 and 11 expanded into one box
    # spanning strokes 10..17 (the ^SPX Daily ZS 258 [L2] pattern).
    merged_l2 = Zhongshu(
        index=5, start_timestamp="2025-06-02", end_timestamp="2025-10-06",
        start_stroke_index=10, end_stroke_index=17,
        zg=6800.0, zd=6350.0, gg=6900.0, dd=6200.0, stroke_count=8,
        level=2, upgraded=True,
    )
    zs_index_map = {4: 4, 10: 5, 11: 5}

    def _sig(kind: str, stroke: int, price: float, zs_idx: int | None = None) -> ChanSignal:
        return ChanSignal(
            signal_type=kind,  # type: ignore[arg-type]
            label=kind,
            timestamp=f"2025-{6 + stroke // 30:02d}-{stroke % 28 + 1:02d}",
            price=price,
            stroke_index=stroke,
            zhongshu_index=zs_idx,
            details="test",
        )

    signals = [
        # Buy 3 of the PREVIOUS box (zs=4) landing on the merged box's start
        # stroke: different zhongshu_index -> cleanly preserved.
        _sig("buy_3", 10, 6380.0, zs_idx=4),
        # Internal Buy 3 of a vanished sub-box inside the merged span -> dropped (Rule A).
        _sig("buy_3", 13, 6500.0, zs_idx=5),
        # Superseded lower Sell 1 peak + its paired Sell 2 (+2) -> dropped (Rule B).
        _sig("sell_1", 12, 6600.0),
        _sig("sell_2", 14, 6580.0),
        # True-peak Sell 1 + its paired Sell 2 -> preserved.
        _sig("sell_1", 15, 6900.0),
        _sig("sell_2", 17, 6850.0),
        # Envelope expansion inside the span and post-box Sell 3 -> preserved.
        _sig("zhongshu_expansion", 16, 6400.0, zs_idx=5),
        _sig("sell_3", 19, 6300.0, zs_idx=5),
        # Unmerged previous box's own internal Sell 1 pair -> untouched.
        _sig("sell_1", 5, 6050.0),
        _sig("sell_2", 7, 6040.0),
    ]

    pruned = _prune_merged_l2_signals(signals, [prev_box, merged_l2], zs_index_map)
    kept = {(s.signal_type, s.stroke_index, s.zhongshu_index) for s in pruned}

    assert ("buy_3", 10, 4) in kept            # prior-box Buy 3 preserved
    assert ("buy_3", 13, 5) not in kept        # internal sub-box Buy 3 dropped
    assert ("sell_1", 12, None) not in kept    # superseded lower peak dropped
    assert ("sell_2", 14, None) not in kept    # its paired Sell 2 dropped
    assert ("sell_1", 15, None) in kept        # true-peak Sell 1 preserved
    assert ("sell_2", 17, None) in kept        # its Sell 2 preserved
    assert ("zhongshu_expansion", 16, 5) in kept
    assert ("sell_3", 19, 5) in kept           # post-box Sell 3 preserved
    assert ("sell_1", 5, None) in kept         # unmerged box untouched
    assert ("sell_2", 7, None) in kept
    assert len(pruned) == 7

    # No merged boxes in the map -> signals returned unchanged.
    assert _prune_merged_l2_signals(signals, [prev_box], {4: 4}) == signals
