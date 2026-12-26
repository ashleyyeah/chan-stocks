"""Shared offline synthetic market data fixtures for Chan-Stocks tests."""

from __future__ import annotations

from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from chan_stocks.data.base import LiveBar, MarketDataProvider, StoredTimeframe, normalize_ohlcv_df


def make_ohlcv_from_closes(
    closes: list[float] | np.ndarray,
    start: str = "2018-01-02",
    freq: str = "B",
    spread_pct: float = 0.012,
    base_volume: float = 1_000_000.0,
) -> pd.DataFrame:
    """Build a deterministic normalized OHLCV DataFrame from a close sequence."""
    close_arr = np.asarray(closes, dtype=float)
    n = len(close_arr)
    idx = pd.date_range(start=start, periods=n, freq=freq, tz="UTC")

    opens = np.empty(n, dtype=float)
    opens[0] = close_arr[0] * (1.0 - spread_pct * 0.25)
    opens[1:] = close_arr[:-1]

    highs = np.maximum(opens, close_arr) * (1.0 + spread_pct)
    lows = np.minimum(opens, close_arr) * (1.0 - spread_pct)
    volumes = base_volume * (1.0 + 0.25 * np.abs(np.sin(np.arange(n) * 0.17)))

    df = pd.DataFrame(
        {
            "open": opens,
            "high": highs,
            "low": lows,
            "close": close_arr,
            "volume": volumes,
        },
        index=idx,
    )
    return normalize_ohlcv_df(df)


def make_oscillating_series(
    n_bars: int = 1200,
    base_price: float = 100.0,
    drift_per_bar: float = 0.04,
    amplitude: float = 18.0,
    period_bars: float = 90.0,
) -> pd.DataFrame:
    """Generate a multi-year oscillating price series producing clear Weekly & Daily strokes/Zhongshus."""
    t = np.arange(n_bars, dtype=float)
    closes = (
        base_price
        + drift_per_bar * t
        + amplitude * np.sin(2.0 * np.pi * t / period_bars)
        + (amplitude * 0.35) * np.sin(2.0 * np.pi * t / (period_bars * 0.33))
    )
    closes = np.maximum(closes, 10.0)
    return make_ohlcv_from_closes(closes, start="2018-01-02")


class FakeMarketDataProvider(MarketDataProvider):
    """Deterministic offline provider for unit & integration tests."""

    name = "fake"

    def __init__(
        self,
        daily_by_symbol: dict[str, pd.DataFrame],
        hourly_by_symbol: dict[str, pd.DataFrame] | None = None,
        live_by_symbol: dict[str, LiveBar] | None = None,
    ) -> None:
        self.daily_by_symbol = {k.upper(): v for k, v in daily_by_symbol.items()}
        self.hourly_by_symbol = {k.upper(): v for k, v in (hourly_by_symbol or {}).items()}
        self.live_by_symbol = {k.upper(): v for k, v in (live_by_symbol or {}).items()}

    def fetch_bars(
        self,
        symbol: str,
        timeframe: StoredTimeframe,
        start: datetime,
        end: datetime | None = None,
    ) -> pd.DataFrame:
        sym = symbol.upper()
        df = self.daily_by_symbol.get(sym) if timeframe == "1Day" else self.hourly_by_symbol.get(sym)
        if df is None or df.empty:
            return normalize_ohlcv_df(pd.DataFrame())

        start_ts = pd.Timestamp(start)
        if start_ts.tzinfo is None:
            start_ts = start_ts.tz_localize("UTC")
        out = df[df.index >= start_ts]
        if end is not None:
            end_ts = pd.Timestamp(end)
            if end_ts.tzinfo is None:
                end_ts = end_ts.tz_localize("UTC")
            out = out[out.index <= end_ts]
        return normalize_ohlcv_df(out)

    def fetch_live_bar(self, symbol: str) -> LiveBar | None:
        return self.live_by_symbol.get(symbol.upper())


@pytest.fixture
def oscillating_daily_df() -> pd.DataFrame:
    return make_oscillating_series(n_bars=1200)
