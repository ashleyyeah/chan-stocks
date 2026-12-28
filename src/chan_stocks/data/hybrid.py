"""Hybrid provider combining yfinance daily bars with Alpaca hourly/live feeds."""

from __future__ import annotations

import logging
from datetime import datetime

import pandas as pd

from chan_stocks.data.base import (
    LiveBar,
    MarketDataProvider,
    StoredTimeframe,
    normalize_ohlcv_df,
)

logger = logging.getLogger(__name__)


class HybridDataProvider(MarketDataProvider):
    """Best-of-both free feeds: yfinance for 1Day history, Alpaca for 1Hour/live.

    Falls back to the other provider on errors or empty results so the app
    keeps working when one feed fails or lacks coverage (e.g. index tickers).
    """

    name = "hybrid"

    def __init__(self, alpaca: MarketDataProvider, yfinance: MarketDataProvider) -> None:
        self.alpaca = alpaca
        self.yfinance = yfinance

    def fetch_bars(
        self,
        symbol: str,
        timeframe: StoredTimeframe,
        start: datetime,
        end: datetime | None = None,
    ) -> pd.DataFrame:
        if timeframe == "1Day":
            # yfinance first: consolidated US exchange volume for accurate
            # Volume-by-Price POC, plus indices/global coverage.
            try:
                df = self.yfinance.fetch_bars(symbol, timeframe, start, end)
                if df is not None and not df.empty:
                    return df
                logger.warning(
                    "yfinance returned empty 1Day bars for %s; falling back to Alpaca.",
                    symbol,
                )
            except Exception as exc:  # noqa: BLE001 - fall back on any feed failure
                logger.warning(
                    "yfinance 1Day fetch failed for %s (%s); falling back to Alpaca.",
                    symbol,
                    exc,
                )
            try:
                return self.alpaca.fetch_bars(symbol, timeframe, start, end)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Alpaca 1Day fetch also failed for %s (%s).", symbol, exc)
                return normalize_ohlcv_df(pd.DataFrame())

        # 1Hour: Alpaca first for reliable multi-year history; yfinance covers
        # symbols/tickers Alpaca lacks (e.g. index ^GSPC).
        try:
            df = self.alpaca.fetch_bars(symbol, timeframe, start, end)
            if df is not None and not df.empty:
                return df
            logger.warning(
                "Alpaca returned empty 1Hour bars for %s; falling back to yfinance.",
                symbol,
            )
        except Exception as exc:  # noqa: BLE001 - fall back on any feed failure
            logger.warning(
                "Alpaca 1Hour fetch failed for %s (%s); falling back to yfinance.",
                symbol,
                exc,
            )
        try:
            return self.yfinance.fetch_bars(symbol, timeframe, start, end)
        except Exception as exc:  # noqa: BLE001
            logger.warning("yfinance 1Hour fetch also failed for %s (%s).", symbol, exc)
            return normalize_ohlcv_df(pd.DataFrame())

    def fetch_live_bar(self, symbol: str) -> LiveBar | None:
        try:
            bar = self.alpaca.fetch_live_bar(symbol)
            if bar is not None:
                return bar
            logger.warning(
                "Alpaca live bar unavailable for %s; falling back to yfinance.", symbol
            )
        except Exception as exc:  # noqa: BLE001 - fall back on any feed failure
            logger.warning(
                "Alpaca live bar fetch failed for %s (%s); falling back to yfinance.",
                symbol,
                exc,
            )
        try:
            return self.yfinance.fetch_live_bar(symbol)
        except Exception as exc:  # noqa: BLE001
            logger.warning("yfinance live bar fetch also failed for %s (%s).", symbol, exc)
            return None