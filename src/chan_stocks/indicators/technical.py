"""Deterministic StockCharts-parity technical indicators."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from chan_stocks.indicators.volume_profile import compute_volume_profile
from chan_stocks.models import IndicatorSnapshot


@dataclass(frozen=True)
class IndicatorParams:
    """Configurable periods for the deterministic indicator stack (StockCharts defaults)."""

    ema_period: int = 21
    sma1_period: int = 50
    sma2_period: int = 120
    sma3_period: int = 200
    pmo_roc: int = 35
    pmo_smooth: int = 20
    pmo_signal: int = 10
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9
    rsi_period: int = 14
    cci_period: int = 20
    stoch_k: int = 14
    stoch_smooth: int = 3
    stoch_d: int = 3
    stoch_rsi_period: int = 14


def _custom_smoothing(series: pd.Series, period: int, multiplier: float) -> pd.Series:
    """StockCharts custom smoothing: SMA(period) seed followed by recursive multiplier."""
    values = series.to_numpy(dtype=float)
    out = np.full(len(values), np.nan, dtype=float)

    valid_idx = np.flatnonzero(~np.isnan(values))
    if len(valid_idx) < period:
        return pd.Series(out, index=series.index)

    seed_pos = int(valid_idx[period - 1])
    seed_val = float(np.mean(values[valid_idx[:period]]))
    out[seed_pos] = seed_val

    prev = seed_val
    for i in range(seed_pos + 1, len(values)):
        if np.isnan(values[i]):
            out[i] = prev
        else:
            prev = prev + multiplier * (values[i] - prev)
            out[i] = prev

    return pd.Series(out, index=series.index)


def compute_pmo(
    close: pd.Series,
    roc_smooth_period: int = 35,
    pmo_smooth_period: int = 20,
    signal_period: int = 10,
) -> pd.DataFrame:
    """StockCharts DecisionPoint PMO(35, 20, 10).

    Formula:
      1. Change_t = (Close_t - Close_{t-1}) / Close_{t-1} * 100
      2. Smooth_t = Smooth_{t-1} + (2 / 35) * (Change_t - Smooth_{t-1})
      3. PMO_t    = PMO_{t-1}    + (2 / 20) * (10 * Smooth_t - PMO_{t-1})
      4. Signal_t = Signal_{t-1} + (2 / 11) * (PMO_t - Signal_{t-1})
    """
    change = close.pct_change() * 100.0
    smooth = _custom_smoothing(change, roc_smooth_period, 2.0 / roc_smooth_period)
    pmo = _custom_smoothing(smooth * 10.0, pmo_smooth_period, 2.0 / pmo_smooth_period)
    signal = _custom_smoothing(pmo, signal_period, 2.0 / (signal_period + 1.0))
    return pd.DataFrame(
        {
            "pmo": pmo,
            "pmo_signal": signal,
            "pmo_diff": pmo - signal,
        },
        index=close.index,
    )


def compute_macd(
    close: pd.Series,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> pd.DataFrame:
    """Standard EMA MACD(12, 26, 9)."""
    ema_fast = close.ewm(span=fast, adjust=False, min_periods=fast).mean()
    ema_slow = close.ewm(span=slow, adjust=False, min_periods=slow).mean()
    macd = ema_fast - ema_slow
    macd_signal = macd.ewm(span=signal, adjust=False, min_periods=signal).mean()
    macd_hist = macd - macd_signal
    return pd.DataFrame(
        {
            "macd": macd,
            "macd_signal": macd_signal,
            "macd_hist": macd_hist,
        },
        index=close.index,
    )


def compute_rsi(close: pd.Series, period: int = 14) -> pd.Series:
    """Wilder's RSI(14) matching StockCharts."""
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = (-delta).clip(lower=0.0)

    avg_gain = gain.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1.0 / period, adjust=False, min_periods=period).mean()

    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    rsi = 100.0 - (100.0 / (1.0 + rs))
    rsi = rsi.where(avg_loss != 0.0, 100.0)
    rsi = rsi.where(~((avg_gain == 0.0) & (avg_loss == 0.0)), 50.0)
    return rsi


def compute_cci(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    period: int = 20,
) -> pd.Series:
    """Commodity Channel Index CCI(20)."""
    tp = (high + low + close) / 3.0
    sma_tp = tp.rolling(window=period, min_periods=period).mean()
    mad = tp.rolling(window=period, min_periods=period).apply(
        lambda x: float(np.mean(np.abs(x - np.mean(x)))),
        raw=True,
    )
    denom = 0.015 * mad.replace(0.0, np.nan)
    return (tp - sma_tp) / denom


def compute_slow_stochastic(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    k_period: int = 14,
    smooth_k: int = 3,
    d_period: int = 3,
) -> pd.DataFrame:
    """Slow Stochastic %K(14, 3), %D(3)."""
    lowest_low = low.rolling(window=k_period, min_periods=k_period).min()
    highest_high = high.rolling(window=k_period, min_periods=k_period).max()
    denom = (highest_high - lowest_low).replace(0.0, np.nan)
    fast_k = 100.0 * (close - lowest_low) / denom
    slow_k = fast_k.rolling(window=smooth_k, min_periods=smooth_k).mean()
    slow_d = slow_k.rolling(window=d_period, min_periods=d_period).mean()
    return pd.DataFrame(
        {
            "slow_stoch_k": slow_k,
            "slow_stoch_d": slow_d,
        },
        index=close.index,
    )


