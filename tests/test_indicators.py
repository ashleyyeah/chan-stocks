"""Tests for StockCharts-parity technical indicators and Volume by Price."""

from __future__ import annotations

import numpy as np
import pandas as pd

from chan_stocks.indicators import (
    compute_all_indicators,
    compute_cci,
    compute_macd,
    compute_pmo,
    compute_rsi,
    compute_slow_stochastic,
    compute_stoch_rsi,
    compute_volume_profile,
    extract_indicator_snapshot,
)
from tests.conftest import make_ohlcv_from_closes


def test_pmo_matches_exact_stockcharts_recursion(oscillating_daily_df: pd.DataFrame) -> None:
    close = oscillating_daily_df["close"]
    pmo_df = compute_pmo(close, 35, 20, 10)

    assert {"pmo", "pmo_signal", "pmo_diff"} <= set(pmo_df.columns)
    assert pmo_df["pmo"].iloc[-1] is not None and np.isfinite(pmo_df["pmo"].iloc[-1])
    assert np.isclose(
        pmo_df["pmo_diff"].iloc[-1],
        pmo_df["pmo"].iloc[-1] - pmo_df["pmo_signal"].iloc[-1],
    )

    # Verify the signal recursion step: Signal_t = Signal_{t-1} + (2/11)*(PMO_t - Signal_{t-1})
    sig_prev = float(pmo_df["pmo_signal"].iloc[-2])
    sig_curr = float(pmo_df["pmo_signal"].iloc[-1])
    pmo_curr = float(pmo_df["pmo"].iloc[-1])
    expected_sig = sig_prev + (2.0 / 11.0) * (pmo_curr - sig_prev)
    assert np.isclose(sig_curr, expected_sig, atol=1e-9)


def test_oscillators_bounds_and_snapshot(oscillating_daily_df: pd.DataFrame) -> None:
    ind_df = compute_all_indicators(oscillating_daily_df)
    snap = extract_indicator_snapshot(ind_df, volume_profile_bins=24, visible_bars=252)

    assert snap.ema_21 is not None
    assert snap.sma_50 is not None
    assert snap.sma_120 is not None
    assert snap.sma_200 is not None
    assert snap.macd is not None and snap.macd_signal is not None and snap.macd_hist is not None
    assert snap.rsi_14 is not None and 0.0 <= snap.rsi_14 <= 100.0
    assert snap.cci_20 is not None and np.isfinite(snap.cci_20)
    assert snap.slow_stoch_k is not None and 0.0 <= snap.slow_stoch_k <= 100.0
    assert snap.slow_stoch_d is not None and 0.0 <= snap.slow_stoch_d <= 100.0
    assert snap.stoch_rsi_14 is not None and 0.0 <= snap.stoch_rsi_14 <= 1.0

    # Pure rising series -> RSI near 100
    rising = make_ohlcv_from_closes(np.linspace(100, 200, 60))
    rsi_rising = compute_rsi(rising["close"], 14)
    assert float(rsi_rising.iloc[-1]) > 95.0

    # Direct helper smoke checks
    assert not compute_macd(rising["close"]).empty
    assert not compute_cci(rising["high"], rising["low"], rising["close"]).empty
    assert not compute_slow_stochastic(rising["high"], rising["low"], rising["close"]).empty
    assert not compute_stoch_rsi(rsi_rising).empty


def test_volume_profile_poc_and_value_area(oscillating_daily_df: pd.DataFrame) -> None:
    vp = compute_volume_profile(oscillating_daily_df, n_bins=24, value_area_pct=0.70, visible_bars=252)
    assert vp is not None
    assert len(vp.bins) == 24
    assert vp.val <= vp.poc <= vp.vah
    assert vp.total_volume > 0

    # Up + down volume per bin equals total_volume
    for b in vp.bins:
        assert np.isclose(b.up_volume + b.down_volume, b.total_volume, atol=0.05)

    # Value area bins cover >= 70% of visible total volume
    va_vol = sum(b.total_volume for b in vp.bins if b.price_low >= vp.val - 1e-6 and b.price_high <= vp.vah + 1e-6)
    assert va_vol >= vp.total_volume * 0.69
