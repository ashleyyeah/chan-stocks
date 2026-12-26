"""Abstract interface and normalization helpers for market data providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

import pandas as pd


StoredTimeframe = Literal["1Day", "1Hour"]
OHLCV_COLUMNS = ["open", "high", "low", "close", "volume"]


@dataclass(frozen=True)
class LiveBar:
    """In-memory unfinished bar for the active trading session."""

    timestamp: pd.Timestamp
    open: float
    high: float
    low: float
    close: float
    volume: float


def normalize_ohlcv_df(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize an OHLCV DataFrame to UTC DatetimeIndex and lowercase float columns."""
    if df is None or df.empty:
        empty = pd.DataFrame(columns=OHLCV_COLUMNS, dtype=float)
        empty.index = pd.DatetimeIndex([], tz="UTC", name="timestamp")
        return empty

    out = df.copy()
    if isinstance(out.columns, pd.MultiIndex):
        out.columns = [str(c[0]).lower() for c in out.columns]
    else:
        out.columns = [str(c).lower() for c in out.columns]

    missing = [c for c in OHLCV_COLUMNS if c not in out.columns]
    if missing:
        raise ValueError(f"OHLCV DataFrame missing columns: {missing}")

    out = out[OHLCV_COLUMNS].copy()
    idx = pd.to_datetime(out.index, utc=True)
    out.index = idx
    out.index.name = "timestamp"

    for col in OHLCV_COLUMNS:
        out[col] = pd.to_numeric(out[col], errors="coerce")

    out = out.dropna(subset=["open", "high", "low", "close"])
    out["volume"] = out["volume"].fillna(0.0)
    out = out[~out.index.duplicated(keep="last")].sort_index()
    return out


class MarketDataProvider(ABC):
    """Pluggable market data provider interface."""

    name: str = "base"

    @abstractmethod
    def fetch_bars(
        self,
        symbol: str,
        timeframe: StoredTimeframe,
        start: datetime,
        end: datetime | None = None,
    ) -> pd.DataFrame:
        """Fetch historical OHLCV bars normalized to UTC DatetimeIndex."""

    @abstractmethod
    def fetch_live_bar(self, symbol: str) -> LiveBar | None:
        """Fetch the current unfinished trading session bar, or None if unavailable."""
