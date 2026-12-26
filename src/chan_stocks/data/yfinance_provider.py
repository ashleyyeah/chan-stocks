"""yfinance fallback market data adapter (zero-API-key default)."""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import yfinance as yf

from chan_stocks.data.base import (
    LiveBar,
    MarketDataProvider,
    StoredTimeframe,
    normalize_ohlcv_df,
)


class YFinanceDataProvider(MarketDataProvider):
    """Fetches historical 1Day/1Hour bars and latest session quote from Yahoo Finance."""

    name = "yfinance"

    def fetch_bars(
        self,
        symbol: str,
        timeframe: StoredTimeframe,
        start: datetime,
        end: datetime | None = None,
    ) -> pd.DataFrame:
        interval = "1d" if timeframe == "1Day" else "60m"
        start_utc = start.astimezone(timezone.utc) if start.tzinfo else start.replace(tzinfo=timezone.utc)
        end_utc = (
            (end.astimezone(timezone.utc) if end.tzinfo else end.replace(tzinfo=timezone.utc))
            if end is not None
            else None
        )

        ticker = yf.Ticker(symbol.upper())
        df = ticker.history(
            start=start_utc.strftime("%Y-%m-%d"),
            end=end_utc.strftime("%Y-%m-%d") if end_utc else None,
            interval=interval,
            auto_adjust=True,
            actions=False,
        )
        if df is None or df.empty:
            return normalize_ohlcv_df(pd.DataFrame())
        return normalize_ohlcv_df(df)

    def fetch_live_bar(self, symbol: str) -> LiveBar | None:
        try:
            ticker = yf.Ticker(symbol.upper())
            intraday = ticker.history(period="1d", interval="1m", auto_adjust=True, actions=False)
            if intraday is None or intraday.empty:
                return None
            intraday = normalize_ohlcv_df(intraday)
            if intraday.empty:
                return None
            return LiveBar(
                timestamp=intraday.index[-1],
                open=float(intraday["open"].iloc[0]),
                high=float(intraday["high"].max()),
                low=float(intraday["low"].min()),
                close=float(intraday["close"].iloc[-1]),
                volume=float(intraday["volume"].sum()),
            )
        except Exception:
            return None
