"""Market data adapters and SQLite cache store."""

from __future__ import annotations

from chan_stocks.config import EnvSettings
from chan_stocks.data.alpaca import AlpacaDataProvider
from chan_stocks.data.base import LiveBar, MarketDataProvider, normalize_ohlcv_df
from chan_stocks.data.hybrid import HybridDataProvider
from chan_stocks.data.store import (
    MarketDataStore,
    append_live_bar_in_memory,
    resample_daily_to_monthly,
    resample_daily_to_weekly,
    resample_hourly_to_2hour,
)
from chan_stocks.data.yfinance_provider import YFinanceDataProvider


def build_data_provider(env: EnvSettings) -> MarketDataProvider:
    """Select configured data provider.

    ``hybrid`` (or ``auto`` with Alpaca keys set) combines yfinance 1Day bars
    with Alpaca 1Hour/live bars; other settings pick a single feed.
    """
    if env.data_provider == "alpaca":
        return AlpacaDataProvider(
            api_key=env.alpaca_api_key,
            secret_key=env.alpaca_secret_key,
            base_url=env.alpaca_data_base_url,
        )
    if env.data_provider == "hybrid" or (
        env.data_provider == "auto" and env.alpaca_api_key and env.alpaca_secret_key
    ):
        return HybridDataProvider(
            alpaca=AlpacaDataProvider(
                api_key=env.alpaca_api_key,
                secret_key=env.alpaca_secret_key,
                base_url=env.alpaca_data_base_url,
            ),
            yfinance=YFinanceDataProvider(),
        )
    return YFinanceDataProvider()


__all__ = [
    "AlpacaDataProvider",
    "LiveBar",
    "MarketDataProvider",
    "HybridDataProvider",
    "MarketDataStore",
    "YFinanceDataProvider",
    "append_live_bar_in_memory",
    "build_data_provider",
    "normalize_ohlcv_df",
    "resample_daily_to_monthly",
    "resample_daily_to_weekly",
    "resample_hourly_to_2hour",
]