def compute_stoch_rsi(rsi: pd.Series, period: int = 14) -> pd.Series:
    """StochRSI(14) scaled 0.0 to 1.0 (StockCharts convention)."""
    min_rsi = rsi.rolling(window=period, min_periods=period).min()
    max_rsi = rsi.rolling(window=period, min_periods=period).max()
    denom = (max_rsi - min_rsi).replace(0.0, np.nan)
    return (rsi - min_rsi) / denom


def compute_all_indicators(
    df: pd.DataFrame,
    params: IndicatorParams | None = None,
) -> pd.DataFrame:
    """Compute the full deterministic StockCharts indicator stack on an OHLCV DataFrame.

    Output columns always keep their canonical names (`ema_21`, `sma_50`, ...,
    `rsi_14`, `cci_20`, `stoch_rsi_14`) for downstream compatibility even when
    custom periods are supplied via `params`.
    """
    p = params or IndicatorParams()
    out = df.copy()
    close = out["close"]
    high = out["high"]
    low = out["low"]

    # Overlays
    out["ema_21"] = close.ewm(
        span=p.ema_period, adjust=False, min_periods=p.ema_period
    ).mean()
    out["sma_50"] = close.rolling(
        window=p.sma1_period, min_periods=p.sma1_period
    ).mean()
    out["sma_120"] = close.rolling(
        window=p.sma2_period, min_periods=p.sma2_period
    ).mean()
    out["sma_200"] = close.rolling(
        window=p.sma3_period, min_periods=p.sma3_period
    ).mean()

    # Lower panels
    pmo_df = compute_pmo(close, p.pmo_roc, p.pmo_smooth, p.pmo_signal)
    macd_df = compute_macd(close, p.macd_fast, p.macd_slow, p.macd_signal)
    rsi = compute_rsi(close, p.rsi_period)
    cci = compute_cci(high, low, close, p.cci_period)
    stoch_df = compute_slow_stochastic(
        high, low, close, p.stoch_k, p.stoch_smooth, p.stoch_d
    )
    stoch_rsi_base = (
        rsi if p.stoch_rsi_period == p.rsi_period else compute_rsi(close, p.stoch_rsi_period)
    )
    stoch_rsi = compute_stoch_rsi(stoch_rsi_base, p.stoch_rsi_period)

    out["pmo"] = pmo_df["pmo"]
    out["pmo_signal"] = pmo_df["pmo_signal"]
    out["pmo_diff"] = pmo_df["pmo_diff"]
    out["macd"] = macd_df["macd"]
    out["macd_signal"] = macd_df["macd_signal"]
    out["macd_hist"] = macd_df["macd_hist"]
    out["rsi_14"] = rsi
    out["cci_20"] = cci
    out["slow_stoch_k"] = stoch_df["slow_stoch_k"]
    out["slow_stoch_d"] = stoch_df["slow_stoch_d"]
    out["stoch_rsi_14"] = stoch_rsi
    return out


def _opt_float(val: object, digits: int = 4) -> float | None:
    if val is None or pd.isna(val):
        return None
    return round(float(val), digits)


def extract_indicator_snapshot(
    indicator_df: pd.DataFrame,
    volume_profile_bins: int = 24,
    visible_bars: int | None = None,
) -> IndicatorSnapshot:
    """Extract the latest bar's indicator values + visible-range Volume Profile."""
    if indicator_df.empty:
        raise ValueError("Cannot extract indicator snapshot from empty DataFrame.")

    last = indicator_df.iloc[-1]
    ts = indicator_df.index[-1]
    vp = compute_volume_profile(
        indicator_df,
        n_bins=volume_profile_bins,
        visible_bars=visible_bars,
    )
    return IndicatorSnapshot(
        timestamp=ts.isoformat() if hasattr(ts, "isoformat") else str(ts),
        close=round(float(last["close"]), 4),
        ema_21=_opt_float(last.get("ema_21")),
        sma_50=_opt_float(last.get("sma_50")),
        sma_120=_opt_float(last.get("sma_120")),
        sma_200=_opt_float(last.get("sma_200")),
        pmo=_opt_float(last.get("pmo")),
        pmo_signal=_opt_float(last.get("pmo_signal")),
        pmo_diff=_opt_float(last.get("pmo_diff")),
        macd=_opt_float(last.get("macd")),
        macd_signal=_opt_float(last.get("macd_signal")),
        macd_hist=_opt_float(last.get("macd_hist")),
        rsi_14=_opt_float(last.get("rsi_14"), 2),
        cci_20=_opt_float(last.get("cci_20"), 2),
        slow_stoch_k=_opt_float(last.get("slow_stoch_k"), 2),
        slow_stoch_d=_opt_float(last.get("slow_stoch_d"), 2),
        stoch_rsi_14=_opt_float(last.get("stoch_rsi_14"), 4),
        volume_profile=vp,
    )
